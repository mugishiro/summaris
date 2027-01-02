"""Claim an on-demand request, read the article, generate and persist its summary."""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, Optional

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from backend.services import collector, postprocess
from backend.shared.detail import mark_failed
from backend.shared.exceptions import ConfigurationError, DailySummaryLimitExceeded
from backend.shared.config import get_int_env
from backend.shared.usage import reserve_attempt
from backend.lambdas.summarizer import models, summary_text

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)
MAX_DAILY_SUMMARIES = get_int_env("MAX_DAILY_SUMMARIES", 0)
PENDING_TIMEOUT = get_int_env("DETAIL_PENDING_TIMEOUT_SECONDS", 900)
USAGE_TABLE_NAME = os.getenv("SOURCE_STATUS_TABLE", "")
ALERT_TOPIC_ARN = os.getenv("ALERT_TOPIC_ARN", "")
sns_client = boto3.client("sns") if ALERT_TOPIC_ARN else None


def handle(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    # An older in-flight synchronous caller owns its own persistence.
    if "article_body" in event and _should_generate_detailed(event):
        return _generate(event)

    request = event.get("request_context") or {}
    attempt = request.get("request_id")
    source_id = (event.get("source") or {}).get("id")
    item_id = (event.get("item") or {}).get("id")
    if request.get("reason") != "detail" or not attempt or not source_id or not item_id:
        raise ValueError("Expected an on-demand summary request with article and request IDs")

    table = postprocess.dynamodb.Table(postprocess.TABLE_NAME)
    key = {"pk": f"SOURCE#{source_id}", "sk": f"ITEM#{item_id}"}
    record = _claim_attempt(table, key, attempt)
    if record is None:
        return {"status": "superseded"}

    step = "collector"
    try:
        article = _load_article(event, record)
        step = "summarizer"
        result = _generate({**article, "generate_detailed_summary": True})
        step = "postprocess"
        postprocess.put_detail(table, key, attempt, result)
    except Exception as exc:
        if (
            step == "postprocess"
            and isinstance(exc, ClientError)
            and exc.response["Error"]["Code"] == "ConditionalCheckFailedException"
        ):
            return {"status": "superseded"}
        reason = "daily_limit" if isinstance(exc, DailySummaryLimitExceeded) else f"{step}_failed"
        if not mark_failed(table, key, attempt, reason):
            return {"status": "superseded"}
        if reason != "daily_limit":
            LOGGER.exception("Detail generation failed at %s for %s", step, item_id)
            _notify_failure(key, step)
        return {"status": "failed", "reason": reason}

    if not article.get("metrics", {}).get("archive_hit"):
        postprocess.archive_raw_body(article)
    return {"status": "stored"}


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    if isinstance(event, str):
        event = json.loads(event)
    return handle(event, context)


def _coerce_requested_at(value: Any) -> Optional[int]:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
        if isinstance(value, str) and value.strip():
            return int(value.strip())
    except (TypeError, ValueError):
        return None
    return None


def _reserve_daily_summary() -> None:
    """Atomically cap paid generation attempts across all Lambda instances (UTC day)."""
    if MAX_DAILY_SUMMARIES <= 0:
        return
    if not USAGE_TABLE_NAME:
        raise ConfigurationError("SOURCE_STATUS_TABLE is required when limiting summaries")
    table = boto3.resource("dynamodb", region_name=models.REGION).Table(USAGE_TABLE_NAME)
    try:
        reserve_attempt(table, "SUMMARIES", MAX_DAILY_SUMMARIES)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise DailySummaryLimitExceeded("Daily summary limit reached") from exc
        raise


def _should_generate_detailed(event: Dict[str, Any]) -> bool:
    if event.get("generate_detailed_summary"):
        return True
    request_context = event.get("request_context") or {}
    if not isinstance(request_context, dict):
        return False
    reason = (request_context.get("reason") or "").strip().lower()
    if reason not in {"detail", "on_demand_summary", "manual_detail"}:
        return False
    requested_at = _coerce_requested_at(request_context.get("requested_at"))
    return requested_at is not None


def _generate(event: Dict[str, Any]) -> Dict[str, Any]:
    if "article_body" not in event:
        raise ValueError("Event missing article_body")

    reason = (event.get("request_context") or {}).get("reason")
    LOGGER.info(
        "Summarizer invoked for item=%s reason=%s detailed_flag=%s",
        (event.get("item") or {}).get("id"),
        reason,
        bool(event.get("generate_detailed_summary")),
    )

    prompt_config = models.load_prompt()
    prompt = models.build_prompt(prompt_config, event["article_body"])
    _reserve_daily_summary()

    summaries, metadata = models.generate(prompt)
    checked = summary_text.check_summary_quality(event["article_body"], summaries)
    return {**event, "summaries": checked, "llm": metadata}


def _claim_attempt(table, key: dict, attempt: str) -> Optional[dict]:
    """Only one delivery can spend the model budget for a pending request."""
    now = int(time.time())
    condition = [
        "detail_status = :pending",
        "detail_request_id = :id",
        "attribute_not_exists(detail_started_at)",
        "attribute_not_exists(#m.body_unavailable)",
        "(attribute_not_exists(expires_at) OR expires_at > :now)",
    ]
    values = {":pending": "pending", ":id": attempt, ":now": now}
    if PENDING_TIMEOUT > 0:
        condition.append("detail_requested_at > :cutoff")
        values[":cutoff"] = now - PENDING_TIMEOUT
    try:
        result = table.update_item(
            Key=key,
            UpdateExpression="SET detail_started_at = :now",
            ConditionExpression=" AND ".join(condition),
            ExpressionAttributeNames={"#m": "metrics"},
            ExpressionAttributeValues=values,
            ReturnValues="ALL_NEW",
        )
        return result["Attributes"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise


def _load_article(event: dict, record: dict) -> dict:
    if postprocess.RAW_BUCKET:
        try:
            obj = postprocess.s3_client.get_object(
                Bucket=postprocess.RAW_BUCKET,
                Key=postprocess.archive_key(event),
            )
            with obj["Body"] as stream:
                body = stream.read(collector.MAX_ARTICLE_BYTES).decode("utf-8", errors="ignore")
            if body.strip():
                return {**event, "article_body": body, "metrics": {"archive_hit": True}}
        except (ClientError, BotoCoreError, OSError) as exc:
            LOGGER.info("Archive unavailable, fetching original: %s", exc)
    # Only use the stored publisher URL, never a URL supplied in the request.
    item = {**event["item"], "link": record["link"], "title": record.get("title", "")}
    return collector.collect({**event, "item": item})


def _notify_failure(key: dict, step: str) -> None:
    if ALERT_TOPIC_ARN and sns_client:
        try:
            sns_client.publish(
                TopicArn=ALERT_TOPIC_ARN,
                Subject="Detail generation failure",
                Message=f"Detail generation failed at {step} for {key}",
            )
        except (ClientError, BotoCoreError) as exc:
            LOGGER.warning("Failed to publish failure alert: %s", exc)
