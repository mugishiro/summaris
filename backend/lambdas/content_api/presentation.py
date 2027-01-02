"""Convert stored articles to the public API format for both list and detail."""
import time
from typing import Any, Dict, List, Optional

from backend.shared.article_index import visibility
from backend.shared.feeds import source_metadata
from backend.shared.url import ensure_source_link
from backend.shared.detail import pending_timed_out
from backend.shared.japanese import japanese_lines
from backend.shared.config import optional_int

DETAIL_TTL_SECONDS = optional_int("DETAIL_TTL_SECONDS", 43200)
PENDING_TIMEOUT = optional_int("DETAIL_PENDING_TIMEOUT_SECONDS", 900)


def _derive_summary_long(summaries: Dict[str, Any]) -> str:
    if not summaries:
        return ""
    for key in ("summary_long", "summary"):
        value = summaries.get(key)
        if isinstance(value, str):
            text = value.strip()
            if text:
                return text
    return ""


def _clean_optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    text = str(value).strip()
    return text or None


def _detect_languages(summary: str) -> Optional[List[str]]:
    if not summary:
        return None
    has_japanese = any(
        "\u3040" <= char <= "\u30ff" or "\u4e00" <= char <= "\u9faf" for char in summary
    )
    has_latin = any("A" <= char <= "Z" or "a" <= char <= "z" for char in summary)
    languages: List[str] = []
    if has_japanese:
        languages.append("日本語")
    if has_latin:
        languages.append("英語")
    return languages or None


def _derive_importance(updated_at: float, summary_long: str) -> str:
    now = time.time()
    age_hours = (now - updated_at) / 3600

    if summary_long and "要約を生成できませんでした" in summary_long:
        return "low"

    if age_hours <= 6:
        return "high"
    if age_hours <= 24:
        return "medium"

    return "low"


def epoch_seconds(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def format_epoch(value: Any) -> Optional[str]:
    epoch = epoch_seconds(value)
    if epoch is None or epoch <= 0:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def _body_source(raw_item: Dict[str, Any]) -> str:
    metrics = raw_item.get("metrics") or {}
    if metrics.get("body_unavailable"):
        return "headline_only"
    if metrics.get("fallback") == "rss":
        return "rss"
    # Older records sometimes list RSS even when the longer page text won.
    if "fetch_seconds" in metrics and "rss" not in (metrics.get("sources") or []):
        return "article"
    return "unknown"


def summary_state(row: dict, summary: str, now: float) -> tuple[str | None, str | None]:
    status = _clean_optional_str(row.get("detail_status"))
    reason = _clean_optional_str(row.get("detail_failure_reason"))
    if pending_timed_out(row, now, PENDING_TIMEOUT):
        return "failed", "timeout"
    if status != "ready":
        return status, reason
    if not summary or "要約を生成できませんでした" in summary:
        return "failed", reason
    expires = epoch_seconds(row.get("detail_expires_at"))
    if DETAIL_TTL_SECONDS > 0 and expires is not None and expires <= now:
        return "stale", reason
    return "ready", reason


def article_source(row: dict, metadata: dict) -> dict:
    site = metadata.get("url") or None
    link = row.get("link") or site or ""
    url = ensure_source_link(metadata["id"], link) or link
    return {
        "id": metadata["id"],
        "name": metadata["name"],
        "url": url,
        "articleUrl": url or None,
        "articleTitle": _clean_optional_str(row.get("title")) or metadata["name"],
        "siteUrl": site,
    }


def public_article(row: dict) -> dict | None:
    now = time.time()
    if visibility(row, now) != "public":
        return None
    metadata = source_metadata(row["pk"].removeprefix("SOURCE#"))
    created = epoch_seconds(row.get("created_at")) or epoch_seconds(row.get("updated_at")) or now
    updated = epoch_seconds(row.get("updated_at")) or created
    summary = _derive_summary_long(row.get("summaries"))
    status, reason = summary_state(row, summary, now)
    text = japanese_lines(summary) if status in ("ready", "stale") else ""
    return {
        "id": row["sk"].removeprefix("ITEM#"),
        "headline": row.get("title") or "(タイトル不明)",
        "summaryLong": text,
        "headlineJa": row.get("headline_translated") or None,
        "bodySource": _body_source(row),
        "createdAt": format_epoch(created),
        "updatedAt": format_epoch(updated),
        "publishedAt": _clean_optional_str(row.get("published_at")),
        "importance": _derive_importance(updated, text),
        "topics": metadata["default_topics"],
        "languages": _detect_languages(text),
        "detailStatus": status,
        "detailRequestedAt": format_epoch(row.get("detail_requested_at")),
        "detailReadyAt": format_epoch(row.get("detail_ready_at")),
        "detailExpiresAt": format_epoch(row.get("detail_expires_at")),
        "detailFailedAt": format_epoch(row.get("detail_failed_at")),
        "detailFailureReason": reason,
        "sources": [article_source(row, metadata)],
    }


def compact_article(item):
    """Omit only fields the static client already derives from other fields."""
    compact = {k: v for k, v in item.items() if v is not None and v != ""}
    sources = []
    for original in item["sources"]:
        source = {k: v for k, v in original.items() if v is not None}
        if source.get("articleUrl") == source.get("url"):
            source.pop("articleUrl", None)
        if source.get("articleTitle") == item["headline"]:
            source.pop("articleTitle")
        sources.append(source)
    compact["sources"] = sources
    return compact
