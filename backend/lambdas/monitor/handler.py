"""Hourly checks for the deployed news service, also used by the read-only CLI."""
import json
import logging
import os
import time
import urllib.request
from collections import Counter

import boto3
from botocore.config import Config

from backend.shared.article_index import visibility
from backend.shared.detail import pending_timed_out

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)
STATE_KEY = {"pk": "MONITOR", "sk": "PIPELINE"}
STALE_SECONDS = 24 * 3600


def scan_articles(table):
    params = {
        "ProjectionExpression": "pk, sk, created_at, detail_status, detail_requested_at, expires_at, #m.body_unavailable",
        "ExpressionAttributeNames": {"#m": "metrics"},
    }
    while True:
        page = table.scan(**params)
        yield from page.get("Items", [])
        if not page.get("LastEvaluatedKey"):
            break
        params["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def queue_size(sqs, url):
    names = [
        "ApproximateNumberOfMessages",
        "ApproximateNumberOfMessagesNotVisible",
        "ApproximateNumberOfMessagesDelayed",
    ]
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=names)["Attributes"]
    return sum(int(attrs.get(key, 0)) for key in names)


def check_pipeline(
    articles, status, sources, waiting, dlq, now, pending_timeout=900, *, dispatcher_dlq=0
):
    issues = []
    if dlq:
        issues.append(f"dlq:{dlq}")
    if dispatcher_dlq:
        issues.append(f"dispatcher_dlq:{dispatcher_dlq}")
    latest = {}
    counts = Counter()
    hidden = Counter()
    for row in scan_articles(articles):
        state = visibility(row, now)
        source = row.get("pk", "").removeprefix("SOURCE#")
        if state == "hidden":
            hidden[source] += 1
        if state != "public":
            continue
        latest[source] = max(latest.get(source, 0), int(row.get("created_at", 0)))
        state = row.get("detail_status", "partial")
        if pending_timed_out(row, now, pending_timeout):
            state = "overdue"
        counts[state] += 1
    if counts["overdue"]:
        issues.append(f"overdue:{counts['overdue']}")
    if not sources:
        issues.append("sources_missing")
    feeds = {}
    for name, url in sorted(sources.items()):
        if now - latest.get(name, 0) > STALE_SECONDS:
            issues.append(f"no_ingestion:{name}")
        row = status.get_item(Key={"pk": f"SOURCE#{name}", "sk": f"FEED#{url}"}).get("Item", {})
        fetched = int(row.get("fetched_at", 0))
        checked = int(row.get("checked_at", fetched))
        published = int(row.get("latest_published_at", 0))
        entries = int(row["entries"]) if "entries" in row else None
        check_missing = not checked or now - checked > STALE_SECONDS
        stale = bool(published and now - published > STALE_SECONDS)
        if check_missing:
            issues.append(f"no_check:{name}")
        if stale:
            issues.append(f"stale_feed:{name}")
        if entries == 0:
            issues.append(f"empty_feed:{name}")
        # A conditional 304 updates checked_at only. Attribute stale dates to the
        # feed only after a successful, recent download of a nonempty document.
        feeds[name] = {
            "checked": checked,
            "fetched": fetched,
            "published": published,
            "ingested": latest.get(name, 0),
            "entries": entries,
            "enqueued": int(row.get("enqueued", 0)),
            "deferred": int(row.get("deferred", 0)),
            "stale_on_download": bool(
                stale
                and not check_missing
                and entries
                and fetched
                and now - fetched <= STALE_SECONDS
                and fetched - published > STALE_SECONDS
            ),
        }
    return {
        "issues": issues,
        "articles": dict(counts),
        "public_count": sum(counts.values()),
        "hidden_count": sum(hidden.values()),
        "hidden_by_source": dict(hidden),
        "feeds": feeds,
        "queue": waiting,
        "dlq": dlq,
        "dispatcher_dlq": dispatcher_dlq,
    }


def check_public_site(base_url):
    for path in ("/", "/api/clusters?limit=1"):
        with urllib.request.urlopen(base_url + path, timeout=6) as response:
            if response.status != 200:
                raise RuntimeError("Unexpected HTTP status")
            if path == "/":
                if b"/_next/" not in response.read(65536):
                    raise RuntimeError("Static page missing assets")
            elif not json.load(response).get("clusters"):
                raise RuntimeError("Empty public article list")


def notify(report, status, sns, topic, now):
    previous = status.get_item(Key=STATE_KEY, ConsistentRead=True).get("Item", {})
    if report.get("queue") and previous.get("queue"):
        report["issues"].append("queue_nonempty_twice")
    issues = sorted(report["issues"])
    report["issues"] = issues
    LOGGER.log(
        logging.WARNING if issues else logging.INFO, "Pipeline health %s", json.dumps(report)
    )
    changed = previous.get("issues", []) != issues
    if changed:
        sns.publish(
            TopicArn=topic,
            Subject="News pipeline health changed" if issues else "News pipeline recovered",
            Message=json.dumps(report),
        )
    # Only acknowledge the transition after SNS has accepted it.
    status.put_item(
        Item={
            **STATE_KEY,
            "issues": issues,
            "queue": report.get("queue", 0),
            "checked_at": now,
            "expires_at": now + 7 * 86400,
        }
    )
    return {**report, "notified": changed}


def lambda_handler(event, context):
    now = int(time.time())
    config = Config(connect_timeout=3, read_timeout=4, retries={"total_max_attempts": 2})
    db = boto3.resource("dynamodb", config=config)
    status = db.Table(os.environ["SOURCE_STATUS_TABLE"])
    sqs = boto3.client("sqs", config=config)
    sns = boto3.client("sns", config=config)
    topic = os.environ["ALERT_TOPIC_ARN"]
    try:
        dispatcher_dlq_url = os.environ.get("DISPATCHER_DLQ_URL")
        report = check_pipeline(
            db.Table(os.environ["SUMMARY_TABLE_NAME"]),
            status,
            json.loads(os.environ["FEEDS"]),
            queue_size(sqs, os.environ["RAW_QUEUE_URL"]),
            queue_size(sqs, os.environ["DLQ_URL"]),
            now,
            int(os.environ["PENDING_TIMEOUT"]),
            dispatcher_dlq=queue_size(sqs, dispatcher_dlq_url) if dispatcher_dlq_url else 0,
        )
        if os.environ.get("PUBLIC_URL"):
            try:
                check_public_site(os.environ["PUBLIC_URL"])
            except Exception:
                LOGGER.exception("Public page or API check failed")
                report["issues"].append("public_site")
        return notify(report, status, sns, topic, now)
    except Exception:
        LOGGER.exception("Health check could not complete")
        sns.publish(
            TopicArn=topic,
            Subject="News pipeline monitor failed",
            Message="Check the monitor Lambda log for the failing check.",
        )
        raise
