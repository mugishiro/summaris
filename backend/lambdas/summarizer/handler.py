"""Generate structured Japanese news summaries on demand."""
from __future__ import annotations

import json
import logging
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, Optional

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.services import collector, postprocess
from backend.shared.detail import mark_failed
from backend.shared.exceptions import ConfigurationError, DailySummaryLimitExceeded, ExternalServiceError
from backend.shared.config import get_int_env as _get_int_env, get_float_env as _get_float_env
from backend.shared.cloudflare import (
    CloudflareIntegrationError,
    call_cloudflare_ai,
    resolve_api_token,
)


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


def _get_env(key: str, default: str | None = None, *, required: bool = False) -> str:
    value = os.getenv(key)
    if value is None or value == "":
        if required and default is None:
            raise ConfigurationError(f"Environment variable {key} must be set")
        return default if default is not None else ""
    return value


BEDROCK_MODEL_ID = _get_env("BEDROCK_MODEL_ID", "anthropic.claude-3-sonnet-20240229-v1:0")
SECRET_NAME = _get_env("PROMPT_SECRET_NAME", "")
REGION = _get_env("AWS_REGION", "ap-northeast-1")
PROMPT_BODY_CHAR_LIMIT = _get_int_env("PROMPT_BODY_CHAR_LIMIT", 8000)
BEDROCK_MAX_ATTEMPTS = _get_int_env("BEDROCK_MAX_ATTEMPTS", 5)
BEDROCK_BACKOFF_BASE_SECONDS = _get_float_env("BEDROCK_BACKOFF_BASE_SECONDS", 5.0)
BEDROCK_BACKOFF_MAX_SECONDS = _get_float_env("BEDROCK_BACKOFF_MAX_SECONDS", 60.0)
BEDROCK_MAX_TOKENS = _get_int_env("BEDROCK_MAX_TOKENS", 2048)
THROTTLE_ERROR_CODES = {"ThrottlingException", "TooManyRequestsException", "ServiceUnavailableException"}

SUMMARIZER_PROVIDER = _get_env("SUMMARIZER_PROVIDER", "cloudflare").lower()
CLOUDFLARE_ACCOUNT_ID = _get_env("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_API_TOKEN = _get_env("CLOUDFLARE_API_TOKEN", "")
CLOUDFLARE_API_TOKEN_SECRET_NAME = _get_env("CLOUDFLARE_API_TOKEN_SECRET_NAME", "")
CLOUDFLARE_MODEL_ID = _get_env("CLOUDFLARE_MODEL_ID", "@cf/meta/llama-3-8b-instruct")
CLOUDFLARE_TIMEOUT_SECONDS = _get_float_env("CLOUDFLARE_TIMEOUT_SECONDS", 40.0)
MAX_DAILY_SUMMARIES = _get_int_env("MAX_DAILY_SUMMARIES", 0)
USAGE_TABLE_NAME = _get_env("SOURCE_STATUS_TABLE", "")
PENDING_TIMEOUT = _get_int_env("DETAIL_PENDING_TIMEOUT_SECONDS", 900)
ALERT_TOPIC_ARN = _get_env("ALERT_TOPIC_ARN", "")
sns_client = boto3.client("sns") if ALERT_TOPIC_ARN else None

GUARDRAIL_PROMPT = (
    "出力する JSON は次の仕様に厳密に従ってください:\n"
    "- 出力は {\"summary_long\":\"...\"} の形式の JSON オブジェクト 1 つだけとし、余計な文字列や説明を付けない。\n"
    "- summary_long (500文字以内) は日本語で、入力本文に記載された事実のみを要約する。\n"
    "- 本文と無関係な出来事・他記事の情報・推測は一切含めない。本文で確認できない場合は summary_long に"
    "「本文から要約を生成できませんでした」と記載し、他フィールドも最小限にする。\n"
    "- JSON 以外のテキストやコードブロックは出力しない。"
)

bedrock = boto3.client(
    "bedrock-runtime",
    region_name=REGION,
    config=Config(retries={"max_attempts": 3, "mode": "standard"}),
)
secrets_manager = boto3.client("secretsmanager", region_name=REGION)


@dataclass
class PromptConfig:
    system: str
    user_template: str


@dataclass
class PromptPayload:
    system: str
    user: str


def load_prompt() -> PromptConfig:
    """Use the built-in prompt unless a Secrets Manager override is configured."""
    if not SECRET_NAME:
        return PromptConfig(
            system=(
                "You are a news editor. Summarize the supplied article in Japanese. "
                "Translate foreign-language facts into Japanese, ignoring navigation, menus and related links. "
                "Return a JSON object with a single summary_long field containing 2-4 Japanese sentences, "
                "at most 500 Japanese characters. Use only the supplied article, even if the events are unfamiliar."
            ),
            user_template="Summarize this article in Japanese:\n{article_body}\n\n{guidance}",
        )
    try:
        response = secrets_manager.get_secret_value(SecretId=SECRET_NAME)
    except (ClientError, BotoCoreError) as exc:
        raise ExternalServiceError(f"Failed to load prompt secret: {exc}") from exc

    secret = json.loads(response["SecretString"])
    return PromptConfig(
        system=secret.get("system_prompt", ""),
        user_template=secret.get("user_template", ""),
    )


def _prepare_article_excerpt(body: str) -> str:
    excerpt = (body or "").strip()
    if len(excerpt) > PROMPT_BODY_CHAR_LIMIT:
        excerpt = excerpt[:PROMPT_BODY_CHAR_LIMIT]
    if not excerpt:
        excerpt = "（本文が空でした。入力データを確認してください。）"
    return f"<article>\n{excerpt}\n</article>"


def build_prompt(config: PromptConfig, body: str) -> PromptPayload:
    """Prepare prompt text shared across LLM providers."""
    article_block = _prepare_article_excerpt(body)
    try:
        user_prompt = config.user_template.format(
            article_body=article_block,
            guidance=GUARDRAIL_PROMPT,
        )
    except KeyError as exc:
        raise RuntimeError(f"Prompt template missing placeholder: {exc}") from exc
    if "{guidance}" not in config.user_template:
        user_prompt = f"{user_prompt.rstrip()}\n\n{GUARDRAIL_PROMPT}"
    else:
        user_prompt = user_prompt.strip()
    return PromptPayload(system=config.system, user=user_prompt)


JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
TOKEN_SPLIT_RE = re.compile(r"""[\s、。・,;:!?（）()\[\]{}"'`]+""")
JAPANESE_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
MARKDOWN_SECTION_RE = re.compile(r"\*\*\s*([^\*]+?)\s*\*\*\s*[:：]\s*(.*)", re.IGNORECASE)
PLAIN_SECTION_RE = re.compile(r"^\s*([A-Za-z][A-Za-z _()-]*?)\s*[:：]\s*(.*)", re.IGNORECASE)
BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*・•●◎◦]|[0-9]+[.)])\s*")
SUMMARY_KEYWORDS = (
    "summary_long",
    "summary long",
    "long summary",
    "summary (500",
    "summary (120",
)


def _get_cloudflare_api_token() -> str:
    try:
        return resolve_api_token(
            inline_token=CLOUDFLARE_API_TOKEN,
            secret_name=CLOUDFLARE_API_TOKEN_SECRET_NAME,
            secrets_manager_client=secrets_manager,
        )
    except CloudflareIntegrationError as exc:
        raise ExternalServiceError(str(exc)) from exc


def _build_bedrock_request(prompt: PromptPayload) -> Dict[str, Any]:
    return {
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": BEDROCK_MAX_TOKENS,
        "temperature": 0.2,
        "system": prompt.system,
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt.user}]}],
    }


def _parse_structured_sections(text: str) -> Dict[str, str]:
    sections: Dict[str, str] = {}
    current_key: str | None = None
    buffer: list[str] = []

    def _flush():
        nonlocal current_key, buffer
        if current_key is not None:
            content = "\n".join(line for line in buffer if line.strip()).strip()
            sections[current_key] = content
        current_key = None
        buffer = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        markdown_match = MARKDOWN_SECTION_RE.match(line)
        if markdown_match:
            _flush()
            header = markdown_match.group(1).strip().lower()
            remainder = markdown_match.group(2).strip()
            current_key = header
            buffer = [remainder] if remainder else []
            continue

        plain_match = PLAIN_SECTION_RE.match(line)
        if plain_match and not line.strip().startswith(("-", "*", "・", "•", "●", "◎", "◦")):
            header = plain_match.group(1).strip().lower()
            remainder = plain_match.group(2).strip()
            if any(keyword in header for keyword in SUMMARY_KEYWORDS):
                _flush()
                current_key = header
                buffer = [remainder] if remainder else []
                continue

        if current_key is not None:
            buffer.append(line)

    _flush()
    return sections


def _clean_summary_text(value: str) -> str:
    text = value.strip()
    if not text:
        return ""

    sections = _parse_structured_sections(text)
    for key in sections:
        lowered = key.lower()
        if any(keyword in lowered for keyword in SUMMARY_KEYWORDS):
            text = sections[key]
            break
    lines = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if BULLET_PREFIX_RE.match(stripped):
            continue
        lowered = stripped.lower()
        if lowered.startswith("summary") or lowered.startswith("diff"):
            continue
        if MARKDOWN_SECTION_RE.match(stripped):
            continue
        cleaned = BULLET_PREFIX_RE.sub("", stripped).strip()
        if not cleaned:
            continue
        lines.append(cleaned)

    if lines:
        deduped: list[str] = []
        seen: set[str] = set()
        for line in lines:
            if line not in seen:
                deduped.append(line)
                seen.add(line)
        text = "\n".join(deduped)

    text = re.sub(r"\*\*\s*summary(?:\s+long)?\s*\*\*\s*[:：]\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^\s*summary(?:_long|\s+long)?[^:：]*[:：]\s*", "", text, flags=re.IGNORECASE)
    return text.strip()


def _contains_japanese(text: str) -> bool:
    return bool(JAPANESE_CHAR_RE.search(text))


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in TOKEN_SPLIT_RE.split(text):
        token = raw.strip()
        if not token:
            continue
        if _contains_japanese(token):
            tokens.append(token)
            continue
        lowered = token.lower()
        if len(lowered) < 3:
            continue
        tokens.append(lowered)
    return tokens


def _japanese_terms(text: str) -> set[str]:
    """Use distinct pairs within Kanji/Katakana runs, excluding particles."""
    words = re.findall(r"[一-龯々ァ-ヺー]{2,}", unicodedata.normalize("NFKC", text))
    return {word[i:i + 2] for word in words for i in range(len(word) - 1)}


def _has_article_overlap(article: str, summary: str) -> bool:
    if not article or not summary:
        return False
    if _contains_japanese(summary) and _contains_japanese(article):
        # A paraphrase rarely repeats an entire punctuation-delimited clause.
        # Require several shared terms, never just a sentence ending.
        if len(summary.strip()) >= 6 and summary.strip() in article:
            return True
        terms = _japanese_terms(summary)
        matches = terms & _japanese_terms(article)
        return len(matches) >= 2 and len(matches) * 5 >= len(terms)
    article_normalised = article.lower()
    tokens = _tokenize(summary)[:40]
    if not tokens:
        return False
    matches = 0
    for token in tokens:
        target = token if _contains_japanese(token) else token.lower()
        if target and target in article_normalised:
            matches += 1
    threshold = max(1, len(tokens) // 6)
    return matches >= threshold


def _fallback_summary() -> Dict[str, Any]:
    return {
        "summary_long": "",
    }


def _extract_japanese_lines(text: str) -> str:
    if not text:
        return ""
    segments = [segment.strip() for segment in text.splitlines() if segment.strip()]
    japanese_segments = [segment for segment in segments if _contains_japanese(segment)]
    if japanese_segments:
        return "\n".join(japanese_segments)
    return text.strip()


def _enforce_summary_quality(article: str, summaries: Dict[str, Any]) -> Dict[str, Any]:
    """Apply軽量な検証で本文との乖離を検出し、必要に応じてフォールバックする。"""
    article = article or ""
    if not summaries:
        LOGGER.warning("Summaries missing, falling back to default response")
        return _fallback_summary()

    summary_detail = (summaries.get("summary_long") or "").strip()

    if article:
        article_has_jp = _contains_japanese(article)
        summary_has_jp = _contains_japanese(summary_detail)
        # 言語が明らかに異なる（例: 英文本文 + 日本語要約）の場合は重複チェックをスキップ
        if article_has_jp == summary_has_jp:
            if not _has_article_overlap(article, summary_detail):
                LOGGER.warning("Summary content appears unrelated to article; using fallback")
                return _fallback_summary()
    return summaries


def call_bedrock(prompt: PromptPayload) -> Dict[str, Any]:
    """Invoke Bedrock with exponential backoff on throttling."""
    attempt = 0
    backoff = BEDROCK_BACKOFF_BASE_SECONDS
    request_payload = _build_bedrock_request(prompt)
    serialized = json.dumps(request_payload).encode("utf-8")

    while attempt < BEDROCK_MAX_ATTEMPTS:
        attempt += 1
        try:
            if "nova" in BEDROCK_MODEL_ID:
                response = bedrock.converse(
                    modelId=BEDROCK_MODEL_ID,
                    system=[{"text": prompt.system}],
                    messages=[{"role": "user", "content": [{"text": prompt.user}]}],
                    inferenceConfig={"maxTokens": BEDROCK_MAX_TOKENS, "temperature": 0.2},
                )
                if response.get("stopReason") != "end_turn":
                    raise ExternalServiceError(f"Incomplete Bedrock response: {response.get('stopReason')}")
                return {"content": [
                    {"type": "text", "text": part["text"]}
                    for part in response["output"]["message"]["content"] if "text" in part
                ]}
            response = bedrock.invoke_model(
                body=serialized,
                modelId=BEDROCK_MODEL_ID,
                accept="application/json",
                contentType="application/json",
            )
            return json.loads(response["body"].read())
        except (ClientError, BotoCoreError) as exc:
            error_code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if error_code in THROTTLE_ERROR_CODES and attempt < BEDROCK_MAX_ATTEMPTS:
                LOGGER.warning(
                    "Bedrock throttled (attempt %s/%s, code=%s). Sleeping %.1fs before retry.",
                    attempt,
                    BEDROCK_MAX_ATTEMPTS,
                    error_code,
                    backoff,
                )
                time.sleep(backoff)
                backoff = min(backoff * 2, BEDROCK_BACKOFF_MAX_SECONDS)
                continue
            LOGGER.exception("Bedrock invocation failed on attempt %s/%s", attempt, BEDROCK_MAX_ATTEMPTS)
            raise ExternalServiceError(f"Bedrock invocation failed: {exc}") from exc

    raise ExternalServiceError("Exceeded maximum Bedrock retry attempts")


def call_cloudflare(prompt: PromptPayload) -> Dict[str, Any]:
    """Invoke Cloudflare Workers AI text generation endpoint."""
    if not CLOUDFLARE_ACCOUNT_ID:
        raise ExternalServiceError("Cloudflare account ID must be configured")

    token = _get_cloudflare_api_token()

    payload = {
        "messages": [
            {"role": "system", "content": prompt.system},
            {"role": "user", "content": prompt.user},
        ]
    }

    try:
        return call_cloudflare_ai(
            account_id=CLOUDFLARE_ACCOUNT_ID,
            model_id=CLOUDFLARE_MODEL_ID,
            token=token,
            payload=payload,
            timeout_seconds=CLOUDFLARE_TIMEOUT_SECONDS,
        )
    except CloudflareIntegrationError as exc:
        raise ExternalServiceError(str(exc)) from exc


def _parse_summary_text(text: str) -> Dict[str, Any]:
    # A truncated response can contain Japanese text that looks usable.
    # Only accept a complete object, optionally wrapped in one Markdown fence.
    text = text.strip()
    fence = JSON_FENCE_RE.fullmatch(text)
    try:
        data = json.loads(fence.group(1) if fence else text)
    except json.JSONDecodeError as exc:
        raise ExternalServiceError("Invalid summary JSON") from exc
    value = data.get("summary_long") if isinstance(data, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ExternalServiceError("Missing summary_long")
    summary = _extract_japanese_lines(_clean_summary_text(value))
    if not summary or len(summary) > 500:
        raise ExternalServiceError("Invalid summary length")
    return {"summary_long": summary}


def parse_bedrock_response(raw: Dict[str, Any]) -> Dict[str, Any]:
    if raw.get("stop_reason", "end_turn") != "end_turn":
        raise ExternalServiceError("Incomplete Bedrock response")
    content = raw.get("content", [])
    if not content:
        raise RuntimeError("Bedrock response missing content")

    text_segments = [item.get("text", "") for item in content if item.get("type") == "text"]
    text = "\n".join(segment for segment in text_segments if segment).strip()
    if not text:
        raise RuntimeError("Bedrock response missing text content")
    return _parse_summary_text(text)


def parse_cloudflare_response(raw: Dict[str, Any]) -> Dict[str, Any]:
    result = raw.get("result") or {}
    text_candidates = [
        result.get("response"),
        result.get("output_text"),
        result.get("text"),
    ]
    text = ""
    for candidate in text_candidates:
        if isinstance(candidate, str) and candidate.strip():
            text = candidate.strip()
            break

    if not text:
        # Some Workers AI models return an array of message dicts
        messages = result.get("messages") or []
        if isinstance(messages, list):
            joined = []
            for message in messages:
                content = message.get("content")
                if isinstance(content, str):
                    joined.append(content)
            text = "\n".join(joined).strip()

    if not text:
        raise RuntimeError("Cloudflare response missing text content")

    return _parse_summary_text(text)


def parse_response(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Backward-compatible alias for existing unit tests."""
    return parse_bedrock_response(raw)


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
    now = int(time.time())
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    table = boto3.resource("dynamodb", region_name=REGION).Table(USAGE_TABLE_NAME)
    try:
        table.update_item(
            Key={"pk": "USAGE#SUMMARIES", "sk": day},
            UpdateExpression="SET expires_at = :expires ADD #count :one",
            ConditionExpression="attribute_not_exists(#count) OR #count < :limit",
            ExpressionAttributeNames={"#count": "count"},
            ExpressionAttributeValues={":expires": now + 172800, ":one": 1, ":limit": MAX_DAILY_SUMMARIES},
        )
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

    prompt_config = load_prompt()
    prompt = build_prompt(prompt_config, event["article_body"])
    _reserve_daily_summary()

    provider = SUMMARIZER_PROVIDER if SUMMARIZER_PROVIDER in {"bedrock", "cloudflare"} else "bedrock"
    if provider == "cloudflare":
        LOGGER.info("Calling Cloudflare model=%s", CLOUDFLARE_MODEL_ID)
        try:
            response = call_cloudflare(prompt)
            summaries = parse_cloudflare_response(response)
            llm_meta = {
                "provider": "cloudflare",
                "model_id": CLOUDFLARE_MODEL_ID,
                "raw_response": response,
            }
        except ExternalServiceError as exc:
            LOGGER.warning("Cloudflare summarization failed (%s); falling back to Bedrock", exc)
            response = call_bedrock(prompt)
            summaries = parse_bedrock_response(response)
            llm_meta = {
                "provider": "bedrock",
                "model_id": BEDROCK_MODEL_ID,
                "raw_response": response,
                "fallback_origin": {
                    "provider": "cloudflare",
                    "model_id": CLOUDFLARE_MODEL_ID,
                    "error": str(exc),
                },
            }
    else:
        LOGGER.info("Calling Bedrock model=%s tokens=%s", BEDROCK_MODEL_ID, BEDROCK_MAX_TOKENS)
        response = call_bedrock(prompt)
        summaries = parse_bedrock_response(response)
        llm_meta = {
            "provider": "bedrock",
            "model_id": BEDROCK_MODEL_ID,
            "raw_response": response,
        }
    summaries = _enforce_summary_quality(event["article_body"], summaries)

    return {
        **event,
        "summaries": summaries,
        "llm": llm_meta,
    }


def _claim_attempt(table, key: dict, attempt: str) -> Optional[dict]:
    """Only one delivery can spend the model budget for a pending request."""
    now = int(time.time())
    condition = [
        "detail_status = :pending", "detail_request_id = :id",
        "attribute_not_exists(detail_started_at)", "attribute_not_exists(#m.body_unavailable)",
        "(attribute_not_exists(expires_at) OR expires_at > :now)",
    ]
    values = {":pending": "pending", ":id": attempt, ":now": now}
    if PENDING_TIMEOUT > 0:
        condition.append("detail_requested_at > :cutoff")
        values[":cutoff"] = now - PENDING_TIMEOUT
    try:
        result = table.update_item(
            Key=key, UpdateExpression="SET detail_started_at = :now",
            ConditionExpression=" AND ".join(condition),
            ExpressionAttributeNames={"#m": "metrics"}, ExpressionAttributeValues=values,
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
                Bucket=postprocess.RAW_BUCKET, Key=postprocess.archive_key(event),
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
            sns_client.publish(TopicArn=ALERT_TOPIC_ARN, Subject="Detail generation failure",
                               Message=f"Detail generation failed at {step} for {key}")
        except (ClientError, BotoCoreError) as exc:
            LOGGER.warning("Failed to publish failure alert: %s", exc)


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
        if (step == "postprocess" and isinstance(exc, ClientError)
                and exc.response["Error"]["Code"] == "ConditionalCheckFailedException"):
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
