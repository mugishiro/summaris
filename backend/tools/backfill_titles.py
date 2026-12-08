"""Translate existing article titles without regenerating article summaries.

Dry run by default. Use --apply to write translations. Re-running skips cached
results; conditional updates protect edited or removed articles.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.lambdas.shared.headlines import cached_translation, title_hash, translate_headline  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--usage-table", required=True)
    parser.add_argument("--region", default="ap-northeast-1")
    parser.add_argument("--model-id", default="global.anthropic.claude-haiku-4-5-20251001-v1:0")
    parser.add_argument("--daily-limit", type=int, default=1000)
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.limit < 1 or args.daily_limit < 1:
        parser.error("--limit and --daily-limit must be positive")

    table = boto3.resource("dynamodb", region_name=args.region).Table(args.table)
    records = []
    cursor = None
    while True:
        options = {"ProjectionExpression": "pk, sk, #title, headline_translated, headline_translation_hash, created_at, expires_at",
                   "ExpressionAttributeNames": {"#title": "title"}}
        if cursor:
            options["ExclusiveStartKey"] = cursor
        response = table.scan(**options)
        records.extend(response.get("Items", []))
        cursor = response.get("LastEvaluatedKey")
        if not cursor:
            break
    active = [record for record in records if record.get("title") and str(record.get("pk", "")).startswith("SOURCE#")
              and str(record.get("sk", "")).startswith("ITEM#") and int(record.get("expires_at", time.time() + 1)) > time.time()]
    missing = [record for record in active if cached_translation(record, record["title"]) is None]
    missing.sort(key=lambda record: int(record.get("created_at") or 0), reverse=True)
    batch = missing[:args.limit]
    print(f"Active articles: {len(active)}; missing title translations: {len(missing)}; selected: {len(batch)}", flush=True)
    if not args.apply:
        print("Dry run. Use --apply to translate and save.")
        return

    local = threading.local()
    def process(record):
        if not hasattr(local, "client"):
            session = boto3.session.Session(region_name=args.region)
            resource = session.resource("dynamodb")
            local.table = resource.Table(args.table)
            local.usage = resource.Table(args.usage_table)
            local.client = session.client("bedrock-runtime", config=Config(
                connect_timeout=5, read_timeout=25, retries={"total_max_attempts": 1}))
        translated = translate_headline(record["title"], client=local.client, model_id=args.model_id,
                                        usage_table=local.usage, daily_limit=args.daily_limit)
        if translated is None:
            return "failed"
        try:
            local.table.update_item(
                Key={"pk": record["pk"], "sk": record["sk"]},
                UpdateExpression="SET headline_translated = :translated, headline_translation_hash = :hash",
                ConditionExpression="attribute_exists(pk) AND attribute_exists(sk) AND #title = :original",
                ExpressionAttributeNames={"#title": "title"},
                ExpressionAttributeValues={":translated": translated, ":hash": title_hash(record["title"]), ":original": record["title"]},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return "changed"
            raise
        return "saved"

    counts = Counter()
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        for number, result in enumerate(executor.map(process, batch), 1):
            counts[result] += 1
            if number % 25 == 0 or number == len(batch):
                print(f"Processed {number}/{len(batch)}: {dict(counts)}", flush=True)
    if counts["failed"]:
        raise SystemExit("Some titles were not translated. Cached results are retained; rerun to retry only missing titles.")


if __name__ == "__main__":
    main()
