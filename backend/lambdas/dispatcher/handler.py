"""Dispatch a scheduled feed or a single explicitly requested article."""
import json
import logging
import os
import time
from typing import Any, Dict

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from backend.lambdas.dispatcher import feed, times_of_india
from backend.lambdas.dispatcher.articles import (
    Selection,
    build_item,
    collect_candidates,
    select_articles,
)
from backend.shared import backlog
from backend.shared.feeds import resolve_feed_url

SUPPLEMENTS = {times_of_india.SOURCE_ID: times_of_india.supplements}

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

RAW_QUEUE_URL = os.getenv("RAW_QUEUE_URL", "")
SUMMARY_TABLE_NAME = os.getenv("SUMMARY_TABLE_NAME", "")
STATUS_TABLE_NAME = os.getenv("SOURCE_STATUS_TABLE", "")
DEFAULT_NEW_ITEMS = 20
MAX_NEW_ITEMS = 50
sqs = boto3.client("sqs")
dynamodb = boto3.resource("dynamodb")
status_table = dynamodb.Table(STATUS_TABLE_NAME) if STATUS_TABLE_NAME else None
summary_table = dynamodb.Table(SUMMARY_TABLE_NAME) if SUMMARY_TABLE_NAME else None


def handle(event: dict, context) -> dict:
    if not event.get("should_fetch", True):
        return {**event, "enqueued": False, "messages_enqueued": 0, "duplicates_skipped": 0}

    source_id = event["source"]["id"]
    limit = event.get("max_new_items", DEFAULT_NEW_ITEMS)
    if type(limit) is not int or not 1 <= limit <= MAX_NEW_ITEMS:
        raise ValueError(f"max_new_items must be an integer between 1 and {MAX_NEW_ITEMS}")

    now = int(time.time())
    endpoint = event.get("endpoint", {}).get("url")
    link = event.get("item", {}).get("link")
    url = resolve_feed_url(link or endpoint, endpoint)
    if link:
        item = build_item(source_id, event["item"])
        stored = _stored_articles(source_id, [item["id"]])
        selection = select_articles({item["id"]: item}, {}, stored, now, limit)
        return enqueue(event, url, selection, feed_checked=False)
    if not url:
        raise ValueError("A feed endpoint or explicit item link is required")

    return dispatch_feed(event, url, limit, now)


def dispatch_feed(event: dict, url: str, limit: int, now: int) -> dict:
    source_id = event["source"]["id"]
    # Process the backlog first, even if the feed has not changed.
    current = feed.read_feed(status_table, source_id, url, event, now)
    pending = backlog.load_deferred(status_table, source_id, now)
    batch = collect_candidates(source_id, url, current.entries, pending, now)

    supplements = load_supplements(source_id, batch.articles, now)
    ids = batch.articles.keys() | supplements.keys()
    stored = _stored_articles(source_id, ids)
    selection = select_articles(batch.articles, supplements, stored, now, limit)

    # Keep pending items and the previous checkpoint until all SQS sends succeed.
    overflow = selection.overflow
    backlog.defer(status_table, source_id, overflow, pending, now)
    result = enqueue(event, url, selection, feed_checked=True)
    sent = {item["id"] for item in selection.selected}
    completed = pending.keys() & (selection.duplicates | sent)
    backlog.acknowledge(status_table, source_id, completed)
    current.save(status_table, now, batch.latest_published_at, len(sent), len(overflow))
    if current.unchanged:
        result["unchanged"] = True
    LOGGER.info(
        "Feed source=%s entries=%d known=%d sent=%d deferred=%d",
        source_id,
        len(current.entries),
        len(selection.duplicates),
        len(sent),
        len(overflow),
    )
    return result


def load_supplements(source_id: str, articles: dict, now: int) -> dict:
    provider = SUPPLEMENTS.get(source_id)
    if provider is None:
        return {}
    return provider(status_table, articles, now)


def enqueue(event, url, selection: Selection, *, feed_checked):
    source = event["source"]
    selected = selection.selected
    result = {
        **event,
        "feed_url": url,
        "duplicates_skipped": len(selection.duplicates),
        "enqueued": bool(selected),
        "messages_enqueued": len(selected),
        "deferred": len(selection.overflow),
    }
    for item in selected:
        message = _send_message(
            {
                "source": source,
                "endpoint": {"url": url},
                "item": item,
                "request_context": {
                    "reason": "ingest",
                    "source_id": source["id"],
                    "feed_checked": feed_checked,
                },
            }
        )
        result.setdefault("queue_message", message)
        LOGGER.info(
            "Enqueued source=%s item=%s message_id=%s",
            source["id"],
            item["id"],
            message["message_id"],
        )
    return result


def _send_message(event: Dict[str, Any]) -> Dict[str, Any]:
    if not RAW_QUEUE_URL:
        raise RuntimeError("RAW_QUEUE_URL environment variable must be set")

    body = json.dumps(event)
    try:
        response = sqs.send_message(QueueUrl=RAW_QUEUE_URL, MessageBody=body)
    except (ClientError, BotoCoreError) as exc:
        LOGGER.error("Failed to send message to SQS: %s", exc)
        raise
    return {
        "message_id": response.get("MessageId"),
        "sequence_number": response.get("SequenceNumber"),
    }


def _stored_articles(source_id: str, ids) -> dict:
    if not summary_table:
        return {}
    # BatchGetItem accepts up to 100 keys. Never treat a read error as "new".
    keys = [{"pk": f"SOURCE#{source_id}", "sk": f"ITEM#{article_id}"} for article_id in ids]
    known = {}
    for start in range(0, len(keys), 100):
        request = {
            SUMMARY_TABLE_NAME: {
                "Keys": keys[start : start + 100],
                "ConsistentRead": True,
                "ProjectionExpression": "sk, #m.body_unavailable, expires_at, #link",
                "ExpressionAttributeNames": {"#m": "metrics", "#link": "link"},
            }
        }
        response = dynamodb.batch_get_item(RequestItems=request)
        if response.get("UnprocessedKeys"):
            raise RuntimeError("Incomplete batch read; retry the feed")
        known.update((row["sk"][5:], row) for row in response["Responses"][SUMMARY_TABLE_NAME])
    return known


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    return handle(json.loads(event) if isinstance(event, str) else event, context)
