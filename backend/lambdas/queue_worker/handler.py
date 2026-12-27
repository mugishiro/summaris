"""Process one feed item or an on-demand summary request."""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, Iterable, List, Optional

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.services import collector, postprocess
from backend.shared.exceptions import DailySummaryLimitExceeded
from backend.shared.detail import mark_failed


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

SUMMARIZER_ARN = os.environ["SUMMARIZER_LAMBDA_ARN"]
SUMMARY_TABLE_NAME = (os.getenv("SUMMARY_TABLE_NAME") or "").strip()
ALERT_TOPIC_ARN = (os.getenv("ALERT_TOPIC_ARN") or "").strip()
# Longer than the worker's 240s timeout, shorter than SQS visibility (300s).
INGEST_LEASE_SECONDS = 255

lambda_client = boto3.client("lambda", config=Config(read_timeout=130, retries={"total_max_attempts": 1}))
dynamodb = boto3.resource("dynamodb") if SUMMARY_TABLE_NAME else None
sns_client = boto3.client("sns") if ALERT_TOPIC_ARN else None


def _invoke_lambda(function_arn: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Invoke a pipeline Lambda synchronously and parse the JSON response."""
    try:
        response = lambda_client.invoke(
            FunctionName=function_arn,
            InvocationType="RequestResponse",
            Payload=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )
    except (ClientError, BotoCoreError) as exc:
        LOGGER.error("Failed to invoke Lambda %s: %s", function_arn, exc)
        raise

    function_error = response.get("FunctionError")
    raw_payload = response.get("Payload")
    body = raw_payload.read() if raw_payload else b""

    if function_error:
        try:
            error = json.loads(body)
        except (ValueError, UnicodeError):
            error = {}
        if isinstance(error, dict) and error.get("errorType") == DailySummaryLimitExceeded.__name__:
            raise DailySummaryLimitExceeded("Daily summary limit reached")
        message = body.decode("utf-8", errors="replace")[:512]
        LOGGER.error("Lambda %s reported an error: %s", function_arn, message)
        raise RuntimeError(f"Lambda {function_arn} failed: {message}")

    if not body:
        return {}

    decoded = body.decode("utf-8", errors="replace")
    try:
        result = json.loads(decoded)
    except json.JSONDecodeError:
        LOGGER.warning("Lambda %s returned non-JSON payload: %s", function_arn, decoded[:200])
        raise RuntimeError(f"Lambda {function_arn} returned non-JSON payload")

    # Some handlers may return JSON stringified twice; unwrap if needed.
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except json.JSONDecodeError:
            LOGGER.warning("Lambda %s returned string result that is not JSON: %s", function_arn, result[:200])
            raise RuntimeError(f"Lambda {function_arn} returned unsupported payload format")
    if not isinstance(result, dict):
        raise RuntimeError(f"Lambda {function_arn} returned unexpected payload type: {type(result).__name__}")

    return result


def _is_detail_request(payload: Dict[str, Any]) -> bool:
    request_context = payload.get("request_context") or {}
    reason = (request_context.get("reason") or "").lower()
    if payload.get("generate_detailed_summary"):
        return True
    return reason in {"detail", "on_demand_summary", "manual_detail"}


def _detail_item_key(payload: Dict[str, Any]) -> Optional[Dict[str, str]]:
    source = (payload.get("source") or {}).get("id")
    item = (payload.get("item") or {}).get("id")
    if not source or not item:
        return None
    return {"pk": f"SOURCE#{source}", "sk": f"ITEM#{item}"}


def _mark_detail_failure(payload: Dict[str, Any], reason: str) -> bool:
    if not SUMMARY_TABLE_NAME or not dynamodb:
        LOGGER.debug("Detail failure occurred but SUMMARY_TABLE_NAME is not configured")
        return False
    key = _detail_item_key(payload)
    if not key:
        LOGGER.warning("Unable to resolve DynamoDB key for detail failure notification")
        return False

    table = dynamodb.Table(SUMMARY_TABLE_NAME)
    try:
        return mark_failed(table, key, payload["request_context"]["request_id"], reason)
    except (ClientError, BotoCoreError) as exc:
        LOGGER.warning("Failed to update detail failure status: %s", exc)
        return False


def _publish_alert(message: str, *, subject: str = "Detail generation failure") -> None:
    if not ALERT_TOPIC_ARN or not sns_client:
        return
    try:
        sns_client.publish(
            TopicArn=ALERT_TOPIC_ARN,
            Subject=subject[:100],
            Message=message,
        )
    except (ClientError, BotoCoreError) as exc:
        LOGGER.warning("Failed to publish failure alert: %s", exc)


def _load_article(payload: Dict[str, Any], detail: bool) -> Dict[str, Any]:
    """Read the normalized text that was archived on initial ingestion."""
    if detail and postprocess.RAW_BUCKET:
        key = f"raw/{payload['source']['id']}/{payload['item']['id']}.txt"
        try:
            obj = postprocess.s3_client.get_object(Bucket=postprocess.RAW_BUCKET, Key=key)
            with obj["Body"] as stream:
                body = stream.read(collector.MAX_ARTICLE_BYTES).decode("utf-8", errors="ignore")
            if body.strip():
                LOGGER.info("Reusing archived body for item=%s", payload["item"]["id"])
                return {**payload, "article_body": body, "metrics": {"archive_hit": True}}
        except (ClientError, BotoCoreError, OSError) as exc:
            LOGGER.info("Archive unavailable, fetching original: %s", exc)
    return collector.collect(payload)


def _claim_ingestion(key: Dict[str, str]) -> bool:
    """Keep short-lived claims out of the public articles table."""
    if not postprocess.SOURCE_STATUS_TABLE:
        raise RuntimeError("SOURCE_STATUS_TABLE is required for ingestion")
    now = int(time.time())
    try:
        dynamodb.Table(postprocess.SOURCE_STATUS_TABLE).put_item(
            Item={"pk": key["pk"], "sk": f"INGEST#{key['sk']}", "expires_at": now + INGEST_LEASE_SECONDS},
            ConditionExpression="attribute_not_exists(pk) OR expires_at <= :now",
            ExpressionAttributeValues={":now": now},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def _run_pipeline(payload: Dict[str, Any]) -> Dict[str, Any]:
    detail = _is_detail_request(payload)
    repair = not detail and (payload.get("item") or {}).get("recover_excerpt")
    attempt = (payload.get("request_context") or {}).get("request_id")
    key = _detail_item_key(payload)
    if dynamodb and key:
        # Check the saved article *after* claiming. An old delivery can arrive
        # long after an earlier worker has finished and its lease has expired.
        claimed = detail or _claim_ingestion(key)
        existing = dynamodb.Table(SUMMARY_TABLE_NAME).get_item(Key=key, ConsistentRead=True).get("Item", {})
        if detail and attempt and (existing.get("detail_request_id") != attempt
                                   or existing.get("detail_status") != "pending"):
            return {"status": "superseded"}
        if repair:
            item = payload["item"]
            if (existing.get("link") != item.get("link") or existing.get("expires_at", 0) <= time.time()
                    or not existing.get("metrics", {}).get("body_unavailable")):
                return {"status": "superseded"}
            if not claimed:
                raise RuntimeError("Article ingestion is already in progress")
            text = collector.excerpt_text(item.get("rss_excerpt") or "", existing["title"], existing["link"])
            if not text:
                return {"status": "no_excerpt"}
            return postprocess.restore_excerpt(payload, existing, text)
        if not detail and existing:
            return {"status": "duplicate"}
        if not claimed:
            # Acknowledge only committed articles. SQS can retry after the
            # visibility timeout even if the first worker crashes.
            raise RuntimeError("Article ingestion is already in progress")

    if repair:
        raise RuntimeError("Recovery requires the original stored article")
    step = "collector"
    try:
        current = _load_article(payload, detail)
        if detail:
            step = "summarizer"
            current = _invoke_lambda(SUMMARIZER_ARN, current)
        step = "postprocess"
        return postprocess.store(current)
    except Exception as exc:
        LOGGER.exception("%s failed for item=%s", step, payload.get("item", {}).get("id"))
        if detail and attempt:
            reason = "daily_limit" if isinstance(exc, DailySummaryLimitExceeded) else f"{step}_failed"
            if _mark_detail_failure(payload, reason):
                if reason != "daily_limit":
                    _publish_alert(f"Detail generation failed at {step} for {key}")
                # A controlled failure is retried by explicit user action only.
                return {"status": "failed", "reason": reason}
        raise


def _process_records(records: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for record in records:
        # Invalid records must reach the DLQ instead of being acknowledged.
        payload = json.loads(record["body"])
        if not _detail_item_key(payload) or _is_detail_request(payload):
            raise ValueError("Expected an ingestion record with both source and item IDs")
        result = _run_pipeline(payload)
        results.append(
            {
                "message_id": record.get("messageId"),
                "result": result,
            }
        )
    return results


def handle(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    if isinstance(event, str):
        try:
            event = json.loads(event)
        except json.JSONDecodeError:
            LOGGER.error("Received string event that is not valid JSON")
            raise

    if isinstance(event, dict) and "Records" in event:
        records = event.get("Records") or []
        results = _process_records(records)
        return {
            "processed": len(results),
            "results": results,
        }

    if not isinstance(event, dict):
        raise RuntimeError("Event payload must be a JSON object")

    return _run_pipeline(event)


def lambda_handler(event: Any, context: Any) -> Dict[str, Any]:
    return handle(event, context)
