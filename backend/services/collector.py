"""Fetch article text and fall back to a feed excerpt when available."""
from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from html import unescape
from typing import Any, Dict

from backend.shared.article_text import excerpt_text, html_to_text
from backend.shared.feeds import resolve_feed_url as _resolve_feed_url
from backend.shared.url import normalize_url


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

USER_AGENT = "news-summary-collector/0.1"
FEED_USER_AGENT = os.getenv("COLLECTOR_FEED_USER_AGENT", USER_AGENT)
MAX_ARTICLE_BYTES = int(os.getenv("MAX_ARTICLE_BYTES", "200000"))

LD_JSON_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.IGNORECASE | re.DOTALL)
ARTICLE_TYPES = {"Article", "NewsArticle", "ReportageNewsArticle", "AnalysisNewsArticle", "LiveBlogPosting"}
BBC_TEXT_BLOCK_RE = re.compile(r'<div[^>]+data-component=["\']text-block["\'][^>]*>(.*?)</div>', re.IGNORECASE | re.DOTALL)


def _coerce_text(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    if isinstance(value, list):
        parts = [_coerce_text(item) for item in value]
        joined = "\n".join(part for part in parts if part)
        return joined or None
    return None


def _extract_body_from_obj(obj: Any, fields: tuple[str, ...]) -> str | None:
    if isinstance(obj, list):
        for item in obj:
            text = _extract_body_from_obj(item, fields)
            if text:
                return text
        return None

    if not isinstance(obj, dict):
        return None

    kinds = obj.get("@type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    article = isinstance(kinds, list) and any(str(k) in ARTICLE_TYPES or str(k).endswith("Article") for k in kinds)
    if article or not kinds:
        for key in fields:
            text = _coerce_text(obj.get(key))
            if text:
                return text

    for nested_key in ("mainEntity", "@graph", "hasPart"):
        if nested_key in obj:
            text = _extract_body_from_obj(obj[nested_key], fields)
            if text:
                return text

    return None


def _load_ldjson_objects(payload: str) -> list[Any]:
    payload = payload.strip()
    if not payload:
        return []
    try:
        data = json.loads(payload)
        return data if isinstance(data, list) else [data]
    except json.JSONDecodeError:
        items: list[Any] = []
        decoder = json.JSONDecoder()
        idx = 0
        length = len(payload)
        while idx < length:
            try:
                obj, offset = decoder.raw_decode(payload, idx)
            except json.JSONDecodeError:
                break
            items.append(obj)
            idx = offset
            while idx < length and payload[idx].isspace():
                idx += 1
        return items


def _extract_structured_article(html: str, *, body_only: bool = False) -> str | None:
    # A publisher can put site metadata or a short description before the
    # NewsArticle in a different script. Prefer the explicit body globally.
    objects = [
        obj for match in LD_JSON_RE.finditer(html)
        for obj in _load_ldjson_objects(unescape(match.group(1)))
    ]
    body = _extract_body_from_obj(objects, ("articleBody",))
    if body:
        return body
    article = re.search(r"<article\b[^>]*>(.*?)</article>", html, re.IGNORECASE | re.DOTALL)
    if article and re.search(r"<p\b", article.group(1), re.IGNORECASE):
        return article.group(1)
    if body_only:
        return None
    return _extract_body_from_obj(objects, ("text", "body", "description"))


def _extract_bbc_article(html: str) -> str | None:
    blocks = BBC_TEXT_BLOCK_RE.findall(html)
    if not blocks:
        return None

    paragraphs = [html_to_text(block) for block in blocks]
    paragraphs = [p for p in paragraphs if p]
    if not paragraphs:
        return None

    article = "\n\n".join(paragraphs)
    article = re.sub(r"Share this page.*", "", article, flags=re.IGNORECASE | re.DOTALL)
    # BBC のページでは関連リンクが本文直後に連続するケースがあるため 5 行以上重複したら後方を削る
    lines = article.splitlines()
    cleaned: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            cleaned.append("")
            continue
        if cleaned and stripped == cleaned[-1]:
            continue
        cleaned.append(stripped)
    article = "\n".join(cleaned)
    return article.strip() or None


def _extract_article_text(url: str, html: str) -> str | None:
    if "bbc.com/news/" in url:
        article = _extract_bbc_article(html)
        if article:
            return article
    # NHK's preview page includes navigation and unrelated headlines. Only
    # accept an explicit article body from that page, otherwise use its feed.
    nhk = urlparse(url).hostname == "news.web.nhk"
    structured = _extract_structured_article(html, body_only=nhk)
    if structured or nhk:
        return html_to_text(structured) if structured else None
    return html_to_text(html)


RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


def _request_with_retry(
    url: str,
    headers: Dict[str, str],
    *,
    max_attempts: int = 4,
    base_sleep: float = 0.5,
    timeout: float = 10.0,
) -> tuple[bytes, Any]:
    attempt = 0
    sleep = base_sleep
    while attempt < max_attempts:
        attempt += 1
        request = urllib.request.Request(url, headers=headers)
        try:
            response = urllib.request.urlopen(request, timeout=timeout)
            try:
                body = response.read()
                return body, response
            finally:
                response.close()
        except urllib.error.HTTPError as exc:
            status = exc.code
            LOGGER.warning("HTTP error %s for %s (attempt %s/%s)", status, url, attempt, max_attempts)
            if status in RETRYABLE_STATUS_CODES and attempt < max_attempts:
                time.sleep(sleep)
                sleep = min(sleep * 2, 8.0)
                continue
            raise
        except urllib.error.URLError as exc:
            LOGGER.warning("URLError for %s (attempt %s/%s): %s", url, attempt, max_attempts, exc)
            if attempt < max_attempts:
                time.sleep(sleep)
                sleep = min(sleep * 2, 8.0)
                continue
            raise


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
        import xml.etree.ElementTree as ET

        root = ET.fromstring(feed_body)
    except Exception as exc:  # pylint: disable=broad-except
        LOGGER.warning("Failed to parse RSS feed %s: %s", feed_url, exc)
        return None

    target_norm = normalize_url(target_link)[0]
    content_ns = "{http://purl.org/rss/1.0/modules/content/}"
    atom_ns = "{http://www.w3.org/2005/Atom}"
    def _child_text(elem, local_name: str) -> str | None:
        for child in list(elem):
            tag = getattr(child, "tag", "")
            if isinstance(tag, str) and tag.split("}")[-1].lower() == local_name:
                text = (child.text or "").strip()
                if text:
                    return text
        return None

    def _iter_items():
        yielded: set[int] = set()
        for item in root.findall(".//item"):
            yielded.add(id(item))
            yield item
        for elem in root.iter():
            tag = getattr(elem, "tag", "")
            if isinstance(tag, str) and tag.split("}")[-1].lower() == "item" and id(elem) not in yielded:
                yielded.add(id(elem))
                yield elem
        for entry in root.findall(f".//{atom_ns}entry"):
            yield entry

    def _item_link(elem):
        link = _child_text(elem, "link")
        if link:
            return link
        for atom_link in elem.findall(f"{atom_ns}link"):
            href = atom_link.attrib.get("href")
            if href:
                return href.strip()
        guid = _child_text(elem, "guid")
        if guid:
            return guid
        for attr_key, attr_value in elem.attrib.items():
            if isinstance(attr_key, str) and attr_key.split("}")[-1].lower() in {"about", "resource"}:
                return attr_value.strip()
        return None

    def _item_content(elem):
        for tag in [
            f"{content_ns}encoded",
            "content:encoded",
            f"{atom_ns}content",
            "description",
            "summary",
        ]:
            found = elem.find(tag)
            if found is not None and (found.text or "").strip():
                return found.text
        for child in list(elem):
            tag = getattr(child, "tag", "")
            if isinstance(tag, str) and tag.split("}")[-1].lower() in {"encoded", "content", "description", "summary"}:
                text = (child.text or "").strip()
                if text:
                    return text
        return None

    for item in _iter_items():
        candidate_link = _item_link(item)
        if candidate_link and normalize_url(candidate_link)[0] == target_norm:
            content = _item_content(item)
            if content:
                return html_to_text(content)

    LOGGER.warning("No matching RSS entry found for link=%s feed=%s", target_link, feed_url)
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
        normalized_body = _extract_article_text(url, body)
        if normalized_body and normalized_body.strip() == (item.get("title") or "").strip():
            normalized_body = None

    duration = time.time() - start
    excerpt = item.pop("rss_excerpt", None)
    feed_entry_body = None
    if not normalized_body or len(normalized_body) < 200:
        # Scheduled ingestion already parsed the publisher feed once per batch.
        # A direct request or a missing archive can still require a fresh read.
        if not excerpt and feed_url and not (event.get("request_context") or {}).get("feed_checked"):
            excerpt = _fetch_feed_entry_text(feed_url, url)
        if excerpt:
            feed_entry_body = excerpt_text(excerpt, item.get("title") or "", url)
    used_rss = False
    if feed_entry_body:
        if not normalized_body:
            normalized_body = feed_entry_body
            used_rss = True
            LOGGER.info("Using RSS body because article content missing for %s", url)
        elif len(normalized_body) < 200 and len(feed_entry_body) > len(normalized_body):
            LOGGER.info("Replacing short article body with RSS content for %s", url)
            normalized_body = feed_entry_body
            used_rss = True

    if not normalized_body:
        # Keep a private record to deduplicate and accept a future excerpt.
        denied = isinstance(primary_error, urllib.error.HTTPError) and primary_error.code in {403, 404, 410}
        if ((primary_error is None or denied) and (event.get("request_context") or {}).get("reason") == "ingest"
                and item.get("title")):
            reason = primary_error.code if denied else "no_excerpt"
            LOGGER.warning("Headline only item=%s reason=%s", item.get("id"), reason)
            return {"source": event["source"], "item": item, "request_context": event["request_context"],
                    "metrics": {"body_unavailable": reason}}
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
