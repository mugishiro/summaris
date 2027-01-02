"""Fill gaps in Top Stories using this publisher's section feeds and story IDs."""
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.parse import urlparse

from backend.shared.article_text import excerpt_text
from backend.lambdas.dispatcher import feed
from backend.lambdas.dispatcher.articles import collect_candidates, merge_excerpt

LOGGER = logging.getLogger(__name__)
SOURCE_ID = "times-of-india"
SECTION_FEEDS = (
    "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms",
    "https://timesofindia.indiatimes.com/rssfeeds/296589292.cms",
    "https://timesofindia.indiatimes.com/rssfeedmostrecent.cms",
)


def story_id(link):
    """Only the publisher's numeric story ID is independent of title/slug changes."""
    url = urlparse(link)
    if url.hostname == "timesofindia.indiatimes.com" and url.scheme in {"http", "https"}:
        match = re.search(r"/articleshow/([0-9]+)\.cms$", url.path)
        if match:
            return match[1]
    return None


def cache_excerpts(table, stories: dict, now: int) -> None:
    if table is None or not stories:
        return
    with table.batch_writer() as writer:
        for story, item in stories.items():
            published = item.get("published_at")
            start = int(datetime.fromisoformat(published).timestamp()) if published else now
            expiry = min(start, now) + 86400
            if expiry > now:
                writer.put_item(
                    Item={
                        "pk": f"SOURCE#{SOURCE_ID}",
                        "sk": f"EXCERPT#{story}",
                        "text": item["rss_excerpt"],
                        "expires_at": expiry,
                    }
                )


def cached_excerpt(table, story: str, now: int) -> str | None:
    if table is None:
        return None
    key = {"pk": f"SOURCE#{SOURCE_ID}", "sk": f"EXCERPT#{story}"}
    row = table.get_item(Key=key).get("Item", {})
    if row.get("expires_at", 0) > now:
        return row.get("text")
    return None


def match_excerpts(table, articles: dict, sections: dict, now: int) -> dict:
    # A section can drop a story before it appears in Top Stories under a new URL.
    stories = {}
    for item in sections.values():
        story = story_id(item["link"])
        if story:
            stories[story] = item
    cache_excerpts(table, stories, now)

    matched = sections.copy()
    for key, item in articles.items():
        story = story_id(item["link"])
        if item.get("rss_excerpt") or not story:
            continue
        text = stories.get(story, {}).get("rss_excerpt") or cached_excerpt(table, story, now)
        if text:
            cleaned = excerpt_text(text, item["title"], item["link"])
            if cleaned:
                matched[key] = {**item, "rss_excerpt": cleaned}
    return matched


def supplements(table, articles: dict, now: int) -> dict:
    sections = {}
    for url in SECTION_FEEDS:
        try:
            entries, _ = feed.fetch_entries(url, {}, timeout=4)
            excerpts = [entry for entry in entries or [] if entry.get("rss_excerpt")]
            batch = collect_candidates(SOURCE_ID, url, excerpts, {}, now)
            for key, item in batch.articles.items():
                if key in sections:
                    item = merge_excerpt(sections[key], item)
                sections[key] = item
        except (OSError, ET.ParseError, ValueError):
            LOGGER.warning("Optional section feed unavailable: %s", url, exc_info=True)
    return match_excerpts(table, articles, sections, now)
