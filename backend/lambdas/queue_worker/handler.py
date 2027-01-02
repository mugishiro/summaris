"""Ingest one or more SQS records from the feed dispatcher."""
from __future__ import annotations

import json
import time
from typing import Any, Dict

from botocore.exceptions import ClientError

from backend.services import collector, postprocess
from backend.shared.article_index import can_restore
from backend.shared.article_text import excerpt_text


# Longer than the worker's 240s timeout, shorter than SQS visibility (300s).
INGEST_LEASE_SECONDS = 255


def _claim_ingestion(key: Dict[str, str]) -> bool:
    """Keep short-lived claims out of the public articles table."""
    if not postprocess.SOURCE_STATUS_TABLE:
        raise RuntimeError("SOURCE_STATUS_TABLE is required for ingestion")
    now = int(time.time())
    try:
        postprocess.dynamodb.Table(postprocess.SOURCE_STATUS_TABLE).put_item(
            Item={
                "pk": key["pk"],
                "sk": f"INGEST#{key['sk']}",
                "expires_at": now + INGEST_LEASE_SECONDS,
            },
            ConditionExpression="attribute_not_exists(pk) OR expires_at <= :now",
            ExpressionAttributeValues={":now": now},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def _ingest(payload: Dict[str, Any]) -> Dict[str, Any]:
    item = payload.get("item") or {}
    source_id = (payload.get("source") or {}).get("id")
    reason = (payload.get("request_context") or {}).get("reason")
    if (
        not source_id
        or not item.get("id")
        or reason != "ingest"
        or payload.get("generate_detailed_summary")
    ):
        raise ValueError("Expected an ingestion record with both source and item IDs")

    key = {"pk": f"SOURCE#{source_id}", "sk": f"ITEM#{item['id']}"}
    # Check after claiming: delayed redelivery can outlive a previous lease.
    claimed = _claim_ingestion(key)
    table = postprocess.dynamodb.Table(postprocess.TABLE_NAME)
    existing = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
    if item.get("recover_excerpt"):
        if not can_restore(existing, item, time.time()):
            return {"status": "superseded"}
    elif existing:
        return {"status": "duplicate"}

    if not claimed:
        # Let SQS retry if the first worker crashes before committing.
        raise RuntimeError("Article ingestion is already in progress")
    if item.get("recover_excerpt"):
        text = excerpt_text(item.get("rss_excerpt") or "", existing["title"], existing["link"])
        if not text:
            return {"status": "no_excerpt"}
        return postprocess.restore_excerpt(payload, existing, text)

    article = collector.collect(payload)
    return postprocess.store_article(article)


def handle(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    if not isinstance(event, dict) or not isinstance(event.get("Records"), list):
        raise ValueError("Queue Worker requires SQS records")
    results = []
    for record in event["Records"]:
        # Let malformed messages and transient errors reach SQS retries and the DLQ.
        result = _ingest(json.loads(record["body"]))
        results.append({"message_id": record.get("messageId"), "result": result})
    return {"processed": len(results), "results": results}


def lambda_handler(event: Any, context: Any) -> Dict[str, Any]:
    return handle(event, context)
