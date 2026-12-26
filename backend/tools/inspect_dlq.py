"""Inventory a bounded sample of failed deliveries. Never delete or redrive."""
import argparse
from collections import Counter
from datetime import datetime
import json
import time

import boto3


def classify(message, now):
    try:
        payload = json.loads(message["Body"])
        source = payload["source"]["id"]
        item = payload["item"]
        if (payload["request_context"]["reason"] != "ingest" or not item["link"]
                or not item["id"].startswith(source + "-")):
            raise ValueError()
        published = datetime.fromisoformat(item["published_at"].replace("Z", "+00:00"))
        if published.tzinfo is None or published.timestamp() > now:
            raise ValueError()
    except (KeyError, TypeError, ValueError, AttributeError):
        return "unknown", "", "manual_review"
    return source, item["id"], "expired" if published.timestamp() <= now - 172800 else "review"


def inspect(sqs, url, limit, now):
    seen = {}
    # Hold sampled receipts briefly so the same poison message cannot monopolize
    # the sample. They automatically reappear even if the process is interrupted.
    for _ in range(limit):
        messages = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=min(10, limit - len(seen)),
                                       WaitTimeSeconds=1, VisibilityTimeout=60).get("Messages", [])
        if not messages:
            break
        for message in messages:
            seen[message["MessageId"]] = classify(message, now)
        if len(seen) >= limit:
            break
    return list(seen.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="prod-news")
    parser.add_argument("--region", default="ap-northeast-1")
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()
    sqs = boto3.client("sqs", region_name=args.region)
    url = sqs.get_queue_url(QueueName=args.prefix + "-raw-queue-dlq")["QueueUrl"]
    rows = inspect(sqs, url, args.limit, int(time.time()))
    print("messages", len(rows), "distinct articles", len({key for _, key, _ in rows if key}))
    for (source, status), count in sorted(Counter((s, t) for s, _, t in rows).items()):
        print(source, status, count)
    for source, key, status in sorted(set(rows)):
        if status == "review":
            print("Check publication, logs and storage before retry:", source, key)


if __name__ == "__main__":
    main()
