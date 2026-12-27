from backend.shared.url import ensure_source_link, normalize_url


def test_normalization_preserves_article_identity():
    canonical = "https://example.com/news?a=1&b=2"
    normalized, fingerprint = normalize_url("https://EXAMPLE.com:443/news?b=2&utm_source=test&a=1#top")
    assert normalized == canonical
    assert fingerprint == normalize_url(canonical)[1]


def test_straits_times_requires_its_rss_parameters():
    url = "https://www.straitstimes.com/world/story"
    link = ensure_source_link("straits-times", url)
    assert link == url + "?utm_source=rss&utm_medium=referral"
    assert ensure_source_link("straits-times", link) == link
    assert normalize_url(link)[0] == url + "?utm_medium=referral&utm_source=rss"
