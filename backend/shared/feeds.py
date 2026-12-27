"""Feed fallbacks for scheduled ingestion and on-demand article recovery."""
from urllib.parse import urlparse

NHK_FEED = "https://news.web.nhk/n-data/conf/na/rss/cat0.xml"
KNOWN_FEEDS = {
    "www.africanews.com": "https://www.africanews.com/feed/rss",
    "www.bbc.com": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "bbc.com": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "www.bbc.co.uk": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "bbc.co.uk": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "news.web.nhk": NHK_FEED,
    "www3.nhk.or.jp": NHK_FEED,
    "www.nhk.or.jp": NHK_FEED,
    "www.aljazeera.com": "https://www.aljazeera.com/xml/rss/all.xml",
    "aljazeera.com": "https://www.aljazeera.com/xml/rss/all.xml",
    "www.dw.com": "https://rss.dw.com/rdf/rss-en-world",
    "dw.com": "https://rss.dw.com/rdf/rss-en-world",
    "www.elpais.com": "https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada",
    "elpais.com": "https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada",
    "www.straitstimes.com": "https://www.straitstimes.com/news/world/rss.xml",
    "straitstimes.com": "https://www.straitstimes.com/news/world/rss.xml",
    "timesofindia.indiatimes.com": "https://timesofindia.indiatimes.com/rssfeedstopstories.cms",
    "www.timesofindia.indiatimes.com": "https://timesofindia.indiatimes.com/rssfeedstopstories.cms",
    "www.allafrica.com": "https://allafrica.com/tools/headlines/rdf/latest/headlines.rdf",
    "allafrica.com": "https://allafrica.com/tools/headlines/rdf/latest/headlines.rdf",
}

def resolve_feed_url(article_url: str | None, endpoint_url: str | None) -> str | None:
    if endpoint_url and urlparse(endpoint_url).path.lower().endswith((".xml", ".rss", ".atom", ".rdf")):
        return endpoint_url
    return KNOWN_FEEDS.get(urlparse(article_url or "").hostname, endpoint_url)
