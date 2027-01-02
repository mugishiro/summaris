"""RSS, RDF and Atom use different names for the same article fields."""
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from backend.shared.article_text import excerpt_text


def _local_tag(tag: str) -> str:
    return tag.split("}")[-1].lower()


def _published_at(value: str) -> datetime | None:
    try:
        moment = parsedate_to_datetime(value)
    except (ValueError, TypeError):
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def parse_feed(data: bytes, *, excerpt_limit: int | None = 8000) -> list[dict[str, str]]:
    root = ET.fromstring(data)
    if _local_tag(root.tag) not in {"rss", "feed", "rdf"}:
        raise ValueError("Expected RSS, Atom or RDF")
    entries = []
    for element in root.iter():
        if _local_tag(element.tag) not in {"item", "entry"}:
            continue
        fields = {}
        for child in element:
            tag = _local_tag(child.tag)
            if tag == "link" and child.get("rel", "alternate") != "alternate":
                continue
            text = (child.text or "").strip()
            if tag == "link":
                text = child.get("href") or text
            if text:
                fields.setdefault(tag, text)

        link = (
            fields.get("link")
            or fields.get("guid")
            or next(
                (v for k, v in element.attrib.items() if _local_tag(k) in {"about", "resource"}), ""
            )
        )
        if urlparse(link).scheme not in {"http", "https"} or not urlparse(link).hostname:
            continue
        entry = {"link": link, "title": fields.get("title", "")}
        published = next(
            (fields[k] for k in ("pubdate", "date", "published", "updated") if k in fields), ""
        )
        moment = _published_at(published)
        if moment:
            entry["published_at"] = moment.isoformat()
        for field in ("encoded", "content", "description", "summary"):
            if field in fields:
                excerpt = excerpt_text(fields[field], entry["title"], link)
                if excerpt:
                    entry["rss_excerpt"] = excerpt[:excerpt_limit]
                    break
        entries.append(entry)
    return entries
