"""Decode complete model responses and check them against the original text."""
import json
import logging
import re
import unicodedata
from typing import Any, Dict

from backend.shared.exceptions import ExternalServiceError
from backend.shared.japanese import japanese_lines, JP_TEXT_RE

LOGGER = logging.getLogger(__name__)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
TOKEN_SPLIT_RE = re.compile(r"""[\s、。・,;:!?（）()\[\]{}"'`]+""")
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


def _clean_summary_text(value: str) -> str:
    """Some models embed section headings inside the required JSON string."""
    lines = []
    in_summary = False
    for raw in value.splitlines():
        line = raw.strip()
        header = MARKDOWN_SECTION_RE.match(line) or PLAIN_SECTION_RE.match(line)
        if header and any(word in header[1].lower() for word in SUMMARY_KEYWORDS):
            if in_summary:
                break
            lines.clear()
            in_summary = True
            line = header[2].strip()
        elif MARKDOWN_SECTION_RE.match(line):
            if in_summary:
                break
            continue
        if not line or BULLET_PREFIX_RE.match(line) or line.lower().startswith(("summary", "diff")):
            continue
        if line not in lines:
            lines.append(line)
    return "\n".join(lines) or value.strip()


def _contains_japanese(text: str) -> bool:
    return bool(JP_TEXT_RE.search(text))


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
    return {word[i : i + 2] for word in words for i in range(len(word) - 1)}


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


def check_summary_quality(article: str, summaries: Dict[str, Any]) -> Dict[str, Any]:
    """Reject unrelated summaries when the source and summary share a language."""
    article = article or ""
    if not summaries:
        LOGGER.warning("Summaries missing, falling back to default response")
        return _fallback_summary()

    summary_detail = (summaries.get("summary_long") or "").strip()

    if article:
        article_has_jp = _contains_japanese(article)
        summary_has_jp = _contains_japanese(summary_detail)
        # Word overlap is unreliable across languages.
        if article_has_jp == summary_has_jp:
            if not _has_article_overlap(article, summary_detail):
                LOGGER.warning("Summary content appears unrelated to article; using fallback")
                return _fallback_summary()
    return summaries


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
    summary = japanese_lines(_clean_summary_text(value))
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
