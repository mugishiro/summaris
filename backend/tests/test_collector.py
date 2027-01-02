from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from backend.services import collector  # noqa: E402


def test_handle_fetches_and_normalizes_html(monkeypatch: pytest.MonkeyPatch):
    sample_html = """
    <html><body>
    <article>
      <h1>Example</h1>
      <p>This is the first paragraph.</p>
      <p>This is the second paragraph.</p>
    </article>
    </body></html>
    """

    def fake_request(url, headers, **kwargs):
        response = SimpleNamespace(headers=SimpleNamespace(get_content_charset=lambda default: "utf-8"))
        return sample_html.encode("utf-8"), response

    monkeypatch.setattr(collector, "_request_with_retry", fake_request)
    monkeypatch.setattr(collector, "_resolve_feed_url", lambda article_url, endpoint_url: None)
    monkeypatch.setattr(collector.time, "time", lambda: 1000.0)

    event = {"item": {"link": "https://example.com/news/1"}, "source": {"id": "example"}}
    result = collector.collect(event)

    assert "article_body" in result
    assert "This is the first paragraph." in result["article_body"]
    assert result["metrics"]["fetch_seconds"] == 0.0


def test_handle_truncates_large_payload(monkeypatch: pytest.MonkeyPatch):
    large_text = "A" * 5000
    def fake_request(url, headers, **kwargs):
        response = SimpleNamespace(headers=SimpleNamespace(get_content_charset=lambda default: "utf-8"))
        return large_text.encode("utf-8"), response

    monkeypatch.setattr(collector, "_request_with_retry", fake_request)
    monkeypatch.setattr(collector, "_resolve_feed_url", lambda article_url, endpoint_url: None)
    monkeypatch.setattr(collector.time, "time", lambda: 2000.0)
    monkeypatch.setattr(collector, "MAX_ARTICLE_BYTES", 100)

    event = {"item": {"link": "https://example.com/large"}, "source": {"id": "example"}}
    result = collector.collect(event)

    assert len(result["article_body"].encode("utf-8")) <= 100


def test_handle_raises_runtime_error_on_fetch_failure(monkeypatch: pytest.MonkeyPatch):
    def fake_request(url, headers, **kwargs):
        raise TimeoutError("timeout")

    monkeypatch.setattr(collector, "_request_with_retry", fake_request)
    monkeypatch.setattr(collector, "_resolve_feed_url", lambda article_url, endpoint_url: None)
    monkeypatch.setattr(collector.time, "time", lambda: 3000.0)

    event = {"item": {"link": "https://example.com/error"}, "source": {"id": "example"}}

    with pytest.raises(RuntimeError) as excinfo:
        collector.collect(event)

    assert "Collector failed" in str(excinfo.value)


def test_handle_falls_back_to_feed(monkeypatch: pytest.MonkeyPatch):
    def fake_fetch(url, headers, **kwargs):
        raise HTTPError(url, 500, "error", hdrs=None, fp=None)

    monkeypatch.setattr(collector, "_request_with_retry", fake_fetch)
    monkeypatch.setattr(collector, "_resolve_feed_url", lambda article_url, endpoint_url: "https://example.com/feed")
    monkeypatch.setattr(collector, "_fetch_feed_entry_text", lambda feed, target: "RSS body")
    monkeypatch.setattr(collector.time, "time", lambda: 100.0)

    event = {
        "item": {"link": "https://example.com/rss-item"},
        "endpoint": {"url": "https://example.com/feed"},
        "source": {"id": "example"},
    }

    result = collector.collect(event)

    assert result["article_body"] == "RSS body"
    assert result["metrics"].get("fallback") == "rss"


@pytest.mark.parametrize("excerpt, used", [("short", False), ("A longer excerpt from RSS.", True)])
def test_only_report_rss_if_its_text_was_selected(monkeypatch, excerpt, used):
    monkeypatch.setattr(collector, "fetch_body", lambda url: "<p>Short page text</p>")
    event = {"source": {"id": "bbc-world"}, "item": {
        "link": "https://example.com/a", "rss_excerpt": excerpt,
    }}
    result = collector.collect(event)
    assert result["article_body"] == (excerpt if used else "Short page text")
    assert (result["metrics"].get("fallback") == "rss") == used


def test_no_second_feed_read_for_full_body_or_embedded_excerpt(monkeypatch):
    event = {"source": {"id": "bbc-world"}, "item": {"link": "https://example.com/a", "title": "News"},
             "endpoint": {"url": "https://example.com/feed.xml"}, "request_context": {"reason": "ingest"}}
    monkeypatch.setattr(collector, "_fetch_feed_entry_text", lambda *a: pytest.fail("second feed read"))
    monkeypatch.setattr(collector, "fetch_body", lambda url: "<p>" + "A" * 400 + "</p>")
    assert len(collector.collect(event)["article_body"]) == 400

    def forbidden(url):
        raise HTTPError(url, 403, "forbidden", None, None)
    monkeypatch.setattr(collector, "fetch_body", forbidden)
    event["item"]["rss_excerpt"] = "<p>RSS article</p>"
    assert collector.collect(event)["article_body"] == "RSS article"
    del event["item"]["rss_excerpt"]
    event["request_context"]["feed_checked"] = True
    assert collector.collect(event)["metrics"]["body_unavailable"] == 403
    del event["request_context"]["feed_checked"]
    monkeypatch.setattr(collector, "_fetch_feed_entry_text", lambda *a: None)
    assert "article_body" not in collector.collect(event)
    event["request_context"]["reason"] = "detail"
    with pytest.raises(RuntimeError):
        collector.collect(event)


def test_nhk_uses_publisher_excerpt_without_site_navigation(monkeypatch):
    monkeypatch.setattr(collector, "fetch_body", lambda url: '<nav>Menu</nav><main><p>Other headlines</p></main>')
    event = {"source": {"id": "nhk-news"}, "request_context": {"reason": "ingest"},
             "item": {"link": "https://news.web.nhk/newsweb/na/sample", "title": "見出し",
                      "rss_excerpt": "<p>配信された抜粋です。次の文は途中で…</p>"}}
    result = collector.collect(event)
    assert result["article_body"] == "配信された抜粋です。"
    assert result["metrics"]["fallback"] == "rss"
    del event["item"]["rss_excerpt"]
    monkeypatch.setattr(collector, "_fetch_feed_entry_text", lambda *args: None)
    assert collector.collect(event)["metrics"] == {"body_unavailable": "no_excerpt"}


@pytest.mark.parametrize("html", [
    '<script type="application/ld+json">{"@type":"NewsArticle","description":"preview"}</script>'
    '<script type="application/ld+json">{"@graph":[{"@type":"NewsArticle","articleBody":"FULL"}]}</script>',
    '<nav>Menu</nav><article><p>FULL</p></article><aside>Other headlines</aside>',
])
def test_prefers_available_body_to_excerpt_and_site_metadata(monkeypatch, html):
    text = "公開された記事本文です。" * 30
    monkeypatch.setattr(collector, "fetch_body", lambda url: html.replace("FULL", text))
    result = collector.collect({"source": {"id": "nhk-news"}, "request_context": {"reason": "ingest"},
                                "item": {"link": "https://news.web.nhk/a", "rss_excerpt": "抜粋"}})
    assert result["article_body"] == text
    assert "fallback" not in result["metrics"]


@pytest.mark.parametrize("excerpt", ["<img src='picture.jpg'>", "<p>Only a title</p>"])
def test_images_and_copies_of_headline_are_not_article_text(monkeypatch, excerpt):
    def denied(url):
        raise HTTPError(url, 403, "Forbidden", None, None)

    monkeypatch.setattr(collector, "fetch_body", denied)
    result = collector.collect({"source": {"id": "example"}, "request_context": {"reason": "ingest"},
                                "item": {"link": "https://example.com/a", "title": "Only a title",
                                         "rss_excerpt": excerpt}})
    assert result["metrics"]["body_unavailable"] == 403
    assert "article_body" not in result


def test_archive_miss_uses_same_atom_entry_as_dispatcher(monkeypatch):
    data = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <link rel="self" href="https://example.org/feed" />
        <link href="https://example.org/story?utm_source=publisher" />
        <summary>Article excerpt</summary></entry></feed>'''
    monkeypatch.setattr(collector, "_request_with_retry", lambda *a, **k: (data, None))
    assert collector._fetch_feed_entry_text("https://example.org/feed", "https://example.org/story") == "Article excerpt"
