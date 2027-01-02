"""Prepare prompts and call the configured model with a bounded retry policy."""
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.shared.exceptions import ExternalServiceError
from backend.lambdas.summarizer.summary_text import (
    parse_bedrock_response,
    parse_cloudflare_response,
)
from backend.shared.config import get_env, get_int_env, get_float_env
from backend.shared.cloudflare import (
    CloudflareIntegrationError,
    call_cloudflare_ai,
    resolve_api_token,
)


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


BEDROCK_MODEL_ID = get_env("BEDROCK_MODEL_ID", "anthropic.claude-3-sonnet-20240229-v1:0")
SECRET_NAME = get_env("PROMPT_SECRET_NAME", "")
REGION = get_env("AWS_REGION", "ap-northeast-1")
PROMPT_BODY_CHAR_LIMIT = get_int_env("PROMPT_BODY_CHAR_LIMIT", 8000)
BEDROCK_MAX_ATTEMPTS = get_int_env("BEDROCK_MAX_ATTEMPTS", 5)
BEDROCK_BACKOFF_BASE_SECONDS = get_float_env("BEDROCK_BACKOFF_BASE_SECONDS", 5.0)
BEDROCK_BACKOFF_MAX_SECONDS = get_float_env("BEDROCK_BACKOFF_MAX_SECONDS", 60.0)
BEDROCK_MAX_TOKENS = get_int_env("BEDROCK_MAX_TOKENS", 2048)
THROTTLE_ERROR_CODES = {
    "ThrottlingException",
    "TooManyRequestsException",
    "ServiceUnavailableException",
}

SUMMARIZER_PROVIDER = get_env("SUMMARIZER_PROVIDER", "cloudflare").lower()
CLOUDFLARE_ACCOUNT_ID = get_env("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_API_TOKEN = get_env("CLOUDFLARE_API_TOKEN", "")
CLOUDFLARE_API_TOKEN_SECRET_NAME = get_env("CLOUDFLARE_API_TOKEN_SECRET_NAME", "")
CLOUDFLARE_MODEL_ID = get_env("CLOUDFLARE_MODEL_ID", "@cf/meta/llama-3-8b-instruct")
CLOUDFLARE_TIMEOUT_SECONDS = get_float_env("CLOUDFLARE_TIMEOUT_SECONDS", 40.0)
GUARDRAIL_PROMPT = (
    "出力する JSON は次の仕様に厳密に従ってください:\n"
    '- 出力は {"summary_long":"..."} の形式の JSON オブジェクト 1 つだけとし、余計な文字列や説明を付けない。\n'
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
                    raise ExternalServiceError(
                        f"Incomplete Bedrock response: {response.get('stopReason')}"
                    )
                return {
                    "content": [
                        {"type": "text", "text": part["text"]}
                        for part in response["output"]["message"]["content"]
                        if "text" in part
                    ]
                }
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
            LOGGER.exception(
                "Bedrock invocation failed on attempt %s/%s", attempt, BEDROCK_MAX_ATTEMPTS
            )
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


def generate(prompt: PromptPayload) -> tuple[dict, dict]:
    """Use the same Bedrock path for the default provider and a Cloudflare failure."""
    metadata = {}
    if SUMMARIZER_PROVIDER == "cloudflare":
        try:
            response = call_cloudflare(prompt)
            summaries = parse_cloudflare_response(response)
            return summaries, {
                "provider": "cloudflare",
                "model_id": CLOUDFLARE_MODEL_ID,
                "raw_response": response,
            }
        except ExternalServiceError as exc:
            LOGGER.warning("Cloudflare failed (%s); falling back to Bedrock", exc)
            metadata["fallback_origin"] = {
                "provider": "cloudflare",
                "model_id": CLOUDFLARE_MODEL_ID,
                "error": str(exc),
            }
    response = call_bedrock(prompt)
    metadata.update(provider="bedrock", model_id=BEDROCK_MODEL_ID, raw_response=response)
    return parse_bedrock_response(response), metadata
