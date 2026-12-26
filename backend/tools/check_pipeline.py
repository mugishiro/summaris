"""Read-only health check using the same rules as the scheduled monitor."""
import argparse
import json
from pathlib import Path
import sys
import time

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.lambdas.monitor.handler import check_pipeline, queue_size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="prod-news")
    parser.add_argument("--region", default="ap-northeast-1")
    args = parser.parse_args()
    session = boto3.Session(region_name=args.region)
    db = session.resource("dynamodb")
    sqs = session.client("sqs")
    scheduler = session.client("scheduler")
    sources = {}
    for page in scheduler.get_paginator("list_schedules").paginate(NamePrefix=args.prefix + "-"):
        for schedule in page["Schedules"]:
            if schedule["State"] != "ENABLED":
                continue
            target = scheduler.get_schedule(Name=schedule["Name"], GroupName=schedule["GroupName"])["Target"]
            event = json.loads(target.get("Input") or "{}")
            if event.get("source") and event.get("endpoint"):
                sources[event["source"]["id"]] = event["endpoint"]["url"]
    sizes = [queue_size(sqs, sqs.get_queue_url(QueueName=args.prefix + suffix)["QueueUrl"])
             for suffix in ("-raw-queue", "-raw-queue-dlq")]
    report = check_pipeline(db.Table(args.prefix + "-summary"), db.Table(args.prefix + "-source-status"),
                            sources, *sizes, int(time.time()))
    print(json.dumps(report, indent=2))
    return int(bool(report["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())
