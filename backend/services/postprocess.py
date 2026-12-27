"""Persist feed metadata and generation results independently."""
from __future__ import annotations

import logging
import os
import re
import time
from decimal import Decimal
from typing import Any, Dict

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.shared.article_index import index_keys
from backend.shared.cloudflare import (
    CloudflareIntegrationError,
    call_cloudflare_ai,
    resolve_api_token,
)
from backend.shared.url import ensure_source_link
from backend.shared.headlines import cached_translation, title_hash, translate_headline


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

TABLE_NAME = os.getenv("SUMMARY_TABLE_NAME", "")
RAW_BUCKET = os.getenv("RAW_BUCKET_NAME")
ENABLE_TITLE_TRANSLATION = os.getenv("ENABLE_TITLE_TRANSLATION", "true").lower() == "true"
ENABLE_SUMMARY_TRANSLATION = os.getenv("ENABLE_SUMMARY_TRANSLATION", "true").lower() == "true"
TITLE_TRANSLATION_PROVIDER = os.getenv("TITLE_TRANSLATION_PROVIDER", "cloudflare")
TITLE_TRANSLATION_MODEL_ID = os.getenv("TITLE_TRANSLATION_MODEL_ID", "apac.amazon.nova-lite-v1:0")
MAX_DAILY_TITLE_TRANSLATIONS = int(os.getenv("MAX_DAILY_TITLE_TRANSLATIONS", "700"))
SOURCE_STATUS_TABLE = os.getenv("SOURCE_STATUS_TABLE", "")
TRANSLATE_REGION = os.getenv("TRANSLATE_REGION") or os.getenv("AWS_REGION")
DETAIL_TTL_SECONDS = int(os.getenv("DETAIL_TTL_SECONDS", "43200"))
SUMMARY_TTL_SECONDS = int(os.getenv("SUMMARY_TTL_SECONDS", "172800"))
CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_API_TOKEN = os.getenv("CLOUDFLARE_API_TOKEN", "")
CLOUDFLARE_API_TOKEN_SECRET_NAME = os.getenv("CLOUDFLARE_API_TOKEN_SECRET_NAME", "")
CLOUDFLARE_TRANSLATE_MODEL_ID = os.getenv("CLOUDFLARE_TRANSLATE_MODEL_ID", "@cf/meta/m2m100-1.2b")
CLOUDFLARE_TRANSLATE_TIMEOUT_SECONDS = float(os.getenv("CLOUDFLARE_TRANSLATE_TIMEOUT_SECONDS", "20"))
CLOUDFLARE_TRANSLATE_SOURCE_LANG = os.getenv("CLOUDFLARE_TRANSLATE_SOURCE_LANG", "auto")
SUMMARY_FALLBACK_MESSAGE = "本文から要約を生成できませんでした。"

dynamodb = boto3.resource("dynamodb")
s3_client = boto3.client("s3")
secrets_manager = boto3.client("secretsmanager", region_name=TRANSLATE_REGION or os.getenv("AWS_REGION"))
bedrock = boto3.client(
    "bedrock-runtime", region_name=TRANSLATE_REGION or os.getenv("AWS_REGION"),
    config=Config(connect_timeout=5, read_timeout=25, retries={"total_max_attempts": 1}),
)

_JP_CHAR_PATTERN = re.compile(r"[\u3040-\u30ff\u4e00-\u9faf]")


def _get_cloudflare_api_token() -> str | None:
    try:
        return resolve_api_token(
            inline_token=CLOUDFLARE_API_TOKEN,
            secret_name=CLOUDFLARE_API_TOKEN_SECRET_NAME,
            secrets_manager_client=secrets_manager,
        )
    except CloudflareIntegrationError as exc:
        LOGGER.warning("Failed to resolve Cloudflare token: %s", exc)
        return None


def _translate_with_cloudflare(text: str) -> str | None:
    if not CLOUDFLARE_ACCOUNT_ID:
        return None

    token = _get_cloudflare_api_token()
    if not token:
        return None

    original = text.strip()
    payload: Dict[str, Any] = {
        "text": text,
        "target_lang": "ja",
    }
    source_lang = CLOUDFLARE_TRANSLATE_SOURCE_LANG.strip().lower()
    if source_lang and source_lang != "auto":
        payload["source_lang"] = CLOUDFLARE_TRANSLATE_SOURCE_LANG

    try:
        data = call_cloudflare_ai(
            account_id=CLOUDFLARE_ACCOUNT_ID,
            model_id=CLOUDFLARE_TRANSLATE_MODEL_ID,
            token=token,
            payload=payload,
            timeout_seconds=CLOUDFLARE_TRANSLATE_TIMEOUT_SECONDS,
        )
    except CloudflareIntegrationError as exc:
        LOGGER.warning("Cloudflare translation request failed: %s", exc)
        return None

    result = data.get("result")
    if isinstance(result, dict):
        candidates = [
            result.get("translated_text"),
            result.get("translation"),
            result.get("response"),
            result.get("output_text"),
            result.get("text"),
        ]
        for candidate in candidates:
            if isinstance(candidate, str) and candidate.strip():
                cleaned = candidate.strip()
                if cleaned and cleaned != original:
                    return cleaned

        translations = result.get("translations")
        if isinstance(translations, list):
            for entry in translations:
                if isinstance(entry, dict):
                    candidate = entry.get("translation") or entry.get("text")
                    if isinstance(candidate, str) and candidate.strip():
                        cleaned = candidate.strip()
                        if cleaned and cleaned != original:
                            return cleaned
    elif isinstance(result, str) and result.strip():
        cleaned = result.strip()
        if cleaned != original:
            return cleaned

    LOGGER.warning("Cloudflare translation succeeded but no translated text found")
    return None


def _contains_japanese(text: str) -> bool:
    return bool(_JP_CHAR_PATTERN.search(text))


def _extract_japanese_text(value: str) -> str:
    """
    Keep only Japanese-containing segments and drop any leading non-Japanese characters.
    If no Japanese is found, return an empty string so callers can decide how to fallback.
    """
    if not value:
        return ""

    segments: list[str] = []
    for raw_line in value.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        match = _JP_CHAR_PATTERN.search(stripped)
        if not match:
            continue
        cleaned = stripped[match.start() :].strip()
        if cleaned:
            segments.append(cleaned)
    if segments:
        return "\n".join(segments).strip()

    match = _JP_CHAR_PATTERN.search(value)
    if match:
        return value[match.start() :].strip()
    return ""


def _translate_headline(title: str | None) -> str | None:
    if not ENABLE_TITLE_TRANSLATION:
        return None
    if not title:
        return None
    if TITLE_TRANSLATION_PROVIDER == "bedrock":
        usage_table = dynamodb.Table(SOURCE_STATUS_TABLE) if SOURCE_STATUS_TABLE else None
        return translate_headline(title, client=bedrock, model_id=TITLE_TRANSLATION_MODEL_ID,
                                  usage_table=usage_table, daily_limit=MAX_DAILY_TITLE_TRANSLATIONS)
    if _contains_japanese(title):
        return title

    translated = _translate_with_cloudflare(title)
    if translated:
        cleaned = translated.strip()
        if cleaned and cleaned != title.strip() and _contains_japanese(cleaned):
            return cleaned
    return None


def _translate_text_to_japanese(text: str | None) -> str | None:
    if not ENABLE_SUMMARY_TRANSLATION:
        return None
    if not text:
        return None

    original = text.strip()
    if not original:
        return None
    if _contains_japanese(original):
        return None

    translated = _translate_with_cloudflare(original)
    if translated:
        cleaned = translated.strip()
        japanese_only = _extract_japanese_text(cleaned)
        if japanese_only:
            return japanese_only
        if cleaned and cleaned != original and _contains_japanese(cleaned):
            return cleaned
    return None


def _truncate_title(title: str, max_length: int = 120) -> str:
    clean_title = (title or "").strip()
    if len(clean_title) <= max_length:
        return clean_title
    return clean_title[: max_length - 1].rstrip() + "…"


def _sanitize_for_dynamodb(value: Any) -> Any:
    """
    Recursively convert floats to Decimal for DynamoDB compatibility.
    DynamoDB disallows native float so we coerce via string to preserve precision.
    """
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _sanitize_for_dynamodb(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_for_dynamodb(v) for v in value]
    return value


def _coerce_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _load_existing_item(table, source_id: str, item_id: str) -> Dict[str, Any]:
    response = table.get_item(
        Key={"pk": f"SOURCE#{source_id}", "sk": f"ITEM#{item_id}"},
        ConsistentRead=True,
    )
    return response.get("Item") or {}


def _resolve_detail_context(payload: Dict[str, Any]) -> tuple[bool, int | None, str]:
    request_context = payload.get("request_context") or {}
    reason = (request_context.get("reason") or "").lower()
    requested_at = _coerce_int(request_context.get("requested_at"))
    has_detail_flag = bool(payload.get("generate_detailed_summary"))
    is_detail_reason = reason in {"detail", "on_demand_summary", "manual_detail"}
    is_detail_invocation = has_detail_flag or (is_detail_reason and requested_at is not None)
    return is_detail_invocation, requested_at, reason


def _prepare_summary_payload(
    payload: Dict[str, Any],
) -> tuple[Dict[str, Any], str]:

    summaries_payload = dict(payload.get("summaries") or {})
    raw_summary_original = (summaries_payload.get("summary_long") or "").strip()
    translated_summary = _translate_text_to_japanese(raw_summary_original)
    if translated_summary:
        summaries_payload["summary_long"] = translated_summary
    elif raw_summary_original:
        filtered_summary = _extract_japanese_text(raw_summary_original)
        if filtered_summary:
            summaries_payload["summary_long"] = filtered_summary
        elif not _contains_japanese(raw_summary_original):
            summaries_payload["summary_long"] = SUMMARY_FALLBACK_MESSAGE

    summaries_for_store: Dict[str, Any] = dict(summaries_payload)

    summary_long_value = (summaries_for_store.get("summary_long") or "").strip()
    if summary_long_value:
        filtered_summary_long = _extract_japanese_text(summary_long_value)
        if filtered_summary_long:
            summary_long_value = filtered_summary_long
            summaries_for_store["summary_long"] = filtered_summary_long
        elif not _contains_japanese(summary_long_value):
            summary_long_value = SUMMARY_FALLBACK_MESSAGE
            summaries_for_store["summary_long"] = SUMMARY_FALLBACK_MESSAGE

    return summaries_for_store, summary_long_value


def put_summary(payload: Dict[str, Any]) -> None:
    if not TABLE_NAME:
        raise RuntimeError("SUMMARY_TABLE_NAME must be configured")
    table = dynamodb.Table(TABLE_NAME)
    source_id = payload["source"]["id"]
    article = payload["item"]
    key = {"pk": f"SOURCE#{source_id}", "sk": f"ITEM#{article['id']}"}
    detail, requested_at, _ = _resolve_detail_context(payload)
    attempt = (payload.get("request_context") or {}).get("request_id")
    now = int(time.time())

    # A detail job owns only the summary fields. Feed redeliveries can update
    # metadata but must not reset an in-progress or completed summary.
    existing = {} if detail and attempt else _load_existing_item(table, source_id, article["id"])
    values = {":now": now}
    updates = ["updated_at = :now"]
    options = {}
    remove = []
    if not (detail and attempt):
        link = ensure_source_link(source_id, article["link"]) or article["link"]
        title = article["title"]
        translation = cached_translation(existing, title)
        if not translation and not payload.get("metrics", {}).get("body_unavailable"):
            translation = _translate_headline(title)
        fields = {"title": _truncate_title(title), "link": link, "metrics": payload.get("metrics", {})}
        if fields["metrics"].get("body_unavailable"):
            remove.extend(["list_pk", "list_sk"])
        else:
            fields.update(index_keys(existing.get("created_at", now), article["id"]))
        if article.get("published_at"):
            fields["published_at"] = article["published_at"]
        if translation:
            fields.update(headline_translated=translation, headline_translation_hash=title_hash(title))
        elif existing.get("headline_translated"):
            remove.extend(["headline_translated", "headline_translation_hash"])
        options["ExpressionAttributeNames"] = {f"#{k}": k for k in fields}
        for name, value in fields.items():
            updates.append(f"#{name} = :{name}")
            values[f":{name}"] = value
        updates.append("created_at = if_not_exists(created_at, :now)")

    if detail:
        summaries, text = _prepare_summary_payload(payload)
        if attempt and (not text or "要約を生成できませんでした" in text):
            raise ValueError("No usable Japanese summary")
        payload["summaries"] = summaries
        values.update({":summaries": summaries, ":ready": "ready"})
        updates.extend(["summaries = :summaries", "detail_status = :ready", "detail_ready_at = :now"])
        remove.extend(["detail_failure_reason", "detail_failed_at"])
        if attempt:
            options["ConditionExpression"] = "detail_status = :pending AND detail_request_id = :attempt"
            values.update({":pending": "pending", ":attempt": attempt})
            # A missing archive can force a fresh fetch from a different source.
            metrics = payload.get("metrics") or {}
            if "fetch_seconds" in metrics:
                options["ExpressionAttributeNames"] = {"#metrics": "metrics"}
                updates.append("#metrics = :metrics")
                values[":metrics"] = metrics
        else:
            options["ConditionExpression"] = "attribute_not_exists(detail_request_id)"
        if requested_at is not None:
            updates.append("detail_requested_at = :requested")
            values[":requested"] = requested_at
        if DETAIL_TTL_SECONDS > 0:
            updates.append("detail_expires_at = :detail_expiry")
            values[":detail_expiry"] = now + DETAIL_TTL_SECONDS
    else:
        updates.extend([
            "detail_status = if_not_exists(detail_status, :partial)",
            "summaries = if_not_exists(summaries, :empty)",
        ])
        values.update({":partial": "partial", ":empty": {}})

    if SUMMARY_TTL_SECONDS > 0 and not (detail and attempt):
        # Article retention starts once. A summary has its own cache deadline.
        updates.append("expires_at = if_not_exists(expires_at, :expiry)")
        values[":expiry"] = now + SUMMARY_TTL_SECONDS
    expression = "SET " + ", ".join(updates)
    if remove:
        expression += " REMOVE " + ", ".join(remove)
    table.update_item(Key=key, UpdateExpression=expression,
                      ExpressionAttributeValues=_sanitize_for_dynamodb(values), **options)


def archive_raw_body(payload: Dict[str, Any]) -> str | None:
    """Optionally upload the raw article to S3 for auditing."""
    if not RAW_BUCKET or "article_body" not in payload:
        return None
    key = f"raw/{payload['source']['id']}/{payload['item']['id']}.txt"
    try:
        s3_client.put_object(
            Bucket=RAW_BUCKET,
            Key=key,
            Body=payload["article_body"].encode("utf-8"),
            ContentType="text/plain; charset=utf-8",
        )
    except (ClientError, BotoCoreError) as exc:
        LOGGER.warning("Failed to archive raw body: %s", exc)
        return None
    return key


def restore_excerpt(payload: Dict[str, Any], existing: dict, text: str) -> dict:
    """Make an unavailable article visible only once its exact excerpt is archived."""
    if not archive_raw_body({**payload, "article_body": text}):
        raise RuntimeError("Cannot publish a recovered excerpt without an archive")
    title = existing["title"]
    values = {":rss": {"fallback": "rss", "sources": ["rss"]}, ":link": existing["link"],
              ":title": title, ":now": int(time.time())}
    keys = index_keys(existing["created_at"], existing["sk"].removeprefix("ITEM#"))
    values.update({":pk": keys["list_pk"], ":sk": keys["list_sk"], ":created": existing["created_at"]})
    update = "SET #m = :rss, list_pk = :pk, list_sk = :sk"
    if not cached_translation(existing, title):
        translated = _translate_headline(title)
        if translated:
            update += ", headline_translated = :translated, headline_translation_hash = :hash"
            values.update({":translated": translated, ":hash": title_hash(title)})
    try:
        dynamodb.Table(TABLE_NAME).update_item(
            Key={"pk": existing["pk"], "sk": existing["sk"]},
            UpdateExpression=update,
            ConditionExpression=("attribute_exists(#m.body_unavailable) AND expires_at > :now "
                                 "AND #link = :link AND #title = :title AND created_at = :created"),
            ExpressionAttributeNames={"#m": "metrics", "#link": "link", "#title": "title"},
            ExpressionAttributeValues=values,
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return {"status": "superseded"}
        raise
    return {"status": "recovered"}


def store(event: Dict[str, Any]) -> Dict[str, Any]:
    LOGGER.info("Persisting summary for item id=%s", event["item"].get("id"))
    archive_key = None if event.get("metrics", {}).get("archive_hit") else archive_raw_body(event)
    put_summary(event)
    return {
        "status": "stored",
        "summary_table": TABLE_NAME,
        "raw_archive_key": archive_key,
        "input": {k: v for k, v in event.items() if k != "article_body"},
    }
