import json
from unittest.mock import Mock

import pytest

from backend.lambdas.monitor import handler as monitor
from backend.tools.inspect_dlq import classify

NOW = 1_800_000_000
URL = "https://example.com/news.xml"


def test_dispatcher_failures_are_separate_from_failed_articles():
    articles, status = Mock(), Mock()
    articles.scan.return_value = {"Items": [{"pk": "SOURCE#bbc", "sk": "ITEM#1", "created_at": NOW}]}
    status.get_item.return_value = {"Item": {"checked_at": NOW}}
    report = monitor.check_pipeline(articles, status, {"bbc": URL}, 0, 0, NOW, dispatcher_dlq=2)
    assert report["issues"] == ["dispatcher_dlq:2"]
    assert report["dispatcher_dlq"] == 2
    assert report["dlq"] == 0


def test_cli_counts_a_shared_dispatcher_dlq_once(monkeypatch, capsys):
    from backend.tools import check_pipeline as cli

    session, scheduler, sqs = Mock(), Mock(), Mock()
    session.client.side_effect = {"scheduler": scheduler, "sqs": sqs}.__getitem__
    monkeypatch.setattr(cli.boto3, "Session", lambda **kwargs: session)
    monkeypatch.setattr(cli.sys, "argv", ["check_pipeline.py", "--prefix", "test"])
    session.resource.return_value.Table.return_value.scan.return_value = {"Items": []}
    scheduler.get_paginator.return_value.paginate.return_value = [
        {"Schedules": [{"Name": name, "GroupName": "default", "State": "ENABLED"} for name in ("a", "b")]}
    ]
    scheduler.get_schedule.return_value = {"Target": {
        "DeadLetterConfig": {"Arn": "arn:aws:sqs:ap-northeast-1:123456789012:test-dispatcher-dlq"},
    }}
    sqs.get_queue_url.side_effect = lambda QueueName: {"QueueUrl": QueueName}
    sqs.get_queue_attributes.side_effect = lambda QueueUrl, **kwargs: {
        "Attributes": {"ApproximateNumberOfMessages": "3" if QueueUrl == "test-dispatcher-dlq" else "0"}
    }
    assert cli.main() == 1
    assert json.loads(capsys.readouterr().out)["dispatcher_dlq"] == 3
    assert sqs.get_queue_attributes.call_count == 3


def test_checks_scan_all_pages_and_ignore_expired_pending():
    articles = Mock()
    articles.scan.side_effect = [
        {"Items": [{"pk": "SOURCE#old", "sk": "ITEM#1", "expires_at": NOW, "detail_status": "pending"}],
         "LastEvaluatedKey": {"pk": "SOURCE#old"}},
        {"Items": [{"pk": "SOURCE#bbc", "sk": "ITEM#1", "created_at": NOW - 30, "detail_status": "pending",
                    "detail_requested_at": NOW - 1200}]},
    ]
    status = Mock()
    status.get_item.side_effect = [
        {"Item": {"checked_at": NOW - 5, "latest_published_at": NOW - 86401, "deferred": 4}},
        {},
    ]
    report = monitor.check_pipeline(articles, status, {"bbc": URL, "old": URL}, 0, 120, NOW)
    assert report["feeds"]["bbc"]["deferred"] == 4
    assert report["issues"] == ["dlq:120", "overdue:1", "stale_feed:bbc", "no_ingestion:old", "no_check:old"]
    assert articles.scan.call_args.kwargs["ExclusiveStartKey"] == {"pk": "SOURCE#old"}


@pytest.mark.parametrize("fetched, entries, expected", [
    (NOW - 3600, 31, True),
    (NOW - 86401, 31, False),
    (NOW - 3600, 0, False),
    (NOW - 14400, 31, False),
])
def test_monitor_separates_stale_download_from_an_old_checkpoint(fetched, entries, expected):
    articles, status = Mock(), Mock()
    articles.scan.return_value = {"Items": [{"pk": "SOURCE#example", "sk": "ITEM#1", "created_at": NOW - 300}]}
    status.get_item.return_value = {"Item": {
        "checked_at": NOW, "fetched_at": fetched, "entries": entries,
        "latest_published_at": NOW - 26 * 3600, "enqueued": 0,
    }}
    report = monitor.check_pipeline(articles, status, {"example": URL}, 0, 0, NOW)
    assert "stale_feed:example" in report["issues"]
    assert report["feeds"]["example"]["stale_on_download"] is expected
    assert report["feeds"]["example"]["entries"] == entries
    json.dumps(report)


def test_unavailable_body_does_not_mask_a_stalled_public_feed():
    articles, status = Mock(), Mock()
    base = {"pk": "SOURCE#bbc", "sk": "ITEM#1", "created_at": NOW - 90000}
    hidden = {**base, "sk": "ITEM#2", "created_at": NOW, "metrics": {"body_unavailable": 403},
              "detail_status": "pending"}
    articles.scan.return_value = {"Items": [base, hidden, {**hidden, "sk": "ITEM#3", "expires_at": NOW}]}
    status.get_item.return_value = {"Item": {"checked_at": NOW}}
    report = monitor.check_pipeline(articles, status, {"bbc": URL}, 0, 0, NOW)
    assert report["issues"] == ["no_ingestion:bbc"]
    assert report["articles"] == {"partial": 1}
    assert report["public_count"] == report["hidden_count"] == 1
    assert report["hidden_by_source"] == {"bbc": 1}
    assert report["feeds"]["bbc"]["ingested"] == base["created_at"]


def test_status_change_recovery_and_persistent_queue(news_db):
    from backend.lambdas.dispatcher import handler as dispatcher
    sns = Mock()
    def send(issues, queue=0):
        report = {"issues": issues, "queue": queue}
        return monitor.notify(report, dispatcher.status_table, sns, "topic", NOW)

    assert not send([])["notified"]
    assert send(["dlq:120"])["notified"]
    assert not send(["dlq:120"])["notified"]
    assert send(["dlq:121"])["notified"]
    assert send([], 1)["notified"]
    assert "recovered" in sns.publish.call_args.kwargs["Subject"]
    assert send([], 2)["issues"] == ["queue_nonempty_twice"]
    assert sns.publish.call_count == 4


def test_notification_failure_does_not_advance_state():
    status, sns = Mock(), Mock()
    status.get_item.return_value = {}
    sns.publish.side_effect = RuntimeError("publish failed")
    with pytest.raises(RuntimeError, match="publish failed"):
        monitor.notify({"issues": ["no_check:bbc"]}, status, sns, "topic", NOW)
    status.put_item.assert_not_called()


def test_dlq_review_uses_publication_date_and_never_assumes_freshness():
    item = {"id": "bbc-1", "link": URL, "published_at": "2026-01-01T09:00:00+09:00"}
    body = {"item": item, "source": {"id": "bbc"}, "request_context": {"reason": "ingest"}}
    message = {"Body": json.dumps(body)}
    assert classify(message, 1767225600)[2] == "review"
    assert classify(message, 1767225600 + 172800)[2] == "expired"
    assert classify({"Body": "{}"}, NOW)[2] == "manual_review"


def test_public_probe_checks_both_page_and_list(monkeypatch):
    from io import BytesIO

    requests = []

    def fetch(url, timeout):
        requests.append(url)
        response = BytesIO(b'<script src="/_next/asset.js">' if url.endswith("/") else b'{"clusters":[]}')
        response.status = 200
        return response

    monkeypatch.setattr(monitor.urllib.request, "urlopen", fetch)
    with pytest.raises(RuntimeError, match="Empty public"):
        monitor.check_public_site("https://example.com")
    assert requests == ["https://example.com/", "https://example.com/api/clusters?limit=1"]


def test_dlq_inventory_is_bounded_and_never_deletes_or_redrives():
    from backend.tools.inspect_dlq import inspect

    sqs = Mock()
    message = {"MessageId": "m1", "Body": "{}"}
    sqs.receive_message.side_effect = [{"Messages": [message]}, {"Messages": [message]}]
    assert inspect(sqs, "dlq", 2, NOW) == [("unknown", "", "manual_review")]
    assert [call[0] for call in sqs.mock_calls] == ["receive_message", "receive_message"]
    assert sqs.receive_message.call_args.kwargs["VisibilityTimeout"] == 60


def test_dlq_storage_check_deduplicates_reads_and_preserves_message_counts():
    from backend.tools.inspect_dlq import check_stored

    db = Mock()
    db.batch_get_item.side_effect = [
        {"Responses": {"summary": [
            {"pk": "SOURCE#feed", "sk": "ITEM#00", "expires_at": NOW + 1},
            {"pk": "SOURCE#feed", "sk": "ITEM#01", "expires_at": NOW},
        ]}},
        {"Responses": {"summary": []}},
    ]
    rows = [("feed", f"{i:02}", "review") for i in range(101)]
    rows += [rows[0], ("feed", "past", "expired"), ("unknown", "", "manual_review")]
    result = check_stored(rows, db, "summary", NOW)
    assert [len(c.kwargs["RequestItems"]["summary"]["Keys"]) for c in db.batch_get_item.call_args_list] == [100, 1]
    assert result.count(("feed", "00", "stored")) == 2
    assert result[1:101] == rows[1:101]
    assert result[-2:] == rows[-2:]
    db.batch_get_item.side_effect = [{"UnprocessedKeys": {"summary": {}}}]
    with pytest.raises(RuntimeError, match="Incomplete article lookup"):
        check_stored(rows, db, "summary", NOW)
