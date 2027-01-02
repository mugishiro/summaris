"""Optional Cloudflare translation for deployments using Workers AI."""
import os
import logging
from typing import Any, Dict
import boto3

from backend.shared.cloudflare import (
    CloudflareIntegrationError,
    call_cloudflare_ai,
    resolve_api_token,
)

LOGGER = logging.getLogger(__name__)
CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_API_TOKEN = os.getenv("CLOUDFLARE_API_TOKEN", "")
CLOUDFLARE_API_TOKEN_SECRET_NAME = os.getenv("CLOUDFLARE_API_TOKEN_SECRET_NAME", "")
CLOUDFLARE_TRANSLATE_MODEL_ID = os.getenv("CLOUDFLARE_TRANSLATE_MODEL_ID", "@cf/meta/m2m100-1.2b")
CLOUDFLARE_TRANSLATE_TIMEOUT_SECONDS = float(
    os.getenv("CLOUDFLARE_TRANSLATE_TIMEOUT_SECONDS", "20")
)
CLOUDFLARE_TRANSLATE_SOURCE_LANG = os.getenv("CLOUDFLARE_TRANSLATE_SOURCE_LANG", "auto")
secrets_manager = boto3.client(
    "secretsmanager", region_name=os.getenv("TRANSLATE_REGION") or os.getenv("AWS_REGION")
)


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


def translate_with_cloudflare(text: str) -> str | None:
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
