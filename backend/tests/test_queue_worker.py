"""Exercise the real dispatcher payload, worker, conditional writes and HTTP API."""
import io
import json
import os
import time
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

os.environ.setdefault("SUMMARIZER_LAMBDA_ARN", "arn:aws:lambda:summarizer")

from backend.lambdas.content_api import handler as api
from backend.lambdas.queue_worker import handler as worker
from backend.services import postprocess as store
from backend.shared.detail import mark_failed

SOURCE = "times-of-india"
ID = SOURCE + "-" + "a" * 32
KEY = {"pk": f"SOURCE#{SOURCE}", "sk": f"ITEM#{ID}"}
DATE = "2026-12-25T15:21:15+00:00"


def feed_event():
    payload = {
        "source": {"id": SOURCE},
        "item": {"id": ID, "link": "https://example.com/news", "title": "Title", "published_at": DATE},
        "request_context": {"reason": "ingest"},
    }
    return {"Records": [{"messageId": "abc", "body": json.dumps(payload)}]}


def http(method="POST", article=ID):
    response = api.handle({"requestContext": {"http": {
        "method": method, "path": f"/clusters/{article}/summaries",
    }}}, None)
    return response["statusCode"], json.loads(response["body"]).get("cluster")


@pytest.fixture
def pipeline(news_db, monkeypatch):
    monkeypatch.setattr(worker, "SUMMARY_TABLE_NAME", news_db.name)
    monkeypatch.setattr(worker, "dynamodb", store.dynamodb)
    monkeypatch.setattr(worker.collector, "fetch_body", Mock(return_value="<p>" + "test " * 100 + "</p>"))
    client = Mock()
    client.invoke.return_value = {}
    monkeypatch.setattr(api, "_get_worker_lambda_client", lambda: ("worker", client))
    monkeypatch.setattr(worker, "_invoke_lambda", Mock(side_effect=lambda arn, p: {
        **p, "summaries": {"summary_long": "日本語の要約です。"},
    }))
    assert worker.handle(feed_event(), None)["processed"] == 1
    worker._invoke_lambda.assert_not_called()
    return client


def test_ingest_duplicate_and_detail_cache(news_db, pipeline, monkeypatch):
    assert http("GET")[1]["detailStatus"] == "partial"
    status, cluster = http()
    assert status == 202 and cluster["detailRequestedAt"]
    assert http()[0] == 202
    assert pipeline.invoke.call_count == 1
    detail = json.loads(pipeline.invoke.call_args.kwargs["Payload"])
    worker.handle(feed_event(), None)
    store.put_summary(json.loads(feed_event()["Records"][0]["body"]))
    assert http("GET")[1]["detailStatus"] == "pending"
    s3 = Mock()
    s3.get_object.return_value = {"Body": io.BytesIO(b"Archived article")}
    monkeypatch.setattr(store, "RAW_BUCKET", "archive")
    monkeypatch.setattr(store, "s3_client", s3)
    worker.handle(detail, None)
    assert worker._invoke_lambda.call_args.args[1]["article_body"] == "Archived article"
    s3.put_object.assert_not_called()
    assert worker.collector.fetch_body.call_count == 1
    assert worker.handle(detail, None)["status"] == "superseded"
    status, cluster = http()
    assert status == 200 and cluster["detailStatus"] == "ready"
    assert cluster["publishedAt"] == DATE
    assert pipeline.invoke.call_count == 1


def test_timeout_retry_and_late_results(news_db, pipeline):
    assert http()[0] == 202
    old = json.loads(pipeline.invoke.call_args.kwargs["Payload"])
    news_db.update_item(Key=KEY, UpdateExpression="SET detail_requested_at = :t",
                         ExpressionAttributeValues={":t": int(time.time()) - 1800})
    assert http("GET")[1]["detailFailureReason"] == "timeout"
    assert http()[0] == 202
    assert pipeline.invoke.call_count == 2
    current = json.loads(pipeline.invoke.call_args.kwargs["Payload"])
    assert not mark_failed(news_db, KEY, old["request_context"]["request_id"], "late")
    with pytest.raises(ClientError, match="ConditionalCheckFailed"):
        store.put_summary({**old, "summaries": {"summary_long": "古い要約です。"}})
    worker.handle(current, None)
    assert http("GET")[1]["summaryLong"] == "日本語の要約です。"


def test_failure_retries_after_cooldown(news_db, pipeline, monkeypatch):
    http()
    detail = json.loads(pipeline.invoke.call_args.kwargs["Payload"])
    worker._invoke_lambda.side_effect = RuntimeError("simulated failure")
    sns = Mock()
    monkeypatch.setattr(worker, "ALERT_TOPIC_ARN", "alerts")
    monkeypatch.setattr(worker, "sns_client", sns)
    assert worker.handle(detail, None)["status"] == "failed"
    sns.publish.assert_called_once()
    assert http()[1]["detailStatus"] == "failed"
    news_db.update_item(Key=KEY, UpdateExpression="SET detail_failed_at = :t",
                         ExpressionAttributeValues={":t": int(time.time()) - 31})
    assert http()[0] == 202
    assert pipeline.invoke.call_count == 2


def test_daily_limit_and_empty_output(news_db, pipeline):
    http()
    detail = json.loads(pipeline.invoke.call_args.kwargs["Payload"])
    worker._invoke_lambda.side_effect = worker.DailySummaryLimitExceeded("quota")
    worker.handle(detail, None)
    assert http()[1]["detailFailureReason"] == "daily_limit"
    news_db.update_item(Key=KEY, UpdateExpression="SET detail_failed_at = :t",
                         ExpressionAttributeValues={":t": int(time.time()) - 86400})
    assert http()[0] == 202
    worker._invoke_lambda.side_effect = lambda arn, p: {**p, "summaries": {"summary_long": ""}}
    assert worker.handle(json.loads(pipeline.invoke.call_args.kwargs["Payload"]), None)["status"] == "failed"


def test_lost_worker_and_concurrent_claim(news_db, pipeline):
    news_db.update_item(Key=KEY, UpdateExpression="SET detail_status = :p",
                         ExpressionAttributeValues={":p": "pending"})
    stale, snapshot = api._find_cluster_record(ID)
    assert stale["detailStatus"] == "failed"
    assert http()[0] == 202
    assert not api._start_detail_generation(stale, snapshot, worker_lambda_arn="w", lambda_client=pipeline)[0]
    assert pipeline.invoke.call_count == 1
    assert http("GET", "bad-id")[0] == 404


def test_sqs_error_propagates(news_db, pipeline):
    with pytest.raises(ValueError):
        worker.handle({"Records": [{"body": "bad-json"}]}, None)
    payload = json.loads(feed_event()["Records"][0]["body"])
    payload["item"]["id"] = "new"
    worker.collector.fetch_body.side_effect = TimeoutError("network error")
    with pytest.raises(RuntimeError, match="Collector failed"):
        worker.handle({"Records": [{"body": json.dumps(payload)}]}, None)


def test_concurrent_redelivery_never_starts_a_second_translation(news_db, pipeline, monkeypatch):
    event = feed_event()
    payload = json.loads(event["Records"][0]["body"])
    payload["item"]["id"] = "simultaneous"
    event["Records"][0]["body"] = json.dumps(payload)

    def during_translation(title):
        # Deliver the same article while the first worker has not committed yet.
        with pytest.raises(RuntimeError, match="in progress"):
            worker.handle(event, None)
        return "翻訳済み"

    translate = Mock(side_effect=during_translation)
    monkeypatch.setattr(store, "_translate_headline", translate)
    assert worker.handle(event, None)["results"][0]["result"]["status"] == "stored"
    assert worker.handle(event, None)["results"][0]["result"]["status"] == "duplicate"
    translate.assert_called_once()


def test_lease_recovers_after_crash_without_waiting_for_ttl_cleanup(news_db, pipeline, monkeypatch):
    payload = json.loads(feed_event()["Records"][0]["body"])
    payload["item"]["id"] = "crashed"
    key = worker._detail_item_key(payload)
    assert worker._claim_ingestion(key)
    assert not worker._claim_ingestion(key)
    assert 240 < worker.INGEST_LEASE_SECONDS < 300
    future = int(time.time()) + worker.INGEST_LEASE_SECONDS + 1
    monkeypatch.setattr(worker.time, "time", lambda: future)
    assert worker._run_pipeline(payload)["status"] == "stored"
    assert worker._run_pipeline(payload)["status"] == "duplicate"


def test_detail_keeps_original_article_expiry(news_db, pipeline, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(store, "DETAIL_TTL_SECONDS", 172800)
    news_db.update_item(Key=KEY, UpdateExpression="SET created_at = :start, expires_at = :end",
                        ExpressionAttributeValues={":start": now - 47 * 3600, ":end": now + 3600})
    assert http()[0] == 202
    worker.handle(json.loads(pipeline.invoke.call_args.kwargs["Payload"]), None)
    row = news_db.get_item(Key=KEY)["Item"]
    assert row["expires_at"] == now + 3600
    assert row["detail_expires_at"] == row["detail_ready_at"] + 172800
    store.put_summary(json.loads(feed_event()["Records"][0]["body"]))
    assert news_db.get_item(Key=KEY)["Item"]["expires_at"] == row["expires_at"]
    monkeypatch.setattr(api.time, "time", lambda: now + 3601)
    assert http("GET")[0] == http()[0] == 404
    assert api._list_clusters(0) == []


@pytest.mark.parametrize("metrics, source", [
    ({"body_unavailable": 403}, "headline_only"),
    ({"fallback": "rss", "sources": ["rss"]}, "rss"),
    ({"fetch_seconds": 1}, "article"),
    ({}, "unknown"),
])
def test_body_source_in_list_and_detail(news_db, pipeline, metrics, source):
    news_db.update_item(Key=KEY, UpdateExpression="SET #m = :m",
                        ExpressionAttributeNames={"#m": "metrics"}, ExpressionAttributeValues={":m": metrics})
    if source == "headline_only":
        assert api._list_clusters(0) == []
        assert http()[0] == http("GET")[0] == 404
        pipeline.invoke.assert_not_called()
    else:
        assert api._list_clusters(0)[0]["bodySource"] == source
        assert http("GET")[1]["bodySource"] == source
        assert http()[0] == 202


def test_summary_never_reorders_list_even_with_ties_and_limit(news_db, pipeline):
    start = int(time.time()) - 50
    news_db.update_item(Key=KEY, UpdateExpression="SET created_at = :t, updated_at = :t",
                        ExpressionAttributeValues={":t": start})
    for suffix, offset in [("b", 1), ("c", 1), ("d", 2)]:
        news_db.put_item(Item={
            "pk": KEY["pk"], "sk": "ITEM#" + SOURCE + "-" + suffix * 32,
            "created_at": start + offset, "updated_at": start + offset,
            "metrics": {"body_unavailable": 403} if suffix == "d" else {"fetch_seconds": 1},
        })

    def check_order():
        assert [x["id"][-1] for x in api._list_clusters(0)] == ["b", "c", "a"]
        assert api._list_clusters(1)[0]["id"].endswith("b")

    check_order()
    assert http()[0] == 202
    check_order()
    worker.handle(json.loads(pipeline.invoke.call_args.kwargs["Payload"]), None)
    assert http("GET")[1]["detailStatus"] == "ready"
    check_order()


def test_truncated_model_output_fails_without_caching(news_db, pipeline):
    from backend.lambdas.summarizer import handler as summarizer

    worker._invoke_lambda.side_effect = lambda arn, event: summarizer.parse_bedrock_response({
        "content": [{"type": "text", "text": '{"summary_long":"日本で新たな'}],
    })
    assert http()[0] == 202
    detail = json.loads(pipeline.invoke.call_args.kwargs["Payload"])
    assert worker.handle(detail, None) == {"status": "failed", "reason": "summarizer_failed"}
    assert http("GET")[1]["summaryLong"] == ""
    assert "detail_ready_at" not in news_db.get_item(Key=KEY)["Item"]


@pytest.mark.parametrize("escaped", [False, True])
def test_lambda_quota_error_uses_type_not_message(monkeypatch, escaped):
    error = {"errorType": "DailySummaryLimitExceeded", "errorMessage": "上限"}
    response = {"FunctionError": "Unhandled",
                "Payload": io.BytesIO(json.dumps(error, ensure_ascii=escaped).encode())}
    monkeypatch.setattr(worker.lambda_client, "invoke", Mock(return_value=response))
    with pytest.raises(worker.DailySummaryLimitExceeded):
        worker._invoke_lambda("summarizer", {})
    error.update(errorType="RuntimeError", errorMessage="本日の要約生成の上限")
    response["Payload"] = io.BytesIO(json.dumps(error, ensure_ascii=False).encode())
    with pytest.raises(RuntimeError) as caught:
        worker._invoke_lambda("summarizer", {})
    assert not isinstance(caught.value, worker.DailySummaryLimitExceeded)


def test_shared_cache_only_for_successful_listing(news_db, pipeline):
    def request(method, path):
        return api.handle({"requestContext": {"http": {"method": method, "path": path}}}, None)
    response = request("GET", "/clusters")
    assert response["statusCode"] == 200
    assert response["headers"]["Cache-Control"] == "public, max-age=0, s-maxage=30"
    for method, path in [("GET", f"/clusters/{ID}"), ("GET", "/clusters/unknown"),
                         ("POST", f"/clusters/{ID}/summaries"), ("GET", f"/clusters/{ID}/summaries")]:
        assert request(method, path)["headers"]["Cache-Control"] == "no-store"


def test_later_excerpt_restores_visibility_without_moving_article_or_fetching_again(news_db, pipeline, monkeypatch):
    payload = json.loads(feed_event()["Records"][0]["body"])
    payload["item"].update(rss_excerpt="<p>Publisher text.</p>", recover_excerpt=True)
    item = news_db.get_item(Key=KEY)["Item"]
    item.update(metrics={"body_unavailable": 403}, expires_at=int(time.time()) + 600)
    news_db.put_item(Item=item)
    assert http("GET")[0] == 404
    monkeypatch.setattr(worker, "_claim_ingestion", lambda k: True)
    monkeypatch.setattr(worker.collector, "fetch_body", Mock(side_effect=AssertionError("do not retry a denial")))
    monkeypatch.setattr(store, "RAW_BUCKET", "archive")
    monkeypatch.setattr(store, "s3_client", Mock())
    assert worker.handle(payload, None)["status"] == "recovered"
    assert store.s3_client.put_object.call_args.kwargs["Body"] == b"Publisher text."
    assert http("GET")[1]["bodySource"] == "rss"
    restored = news_db.get_item(Key=KEY)["Item"]
    assert restored["list_pk"] == "PUBLIC"
    assert restored["list_sk"].endswith("#" + ID)
    for field in ("title", "created_at", "updated_at", "expires_at", "published_at"):
        assert restored[field] == item[field]
    assert worker.handle(payload, None)["status"] == "superseded"
    store.s3_client.put_object.assert_called_once()
    news_db.delete_item(Key=KEY)
    assert worker.handle(payload, None)["status"] == "superseded"
    assert "Item" not in news_db.get_item(Key=KEY)


def test_failed_excerpt_archive_keeps_hidden_row_private(news_db, pipeline, monkeypatch):
    item = news_db.get_item(Key=KEY)["Item"]
    item.update(metrics={"body_unavailable": 403}, expires_at=int(time.time()) + 600)
    news_db.put_item(Item=item)
    payload = json.loads(feed_event()["Records"][0]["body"])
    payload["item"].update(rss_excerpt="A new excerpt", recover_excerpt=True)
    monkeypatch.setattr(worker, "_claim_ingestion", lambda k: True)
    monkeypatch.setattr(store, "archive_raw_body", lambda event: None)
    with pytest.raises(RuntimeError, match="without an archive"):
        worker.handle(payload, None)
    assert http("GET")[0] == 404
