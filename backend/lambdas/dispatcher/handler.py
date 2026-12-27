"""Fetch a feed conditionally and enqueue new articles within its configured limit."""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from hashlib import md5
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List
from urllib.parse import urlparse

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from backend.shared.url import ensure_source_link, normalize_url
from backend.shared import backlog
from backend.shared.feeds import resolve_feed_url as _resolve_feed_url


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

RAW_QUEUE_URL = os.getenv("RAW_QUEUE_URL", "")
FEED_USER_AGENT = os.getenv("DISPATCHER_FEED_USER_AGENT", "news-summary-dispatcher/0.1")
SUMMARY_TABLE_NAME = os.getenv("SUMMARY_TABLE_NAME", "")
STATUS_TABLE_NAME = os.getenv("SOURCE_STATUS_TABLE", "")
DEFAULT_NEW_ITEMS = 20
MAX_NEW_ITEMS = 50

sqs = boto3.client("sqs")
dynamodb = boto3.resource("dynamodb")
status_table = dynamodb.Table(STATUS_TABLE_NAME) if STATUS_TABLE_NAME else None
summary_table = dynamodb.Table(SUMMARY_TABLE_NAME) if SUMMARY_TABLE_NAME else None


def _send_message(event: Dict[str, Any]) -> Dict[str, Any]:
    if not RAW_QUEUE_URL:
        raise RuntimeError("RAW_QUEUE_URL environment variable must be set")

    body = json.dumps(event)
    try:
        response = sqs.send_message(QueueUrl=RAW_QUEUE_URL, MessageBody=body)
    except (ClientError, BotoCoreError) as exc:
        LOGGER.error("Failed to send message to SQS: %s", exc)
        raise
    return {
        "message_id": response.get("MessageId"),
        "sequence_number": response.get("SequenceNumber"),
    }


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


def _parse_feed(data: bytes) -> List[Dict[str, str]]:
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

        link = fields.get("link") or fields.get("guid") or next(
            (v for k, v in element.attrib.items() if _local_tag(k) in {"about", "resource"}), ""
        )
        if urlparse(link).scheme not in {"http", "https"} or not urlparse(link).hostname:
            continue
        entry = {"link": link, "title": fields.get("title", "")}
        published = next((fields[k] for k in ("pubdate", "date", "published", "updated") if k in fields), "")
        moment = _published_at(published)
        if moment:
            entry["published_at"] = moment.isoformat()
        excerpt = next((fields[k] for k in ("encoded", "content", "description", "summary") if k in fields), "")
        if excerpt:
            entry["rss_excerpt"] = excerpt[:8000]
        entries.append(entry)
    return entries


def _fetch_feed_entries(feed_url: str, headers: Dict[str, str]):
    request = urllib.request.Request(feed_url, headers={"User-Agent": FEED_USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return _parse_feed(response.read()), {
                "etag": response.headers.get("ETag"),
                "last_modified": response.headers.get("Last-Modified"),
            }
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, {}
        raise


def _build_item(source_id: str, entry: Dict[str, str]) -> Dict[str, Any]:
    raw_link = (entry.get("link") or "").strip()
    link = ensure_source_link(source_id, raw_link) or raw_link
    title = (entry.get("title") or "").strip()
    normalized_link, fingerprint = normalize_url(link)
    hashed = md5(normalized_link.encode("utf-8")).hexdigest() if normalized_link else md5(link.encode("utf-8")).hexdigest()
    item_id = f"{source_id}-{hashed}"
    published_at = entry.get("published_at")
    return {
        "link": link,
        "title": title,
        "id": item_id,
        "normalized_link": normalized_link,
        "link_fingerprint": fingerprint,
        "published_at": published_at,
    }


def _known_ids(source_id: str, items: list) -> set[str]:
    if not summary_table:
        return set()
    # BatchGetItem accepts up to 100 keys. Never treat a read error as "new".
    keys = [{"pk": f"SOURCE#{source_id}", "sk": f"ITEM#{item['id']}"} for item in items]
    known = set()
    for start in range(0, len(keys), 100):
        request = {SUMMARY_TABLE_NAME: {
            "Keys": keys[start:start + 100], "ProjectionExpression": "sk", "ConsistentRead": True,
        }}
        response = dynamodb.batch_get_item(RequestItems=request)
        if response.get("UnprocessedKeys"):
            raise RuntimeError("Incomplete batch read; retry the feed")
        known.update(row["sk"][5:] for row in response["Responses"][SUMMARY_TABLE_NAME])
    return known


def _add_entries(candidates, entries, source_id, feed_url, direct, now):
    latest = 0
    for entry in entries:
        if not entry.get("link") or (not direct and entry["link"] == feed_url):
            continue
        if not direct and entry.get("published_at"):
            # Don't re-import old articles once their 48h table records expire.
            timestamp = int(datetime.fromisoformat(entry["published_at"]).timestamp())
            latest = max(latest, timestamp)
            if timestamp <= now - backlog.MAX_AGE_SECONDS:
                continue
        item = _build_item(source_id, entry)
        if entry.get("rss_excerpt"):
            item["rss_excerpt"] = entry["rss_excerpt"]
        candidates.setdefault(item["id"], item)
    return latest


def _feed_headers(previous, event, now):
    interval = int(event.get("threshold_seconds") or 86400)
    if event.get("force_fetch") or now - int(previous.get("fetched_at", 0)) >= interval:
        return {}
    return {header: previous[field] for field, header in (
        ("etag", "If-None-Match"), ("last_modified", "If-Modified-Since")
    ) if previous.get(field)}


def handle(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    result = {**event, "enqueued": False, "messages_enqueued": 0, "duplicates_skipped": 0}
    if not event.get("should_fetch", True):
        return result

    source_id = event["source"]["id"]
    limit = event.get("max_new_items", DEFAULT_NEW_ITEMS)
    if type(limit) is not int or not 1 <= limit <= MAX_NEW_ITEMS:
        raise ValueError(f"max_new_items must be an integer between 1 and {MAX_NEW_ITEMS}")
    endpoint = event.get("endpoint", {}).get("url")
    direct = event.get("item", {}).get("link")
    feed_url = _resolve_feed_url(direct or endpoint, endpoint)
    now = int(time.time())
    metadata = {}
    checkpoint = None
    if direct:
        entries = [event["item"]]
    elif feed_url:
        checkpoint = {"pk": f"SOURCE#{source_id}", "sk": f"FEED#{feed_url}"}
        previous = status_table.get_item(Key=checkpoint, ConsistentRead=True).get("Item", {}) if status_table else {}
        entries, metadata = _fetch_feed_entries(feed_url, _feed_headers(previous, event, now))
        if entries is None:
            result["unchanged"] = True
            entries = []
    else:
        raise ValueError("A feed endpoint or explicit item link is required")

    pending = backlog.load_deferred(status_table, source_id, now) if checkpoint else {}
    candidates = pending.copy()
    latest = _add_entries(candidates, entries, source_id, feed_url, direct, now)
    known = _known_ids(source_id, list(candidates.values()))
    new = [item for key, item in candidates.items() if key not in known]
    result.update(feed_url=feed_url, duplicates_skipped=len(known))
    selected, overflow = new[:limit], new[limit:]
    if checkpoint:
        backlog.defer(status_table, source_id, overflow, pending, now)
    for item in selected:
        message = _send_message({
            "source": event["source"], "endpoint": {"url": feed_url}, "item": item,
            "request_context": {"reason": "ingest", "source_id": source_id},
        })
        result.setdefault("queue_message", message)
        result["enqueued"] = True
        result["messages_enqueued"] += 1
        LOGGER.info("Enqueued source=%s item=%s message_id=%s", source_id, item["id"], message["message_id"])

    result["deferred"] = len(overflow)
    if status_table and checkpoint:
        backlog.acknowledge(status_table, source_id, pending.keys() & (known | {x["id"] for x in selected}))
        # Keep the last full fetch time across 304 responses. The next run
        # must still drain saved articles even when the feed is unchanged.
        state = previous if result.get("unchanged") else {
            **checkpoint, **(metadata if not overflow else {}), "fetched_at": now,
            "entries": len(entries), "latest_published_at": latest,
        }
        status_table.put_item(Item={
            **checkpoint, **state, "checked_at": now, "expires_at": now + backlog.MAX_AGE_SECONDS,
            "enqueued": len(selected), "deferred": len(overflow),
        })
    LOGGER.info("Feed source=%s entries=%d known=%d sent=%d deferred=%d",
                source_id, len(entries), len(known), len(selected), len(overflow))
    return result


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    return handle(json.loads(event) if isinstance(event, str) else event, context)
