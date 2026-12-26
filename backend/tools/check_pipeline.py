"""Read-only health check for ingestion queues, source freshness and summaries."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import time

import boto3


def scan(table, projection):
    params = {"ProjectionExpression": projection}
    while True:
        page = table.scan(**params)
        yield from page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return
        params["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="prod-news")
    parser.add_argument("--region", default="ap-northeast-1")
    args = parser.parse_args()
    now = int(time.time())
    sqs = boto3.client("sqs", region_name=args.region)
    db = boto3.resource("dynamodb", region_name=args.region)
    problem = False
    for suffix in ("raw-queue", "raw-queue-dlq"):
        name = f"{args.prefix}-{suffix}"
        url = sqs.get_queue_url(QueueName=name)["QueueUrl"]
        attrs = sqs.get_queue_attributes(
            QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
        )["Attributes"]
        print(name, "waiting", attrs["ApproximateNumberOfMessages"],
              "in-flight", attrs["ApproximateNumberOfMessagesNotVisible"])
        if suffix.endswith("-dlq") and int(attrs["ApproximateNumberOfMessages"]):
            problem = True

    latest = {}
    statuses = Counter()
    for row in scan(db.Table(f"{args.prefix}-summary"),
                    "pk, created_at, detail_status, detail_requested_at, expires_at"):
        if row.get("expires_at", now + 1) <= now:
            continue
        name = row["pk"][7:]
        latest[name] = max(latest.get(name, 0), int(row.get("created_at", 0)))
        status = row.get("detail_status", "partial")
        if status == "pending" and now - int(row.get("detail_requested_at", 0)) > 900:
            status = "overdue"
            problem = True
        statuses[status] += 1
    print("articles", dict(statuses))
    scheduler = boto3.client("scheduler", region_name=args.region)
    for page in scheduler.get_paginator("list_schedules").paginate(NamePrefix=args.prefix + "-"):
        for schedule in page["Schedules"]:
            if schedule["State"] != "ENABLED":
                continue
            name = schedule["Name"][len(args.prefix) + 1:]
            stamp = latest.get(name)
            stale = not stamp or now - stamp > 24 * 3600
            print(name, "last ingestion", datetime.fromtimestamp(stamp, timezone.utc).isoformat()
                  if stamp else "none", "check source" if stale else "")
            problem |= stale
    return int(problem)


if __name__ == "__main__":
    raise SystemExit(main())
