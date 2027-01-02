"""Turn a feed and the previous backlog into an ordered list of ingestion jobs."""
from dataclasses import dataclass
from datetime import datetime
from hashlib import md5

from backend.shared.article_index import can_restore
from backend.shared.backlog import MAX_AGE_SECONDS
from backend.shared.url import ensure_source_link, normalize_url


@dataclass
class Candidates:
    articles: dict[str, dict]
    latest_published_at: int


def build_item(source_id: str, entry: dict) -> dict:
    raw_link = entry["link"].strip()
    link = ensure_source_link(source_id, raw_link) or raw_link
    normalized, fingerprint = normalize_url(link)
    digest = md5((normalized or link).encode("utf-8")).hexdigest()
    item = {
        "id": f"{source_id}-{digest}",
        "link": link,
        "normalized_link": normalized,
        "link_fingerprint": fingerprint,
        "title": (entry.get("title") or "").strip(),
        "published_at": entry.get("published_at"),
    }
    if entry.get("rss_excerpt"):
        item["rss_excerpt"] = entry["rss_excerpt"]
    return item


def merge_excerpt(article: dict, extra: dict) -> dict:
    """Keep the first URL and queue position. Only fill missing text."""
    if article["link"] != extra["link"] or article.get("rss_excerpt"):
        return article
    if extra.get("rss_excerpt"):
        return {**article, "rss_excerpt": extra["rss_excerpt"]}
    return article


def collect_candidates(
    source_id: str, feed_url: str, entries: list[dict], pending: dict[str, dict], now: int
) -> Candidates:
    articles = {key: item.copy() for key, item in pending.items()}
    latest = 0
    for entry in entries:
        if not entry.get("link") or entry["link"] == feed_url:
            continue
        if entry.get("published_at"):
            published = int(datetime.fromisoformat(entry["published_at"]).timestamp())
            # Monitoring needs the newest publication even if the entire feed is old.
            latest = max(latest, published)
            if published <= now - MAX_AGE_SECONDS:
                continue

        item = build_item(source_id, entry)
        key = item["id"]
        if key in articles:
            item = merge_excerpt(articles[key], item)
        articles[key] = item
    return Candidates(articles, latest)


@dataclass
class Selection:
    selected: list[dict]
    overflow: list[dict]
    duplicates: set[str]


def select_articles(
    articles: dict, supplements: dict, stored: dict, now: int, limit: int
) -> Selection:
    """Only primary articles may create records. Supplements can repair existing ones."""
    new = []
    repairs = []
    duplicates = set()
    for key, item in articles.items():
        if key in supplements:
            item = merge_excerpt(item, supplements[key])
        if key not in stored:
            if not item.get("recover_excerpt"):
                new.append(item)
        elif item.get("rss_excerpt") and can_restore(stored[key], item, now):
            repairs.append({**item, "recover_excerpt": True})
        else:
            duplicates.add(key)

    for key, item in supplements.items():
        if key in articles or key not in stored:
            continue
        if item.get("rss_excerpt") and can_restore(stored[key], item, now):
            repairs.append({**item, "recover_excerpt": True})
    jobs = new + repairs
    return Selection(jobs[:limit], jobs[limit:], duplicates)
