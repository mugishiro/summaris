"""HTTP validators and publication times for one publisher feed."""
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from backend.shared.rss import parse_feed
from backend.shared.backlog import MAX_AGE_SECONDS

FEED_USER_AGENT = os.getenv("DISPATCHER_FEED_USER_AGENT", "news-summary-dispatcher/0.1")


def fetch_entries(feed_url: str, headers: dict[str, str], *, timeout: int = 10):
    request = urllib.request.Request(feed_url, headers={"User-Agent": FEED_USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return parse_feed(response.read()), {
                "etag": response.headers.get("ETag"),
                "last_modified": response.headers.get("Last-Modified"),
            }
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, {}
        raise


def _feed_headers(previous, event, now):
    interval = int(event.get("threshold_seconds") or 86400)
    if event.get("force_fetch") or now - int(previous.get("fetched_at", 0)) >= interval:
        return {}
    return {
        header: previous[field]
        for field, header in (("etag", "If-None-Match"), ("last_modified", "If-Modified-Since"))
        if previous.get(field)
    }


@dataclass
class Feed:
    entries: list[dict]
    checkpoint: dict
    unchanged: bool

    def save(self, table, now: int, latest: int, sent: int, deferred: int) -> None:
        if table is None:
            return
        state = self.checkpoint.copy()
        if not self.unchanged:
            state.update(fetched_at=now, entries=len(self.entries), latest_published_at=latest)
            if deferred:
                # Require a full download next time when we hit the send limit.
                state.pop("etag", None)
                state.pop("last_modified", None)
        state.update(
            checked_at=now, expires_at=now + MAX_AGE_SECONDS, enqueued=sent, deferred=deferred
        )
        table.put_item(Item=state)


def read_feed(table, source_id: str, url: str, event: dict, now: int) -> Feed:
    key = {"pk": f"SOURCE#{source_id}", "sk": f"FEED#{url}"}
    previous = {}
    if table is not None:
        previous = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
    entries, metadata = fetch_entries(url, _feed_headers(previous, event, now))
    if entries is None:
        # A 304 advances checked_at but keeps the previous download time.
        return Feed([], {**key, **previous}, unchanged=True)
    return Feed(entries, {**key, **metadata}, unchanged=False)
