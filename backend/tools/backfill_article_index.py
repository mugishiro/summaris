"""Populate only missing public index keys. Defaults to a read-only preview."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.shared.article_index import PUBLIC, index_keys, visibility


def pages(read, **params):
    while True:
        page = read(**params)
        yield from page.get("Items", [])
        if not page.get("LastEvaluatedKey"):
            return
        params["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def public_rows(table, now):
    rows = pages(table.scan, ConsistentRead=True,
                 ProjectionExpression="pk, sk, created_at, expires_at, #m.body_unavailable, list_pk, list_sk",
                 ExpressionAttributeNames={"#m": "metrics"})
    return [row for row in rows if visibility(row, now) == "public"]


def missing_keys(rows):
    for row in rows:
        keys = index_keys(row["created_at"], row["sk"].removeprefix("ITEM#"))
        if any(row.get(k) != v for k, v in keys.items()):
            yield row, keys


def write_keys(client, table_name, row, keys):
    # Use the thread-safe low-level client. Never recreate a deleted article,
    # overwrite concurrently added keys, or change an article's timestamps.
    try:
        client.update_item(
            TableName=table_name,
            Key={k: {"S": row[k]} for k in ("pk", "sk")},
            UpdateExpression="SET list_pk = :pk, list_sk = :sk",
            ConditionExpression=(
                "created_at = :created AND (attribute_not_exists(expires_at) OR expires_at > :now) "
                "AND attribute_not_exists(#m.body_unavailable) "
                "AND attribute_not_exists(list_pk) AND attribute_not_exists(list_sk)"
            ),
            ExpressionAttributeNames={"#m": "metrics"},
            ExpressionAttributeValues={
                ":pk": {"S": keys["list_pk"]}, ":sk": {"S": keys["list_sk"]},
                ":created": {"N": str(row["created_at"])}, ":now": {"N": str(int(time.time()))},
            },
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def verify(table, name):
    now = int(time.time())
    expected = sorted(public_rows(table, now), key=lambda row: (-row["created_at"], row["sk"]))
    actual = pages(table.query, IndexName=name, KeyConditionExpression=Key("list_pk").eq(PUBLIC),
                   ProjectionExpression="pk, sk, expires_at, #m.body_unavailable",
                   ExpressionAttributeNames={"#m": "metrics"})
    keys = [(row["pk"], row["sk"]) for row in actual if visibility(row, now) == "public"]
    print(f"public={len(expected)} indexed={len(keys)}")
    return keys == [(row["pk"], row["sk"]) for row in expected]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--region", default="ap-northeast-1")
    parser.add_argument("--index", default="public-by-acquisition")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    session = boto3.Session(region_name=args.region)
    table = session.resource("dynamodb").Table(args.table)
    rows = public_rows(table, int(time.time()))
    pending = list(missing_keys(rows))
    print(f"public={len(rows)} missing={len(pending)}")
    if pending and not args.apply:
        return
    if pending:
        client = session.client("dynamodb")
        with ThreadPoolExecutor(max_workers=6) as workers:
            written = sum(workers.map(lambda pair: write_keys(client, args.table, *pair), pending))
        print(f"written={written}")
    for attempt in range(5):
        if verify(table, args.index):
            print("All public IDs match in acquisition order.")
            return
        time.sleep(2)
    raise SystemExit("Public article order or membership differs. Keep index reads disabled.")


if __name__ == "__main__":
    main()
