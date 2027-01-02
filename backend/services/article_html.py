"""Extract article text from publisher pages, without any network calls."""
import json
import re
from html import unescape
from typing import Any
from urllib.parse import urlparse

from backend.shared.article_text import html_to_text

LD_JSON_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
ARTICLE_TYPES = {
    "Article",
    "NewsArticle",
    "ReportageNewsArticle",
    "AnalysisNewsArticle",
    "LiveBlogPosting",
}
BBC_TEXT_BLOCK_RE = re.compile(
    r'<div[^>]+data-component=["\']text-block["\'][^>]*>(.*?)</div>', re.IGNORECASE | re.DOTALL
)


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
    article = isinstance(kinds, list) and any(
        str(k) in ARTICLE_TYPES or str(k).endswith("Article") for k in kinds
    )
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
        obj
        for match in LD_JSON_RE.finditer(html)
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
    # Adjacent paragraphs can contain the same link text.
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


def extract_article_text(url: str, html: str) -> str | None:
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
