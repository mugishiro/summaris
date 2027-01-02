"""Publisher metadata shared with the browser and the optional SSR frontend."""
import json
from pathlib import Path
from urllib.parse import urlparse

_catalog_file = Path(__file__).resolve().parents[2] / "sources.json"
_sources = json.loads(_catalog_file.read_text(encoding="utf-8"))
SOURCE_CATALOG = {source["id"]: source for source in _sources}
KNOWN_FEEDS = {host: source["feed_url"] for source in _sources for host in source["hosts"]}


def source_metadata(source_id: str) -> dict:
    metadata = SOURCE_CATALOG.get(source_id)
    if metadata:
        return metadata

    readable = source_id.replace("-", " ").replace("_", " ").title()
    return {
        "id": source_id,
        "name": readable,
        "url": "",
        "feed_url": None,
        "default_topics": ["general"],
    }


def resolve_feed_url(article_url: str | None, endpoint_url: str | None) -> str | None:
    if endpoint_url and urlparse(endpoint_url).path.lower().endswith(
        (".xml", ".rss", ".atom", ".rdf")
    ):
        return endpoint_url
    return KNOWN_FEEDS.get(urlparse(article_url or "").hostname, endpoint_url)
