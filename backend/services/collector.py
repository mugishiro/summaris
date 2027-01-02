"""Fetch article text and fall back to a feed excerpt when available."""
from __future__ import annotations

import logging
import os
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Dict

from backend.shared.article_text import excerpt_text
from backend.services.article_html import extract_article_text
from backend.shared.feeds import resolve_feed_url as _resolve_feed_url
from backend.shared.url import normalize_url
from backend.shared.rss import parse_feed


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

USER_AGENT = "news-summary-collector/0.1"
FEED_USER_AGENT = os.getenv("COLLECTOR_FEED_USER_AGENT", USER_AGENT)
MAX_ARTICLE_BYTES = int(os.getenv("MAX_ARTICLE_BYTES", "200000"))

RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


def _request_with_retry(
    url: str,
    headers: Dict[str, str],
    *,
    max_attempts: int = 4,
    base_sleep: float = 0.5,
    timeout: float = 10.0,
) -> tuple[bytes, Any]:
    delay = base_sleep
    for attempt in range(1, max_attempts + 1):
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read(), response
        except urllib.error.URLError as exc:
            LOGGER.warning("Fetch failed %s (attempt %s/%s): %s", url, attempt, max_attempts, exc)
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in RETRYABLE_STATUS_CODES:
                raise
            if attempt == max_attempts:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 8.0)
    raise ValueError("max_attempts must be positive")


def fetch_body(url: str) -> str:
    """Fetch raw text from the target URL with retries."""
    body, response = _request_with_retry(url, headers={"User-Agent": USER_AGENT})
    charset = response.headers.get_content_charset("utf-8")
    return body.decode(charset, errors="replace")


def _fetch_feed_entry_text(feed_url: str | None, target_link: str) -> str | None:
    if not feed_url:
        return None

    LOGGER.info("Attempting RSS fallback feed=%s target=%s", feed_url, target_link)
    try:
        feed_body, _ = _request_with_retry(feed_url, headers={"User-Agent": FEED_USER_AGENT})
    except Exception as exc:  # pylint: disable=broad-except
        LOGGER.warning("Failed to fetch RSS feed %s: %s", feed_url, exc)
        return None

    try:
        entries = parse_feed(feed_body, excerpt_limit=None)
    except (ET.ParseError, ValueError) as exc:
        LOGGER.warning("Failed to parse RSS feed %s: %s", feed_url, exc)
        return None

    target = normalize_url(target_link)[0]
    for entry in entries:
        if entry.get("rss_excerpt") and normalize_url(entry["link"])[0] == target:
            return entry["rss_excerpt"]
    return None


def collect(event: Dict[str, Any]) -> Dict[str, Any]:
    """Collect a normalized article or the best available publisher excerpt."""
    start = time.time()
    item = dict(event.get("item", {}))
    url = item.get("link")
    if not url:
        raise ValueError("Missing item.link in event payload")
    raw_feed = event.get("endpoint", {}).get("url")
    feed_url = _resolve_feed_url(url, raw_feed)

    primary_error = None
    normalized_body = None
    LOGGER.info("Fetching article url=%s", url)
    try:
        body = fetch_body(url)
    except Exception as exc:  # Keep the original failure when no excerpt is available.
        LOGGER.warning("Primary fetch failed for %s: %s", url, exc)
        primary_error = exc
    else:
        normalized_body = extract_article_text(url, body)
        if normalized_body and normalized_body.strip() == (item.get("title") or "").strip():
            normalized_body = None

    duration = time.time() - start
    excerpt = item.pop("rss_excerpt", None)
    feed_entry_body = None
    if not normalized_body or len(normalized_body) < 200:
        # Scheduled ingestion already parsed the publisher feed once per batch.
        # A direct request or a missing archive can still require a fresh read.
        if (
            not excerpt
            and feed_url
            and not (event.get("request_context") or {}).get("feed_checked")
        ):
            excerpt = _fetch_feed_entry_text(feed_url, url)
        if excerpt:
            feed_entry_body = excerpt_text(excerpt, item.get("title") or "", url)
    used_rss = bool(feed_entry_body and len(feed_entry_body) > len(normalized_body or ""))
    if used_rss:
        normalized_body = feed_entry_body

    if not normalized_body:
        # Keep a private record to deduplicate and accept a future excerpt.
        denied = isinstance(primary_error, urllib.error.HTTPError) and primary_error.code in {
            403,
            404,
            410,
        }
        if (
            (primary_error is None or denied)
            and (event.get("request_context") or {}).get("reason") == "ingest"
            and item.get("title")
        ):
            reason = primary_error.code if denied else "no_excerpt"
            LOGGER.warning("Headline only item=%s reason=%s", item.get("id"), reason)
            return {
                "source": event["source"],
                "item": item,
                "request_context": event["request_context"],
                "metrics": {"body_unavailable": reason},
            }
        if primary_error:
            raise RuntimeError(f"Collector failed: {primary_error}") from primary_error
        raise RuntimeError("Collector failed: Unable to obtain article body")

    raw_bytes = normalized_body.encode("utf-8")
    if len(raw_bytes) > MAX_ARTICLE_BYTES:
        LOGGER.warning(
            "Article body larger than limit bytes=%s max=%s; truncating",
            len(raw_bytes),
            MAX_ARTICLE_BYTES,
        )
        normalized_body = raw_bytes[:MAX_ARTICLE_BYTES].decode("utf-8", errors="ignore")

    metrics: Dict[str, Any] = {"fetch_seconds": duration}
    if used_rss:
        metrics["fallback"] = "rss"
        metrics["sources"] = ["rss"]

    return {
        "source": event.get("source"),
        "item": item,
        "article_body": normalized_body,
        "metrics": metrics,
        "request_context": event.get("request_context"),
    }
