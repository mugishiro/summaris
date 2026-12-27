import json

import pytest

from backend.lambdas.dispatcher import handler as dispatcher  # noqa: E402


class StubSQS:
    def __init__(self, response=None):
        self.calls = []
        self._response = response or {"MessageId": "msg-1", "SequenceNumber": "seq-1"}

    def send_message(self, **kwargs):
        self.calls.append(kwargs)
        return self._response


def test_handle_skips_enqueue_when_flag_false(monkeypatch: pytest.MonkeyPatch):
    stub = StubSQS()
    monkeypatch.setattr(dispatcher, "sqs", stub)
    monkeypatch.setattr(dispatcher, "RAW_QUEUE_URL", "https://sqs.example.com/queue")

    event = {"should_fetch": False, "source": {"id": "bbc-world"}}
    result = dispatcher.handle(event, context=None)

    assert result["enqueued"] is False
    assert stub.calls == []


def test_handle_enqueues_when_flag_true(monkeypatch: pytest.MonkeyPatch):
    stub = StubSQS({"MessageId": "msg-123", "SequenceNumber": "seq-456"})
    monkeypatch.setattr(dispatcher, "sqs", stub)
    monkeypatch.setattr(dispatcher, "RAW_QUEUE_URL", "https://sqs.example.com/queue")
    monkeypatch.setattr(dispatcher, "_resolve_feed_url", lambda article, endpoint: "https://feed.example.com/rss")
    monkeypatch.setattr(
        dispatcher,
        "_fetch_feed_entries",
        lambda feed_url, headers: ([
            {"link": "https://www3.nhk.or.jp/news/article1.html", "title": "Title 1"}
        ], {}),
    )

    event = {
        "should_fetch": True,
        "source": {"id": "nhk-news"},
        "endpoint": {"url": "https://www3.nhk.or.jp/news/"},
    }
    result = dispatcher.handle(event, context=None)

    assert result["enqueued"] is True
    assert result["queue_message"] == {"message_id": "msg-123", "sequence_number": "seq-456"}
    assert len(stub.calls) == 1
    sent_body = json.loads(stub.calls[0]["MessageBody"])
    assert sent_body["source"]["id"] == "nhk-news"
    assert sent_body["item"]["link"] == "https://www3.nhk.or.jp/news/article1.html"
    assert sent_body["item"]["id"].startswith("nhk-news-")


def test_handle_enqueues_multiple_entries(monkeypatch: pytest.MonkeyPatch):
    stub = StubSQS({"MessageId": "msg-abc", "SequenceNumber": "seq-xyz"})
    monkeypatch.setattr(dispatcher, "sqs", stub)
    monkeypatch.setattr(dispatcher, "RAW_QUEUE_URL", "https://sqs.example.com/queue")
    monkeypatch.setattr(dispatcher, "_resolve_feed_url", lambda article, endpoint: "https://example.com/feed")
    monkeypatch.setattr(
        dispatcher,
        "_fetch_feed_entries",
        lambda feed_url, headers: ([
            {"link": "https://example.com/article-1", "title": "First"},
            {"link": "https://example.com/article-2", "title": "Second"},
        ], {}),
    )

    event = {
        "should_fetch": True,
        "source": {"id": "bbc-world"},
        "endpoint": {"url": "https://www.bbc.com/news/world"},
    }

    result = dispatcher.handle(event, context=None)

    assert result["enqueued"] is True
    assert result["messages_enqueued"] == 2
    assert len(stub.calls) == 2
    payloads = [json.loads(call["MessageBody"]) for call in stub.calls]
    links = {payload["item"]["link"] for payload in payloads}
    assert links == {"https://example.com/article-1", "https://example.com/article-2"}


def test_feed_errors_empty_and_unchanged(news_db, monkeypatch):
    from email.message import Message
    from io import BytesIO
    from urllib.error import HTTPError
    from xml.etree.ElementTree import ParseError

    stub = StubSQS()
    monkeypatch.setattr(dispatcher, "sqs", stub)
    monkeypatch.setattr(dispatcher, "RAW_QUEUE_URL", "queue")
    endpoint = "https://example.com/rss.xml"
    event = {"source": {"id": "bbc-world"}, "endpoint": {"url": endpoint}}
    response = BytesIO(b"<rss>")
    response.headers = {"ETag": "abc"}
    monkeypatch.setattr(dispatcher.urllib.request, "urlopen", lambda *a, **k: response)
    with pytest.raises(ParseError):
        dispatcher.handle(event, None)
    assert dispatcher.status_table.scan()["Count"] == 0
    response = BytesIO(b"<rss><channel/></rss>")
    response.headers = {"ETag": "abc"}
    assert dispatcher.handle(event, None)["messages_enqueued"] == 0

    def unchanged(req, **kwargs):
        assert req.get_header("If-none-match") == "abc"
        raise HTTPError(endpoint, 304, "unchanged", Message(), None)

    monkeypatch.setattr(dispatcher.urllib.request, "urlopen", unchanged)
    assert dispatcher.handle(event, None)["unchanged"]
    assert not stub.calls


def test_limit_after_dedup_and_rss_fallback(news_db, monkeypatch):
    stub = StubSQS()
    monkeypatch.setattr(dispatcher, "sqs", stub)
    monkeypatch.setattr(dispatcher, "RAW_QUEUE_URL", "queue")
    entries = [{"link": f"https://example.com/{i}", "title": "Title"} for i in range(20)]
    for entry in entries:
        item = dispatcher._build_item("bbc-world", entry)
        news_db.put_item(Item={"pk": "SOURCE#bbc-world", "sk": f"ITEM#{item['id']}"})
    entries += dispatcher._parse_feed(b"""<rss><channel>
        <item><link>https://example.com/new</link><title>New</title><description>Body</description></item>
        <item><link>https://example.com/new?utm_source=feed</link><title>New</title></item>
        </channel></rss>""")
    monkeypatch.setattr(dispatcher, "_fetch_feed_entries", lambda *a: (entries, {}))
    event = {"source": {"id": "bbc-world"}, "endpoint": {"url": "https://example.com/rss.xml"}}
    result = dispatcher.handle(event, None)
    assert result["duplicates_skipped"] == 20 and result["messages_enqueued"] == 1
    assert json.loads(stub.calls[0]["MessageBody"])["item"]["rss_excerpt"] == "Body"


def test_capped_feed_does_not_cache_validators(news_db, monkeypatch):
    monkeypatch.setattr(dispatcher, "sqs", StubSQS())
    monkeypatch.setattr(dispatcher, "RAW_QUEUE_URL", "queue")
    entries = [{"link": f"https://example.com/{i}", "title": "Title"} for i in range(21)]
    monkeypatch.setattr(dispatcher, "_fetch_feed_entries", lambda *a: (entries, {"etag": "abc"}))
    event = {"source": {"id": "bbc-world"}, "endpoint": {"url": "https://example.com/rss.xml"}}
    assert dispatcher.handle(event, None)["messages_enqueued"] == 20
    assert "etag" not in dispatcher.status_table.scan()["Items"][0]


def test_deferred_articles_survive_feed_rotation_and_failed_sends(news_db, monkeypatch):
    items = [{"link": f"https://example.com/{i}", "title": str(i), "rss_excerpt": "excerpt"}
             for i in range(23)]
    event = {"source": {"id": "bbc-world"}, "endpoint": {"url": "https://example.com/rss.xml"}}
    delivered = []

    def send(payload):
        delivered.append(payload["item"])
        return {"message_id": "ok"}

    monkeypatch.setattr(dispatcher, "_send_message", send)
    monkeypatch.setattr(dispatcher, "_fetch_feed_entries", lambda *args: (items, {"etag": "old"}))
    assert dispatcher.handle(event, None)["deferred"] == 3
    pending = dispatcher.backlog.load_deferred(dispatcher.status_table, "bbc-world", 0)
    assert [item["title"] for item in pending.values()] == ["20", "21", "22"]
    stored = list(pending)[1]
    news_db.put_item(Item={"pk": "SOURCE#bbc-world", "sk": "ITEM#" + stored})
    monkeypatch.setattr(dispatcher, "_fetch_feed_entries", lambda *args: (None, {}))

    def unavailable(payload):
        raise RuntimeError("no queue")

    monkeypatch.setattr(dispatcher, "_send_message", unavailable)
    with pytest.raises(RuntimeError, match="no queue"):
        dispatcher.handle(event, None)
    assert dispatcher.backlog.load_deferred(dispatcher.status_table, "bbc-world", 0) == pending

    monkeypatch.setattr(dispatcher, "_send_message", send)
    assert dispatcher.handle(event, None)["messages_enqueued"] == 2
    assert [x["title"] for x in delivered[-2:]] == ["20", "22"]
    assert delivered[-1]["rss_excerpt"] == "excerpt"
    assert not dispatcher.backlog.load_deferred(dispatcher.status_table, "bbc-world", 0)


def test_source_limit_drains_older_deferred_articles_first(news_db, monkeypatch):
    delivered = []
    source = "times-of-india"
    event = {"source": {"id": source}, "endpoint": {"url": "https://example.com/rss.xml"}}
    monkeypatch.setattr(dispatcher, "_section_excerpts", lambda now: {})
    entries = [{"link": f"https://example.com/{i}", "title": str(i)} for i in range(53)]

    def send(payload):
        delivered.append(payload["item"]["title"])
        return {"message_id": "ok"}

    monkeypatch.setattr(dispatcher, "_send_message", send)
    monkeypatch.setattr(dispatcher, "_fetch_feed_entries", lambda *args: (entries, {}))
    assert dispatcher.handle(event, None)["deferred"] == 33
    entries[:] = [{"link": f"https://example.com/{i}", "title": str(i)} for i in range(52, 72)]
    result = dispatcher.handle({**event, "max_new_items": 50}, None)
    assert result["messages_enqueued"] == 50
    assert result["deferred"] == 2
    assert delivered == [str(i) for i in range(70)]
    pending = dispatcher.backlog.load_deferred(dispatcher.status_table, source, 0)
    assert [item["title"] for item in pending.values()] == ["70", "71"]
    assert dispatcher.status_table.get_item(Key={
        "pk": "SOURCE#" + source, "sk": "FEED#https://example.com/rss.xml"
    })["Item"]["enqueued"] == 50


@pytest.mark.parametrize("limit", [0, -1, 51, 1.5, True, "50", None])
def test_limit_rejected_before_fetch(limit):
    with pytest.raises(ValueError, match="max_new_items"):
        dispatcher.handle({"source": {"id": "test"}, "max_new_items": limit}, None)


def test_backlog_preserves_priority_across_pages_and_excludes_expired(news_db):
    backlog = dispatcher.backlog
    table = dispatcher.status_table
    entries = [{"id": f"test-{i}", "rss_excerpt": "x" * 8000} for i in range(140)]
    backlog.defer(table, "test", entries, {}, 100)
    assert list(backlog.load_deferred(table, "test", 200)) == [item["id"] for item in entries]
    assert not backlog.load_deferred(table, "test", 100 + 172800)


def test_old_feed_recorded_for_health_check(news_db, monkeypatch):
    monkeypatch.setattr(dispatcher, "_fetch_feed_entries", lambda *args: ([
        {"link": "https://example.com/old", "published_at": "2000-01-01T00:00:00+00:00"}
    ], {}))
    event = {"source": {"id": "nhk-news"}, "endpoint": {"url": "https://example.com/rss.xml"}}
    assert dispatcher.handle(event, None)["messages_enqueued"] == 0
    assert dispatcher.status_table.scan()["Items"][0]["latest_published_at"] == 946684800


def test_nhk_feed_shared_between_dispatcher_and_collector():
    from backend.services import collector
    for resolve in [collector._resolve_feed_url, dispatcher._resolve_feed_url]:
        for host in ["www3.nhk.or.jp", "news.web.nhk"]:
            assert resolve(f"https://{host}/news/", None) == "https://news.web.nhk/n-data/conf/na/rss/cat0.xml"


def test_optional_feeds_fill_matching_links_and_recover_only_existing_hidden_items(news_db, monkeypatch):
    import time
    source = "times-of-india"
    event = {"source": {"id": source}, "endpoint": {"url": "https://example.com/rss.xml"}}
    entries = [{"link": f"https://example.com/{i}", "title": str(i)} for i in range(6)]
    for index in [2, 3, 4]:
        item = dispatcher._build_item(source, entries[index])
        news_db.put_item(Item={"pk": "SOURCE#" + source, "sk": "ITEM#" + item["id"],
                               "link": item["link"], "metrics": {"body_unavailable": 403} if index != 3 else {},
                               "expires_at": 1 if index == 4 else int(time.time()) + 500})

    def feed(url, headers, **kwargs):
        if url == event["endpoint"]["url"]:
            return entries[:2], {}
        if url == dispatcher.TIMES_SECTION_FEEDS[0]:
            return [{**entry, "rss_excerpt": "Text " + entry["title"]} for entry in entries[1:]], {}
        raise TimeoutError("unavailable optional feed")

    stub = StubSQS()
    monkeypatch.setattr(dispatcher, "sqs", stub)
    monkeypatch.setattr(dispatcher, "RAW_QUEUE_URL", "queue")
    monkeypatch.setattr(dispatcher, "_fetch_feed_entries", feed)
    assert dispatcher.handle(event, None)["messages_enqueued"] == 3
    articles = [json.loads(c["MessageBody"])["item"] for c in stub.calls]
    assert [item["title"] for item in articles] == ["0", "1", "2"]
    assert "rss_excerpt" not in articles[0]
    assert articles[1]["rss_excerpt"] == "Text 1"
    assert articles[2]["rss_excerpt"] == "Text 2" and articles[2]["recover_excerpt"]


def test_times_excerpts_match_same_publisher_id_across_runs_and_expire(news_db):
    def entry(path, domain="timesofindia.indiatimes.com", story="1234"):
        return {"link": f"https://{domain}/{path}/articleshow/{story}.cms", "title": "Headline"}

    sections = {"other-slug": {**entry("world/old-title"), "rss_excerpt": "Publisher excerpt"}}
    candidates = {"match": entry("world/new-title"), "unrelated": entry("world", story="2345"),
                  "foreign": entry("world", domain="example.com")}
    dispatcher._match_times_excerpts(candidates, sections, 1000)
    assert [item.get("rss_excerpt") for item in candidates.values()] == ["Publisher excerpt", None, None]
    later = {"later": entry("world/updated-title")}
    dispatcher._match_times_excerpts(later, {}, 1000 + 21600)
    assert later["later"].pop("rss_excerpt") == "Publisher excerpt"
    dispatcher._match_times_excerpts(later, {}, 1000 + 86400)
    assert "rss_excerpt" not in later["later"]


def test_africanews_uses_https_for_feed_articles():
    item = dispatcher._build_item("africanews", {"link": "http://www.africanews.com/2026/article/"})
    assert item["link"] == "https://www.africanews.com/2026/article/"
    assert dispatcher._resolve_feed_url(item["link"], None) == "https://www.africanews.com/feed/rss"


def test_skip_images_and_repeated_titles_when_selecting_a_feed_excerpt():
    entries = dispatcher._parse_feed(b'''<rss><channel>
      <item><link>https://example.com/1</link><title>News</title>
        <description><![CDATA[<a href="/1"><img src="a.jpg" /></a>]]></description></item>
      <item><link>https://example.com/2</link><title>News</title><description>News</description></item>
      <item><link>https://example.com/3</link><title>News</title><content>News</content>
        <description><![CDATA[<p>Additional information.</p>]]></description></item>
    </channel></rss>''')
    assert [x.get("rss_excerpt") for x in entries] == [None, None, "Additional information."]
