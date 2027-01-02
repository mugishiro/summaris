"""Normalize publisher text before dispatch, storage or recovery."""
import logging
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlparse

LOGGER = logging.getLogger(__name__)


class _HTMLTextExtractor(HTMLParser):
    """Extract visible text from feed HTML and preserve block boundaries."""

    _SKIP_TAGS = {"script", "style", "noscript"}
    _BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "main",
        "aside",
        "li",
        "ul",
        "ol",
        "br",
        "hr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    }

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self._BLOCK_TAGS and self._parts:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self._BLOCK_TAGS and self._parts:
            self._parts.append("\n")

    def handle_data(self, data):
        if self._skip_depth:
            return
        text = data.strip()
        if text:
            self._parts.append(unescape(text))

    def get_text(self) -> str:
        return " ".join(self._parts)


def html_to_text(payload: str) -> str:
    """Return plain text or an empty string if HTML extraction fails."""
    if "<" not in payload or ">" not in payload:
        return payload

    parser = _HTMLTextExtractor()
    try:
        parser.feed(payload)
    except Exception:  # pylint: disable=broad-except
        LOGGER.warning("HTML parsing failed")
        return ""

    text = parser.get_text()
    if not text:
        return ""

    # Collapse extra whitespace while preserving paragraph breaks.
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"[ \f\r\v]+", " ", text)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def excerpt_text(raw: str, title: str, url: str) -> str:
    text = html_to_text(raw).strip()
    if urlparse(url).hostname == "news.web.nhk" and text.endswith(("…", "...")) and "。" in text:
        text = text.rsplit("。", 1)[0] + "。"
    if not text or " ".join(text.split()) == " ".join(title.split()):
        return ""
    return text
