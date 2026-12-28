import json
import time
from unittest.mock import Mock

import boto3
import pytest

from backend.lambdas.content_api import handler as api
from backend.services import postprocess
from backend.shared.article_index import index_keys
from backend.tools import backfill_article_index as migration


@pytest.fixture
def indexed(news_db, monkeypatch):
    name = "public-by-acquisition"
    news_db.update(
        AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("pk", "sk", "list_pk", "list_sk")],
        GlobalSecondaryIndexUpdates=[{"Create": {
            "IndexName": name, "Projection": {"ProjectionType": "ALL"},
            "KeySchema": [{"AttributeName": "list_pk", "KeyType": "HASH"},
                          {"AttributeName": "list_sk", "KeyType": "RANGE"}],
        }}],
    )
    monkeypatch.setattr(api, "ARTICLE_INDEX_NAME", name)
    return news_db


def test_index_reads_stop_at_limit_even_after_an_expired_page(indexed, monkeypatch):
    now = int(time.time())
    for item_id, age in [("c", 10), ("b", 10), ("a", 20), ("expired", 5)]:
        indexed.put_item(Item={
            "pk": "SOURCE#test", "sk": "ITEM#" + item_id, "title": item_id,
            "created_at": now - age, "updated_at": now if item_id == "a" else now - age,
            "expires_at": now if item_id == "expired" else now + 3600,
            **index_keys(now - age, item_id),
        })
    monkeypatch.setattr(api, "_table", lambda: indexed)
    monkeypatch.setattr(indexed, "scan", Mock(side_effect=AssertionError("Unexpected scan")))
    monkeypatch.setattr(indexed, "query", Mock(wraps=indexed.query))
    assert [x["id"] for x in api._list_clusters(1)] == ["b"]
    assert [call.kwargs["Limit"] for call in indexed.query.call_args_list] == [1, 1]
    assert [x["id"] for x in api._list_clusters(0)] == ["b", "c", "a"]


def test_backfill_is_conditional_and_ordered(indexed):
    now = int(time.time())
    first = {"pk": "SOURCE#test", "sk": "ITEM#a", "created_at": now - 100, "expires_at": now + 3600}
    indexed.put_item(Item=first)
    indexed.put_item(Item={**first, "sk": "ITEM#b", "metrics": {"body_unavailable": 403}})
    indexed.put_item(Item={**first, "sk": "ITEM#c", "expires_at": now})
    rows = migration.public_rows(indexed, now)
    assert rows == [first]
    pair, = migration.missing_keys(rows)
    client = boto3.client("dynamodb", region_name="ap-northeast-1")
    assert migration.write_keys(client, indexed.name, *pair)
    assert not migration.write_keys(client, indexed.name, *pair)
    assert not list(migration.missing_keys(migration.public_rows(indexed, now)))
    assert migration.verify(indexed, api.ARTICLE_INDEX_NAME)
    assert indexed.get_item(Key={"pk": first["pk"], "sk": first["sk"]})["Item"] == {
        **first, **index_keys(first["created_at"], "a")}
    indexed.delete_item(Key={"pk": first["pk"], "sk": first["sk"]})
    assert not migration.write_keys(client, indexed.name, *pair)


def test_visibility_and_compact_view_follow_ingestion(indexed):
    payload = {"source": {"id": "africanews"}, "item": {
        "id": "africanews-1", "title": "Test Title", "link": "https://www.africanews.com/story/"
    }, "request_context": {"reason": "ingest"}, "metrics": {"body_unavailable": 403}}
    postprocess.put_article(payload)
    assert api._list_clusters(1) == []
    payload["metrics"] = {"fallback": "rss"}
    postprocess.put_article(payload)
    event = {"requestContext": {"http": {"method": "GET", "path": "/clusters"}}}
    full = json.loads(api.handle(event, None)["body"])["clusters"][0]
    event["queryStringParameters"] = {"view": "compact"}
    compact = json.loads(api.handle(event, None)["body"])["clusters"][0]
    assert compact["sources"][0]["url"] == full["sources"][0]["articleUrl"]
    assert "articleTitle" not in compact["sources"][0]
    assert compact["headline"] == full["sources"][0]["articleTitle"]
    assert compact["createdAt"] == full["createdAt"]
    assert compact["bodySource"] == "rss"
    payload["metrics"] = {"body_unavailable": 403}
    postprocess.put_article(payload)
    assert indexed.scan()["Items"][0].get("list_pk") is None
    assert api._list_clusters(0) == []
