from typing import Any, Dict
from unittest.mock import Mock

import pytest

from backend.services import postprocess  # noqa: E402


def _stored():
    return postprocess.dynamodb.Table(postprocess.TABLE_NAME).get_item(
        Key={"pk": "SOURCE#source-1", "sk": "ITEM#item-1"}
    )["Item"]


@pytest.fixture(autouse=True)
def _patch_environment(monkeypatch: pytest.MonkeyPatch, news_db) -> None:
    monkeypatch.setattr(postprocess, "SUMMARY_TTL_SECONDS", 0, raising=False)
    monkeypatch.setattr(postprocess, "DETAIL_TTL_SECONDS", 0, raising=False)
    monkeypatch.setattr(postprocess, "ENABLE_TITLE_TRANSLATION", False)
    monkeypatch.setattr(postprocess, "_translate_text_to_japanese", lambda text: None, raising=False)


def _build_payload(**overrides: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "source": {"id": "source-1"},
        "item": {
            "id": "item-1",
            "title": "Sample headline",
            "link": "https://example.com/article",
        },
        "summaries": {
            "summary_long": "長い要約のテキスト",
        },
        "metrics": {},
        "request_context": {},
    }
    payload.update(overrides)
    return payload


def test_ingestion_starts_partial() -> None:
    payload = _build_payload(request_context={"reason": "ingest"})

    postprocess.put_article(payload)

    stored = _stored()
    assert stored["detail_status"] == "partial"
    assert stored["summaries"] == {}


def test_article_write_cannot_set_detail_even_with_request_metadata() -> None:
    payload = _build_payload(request_context={"reason": "detail"})

    postprocess.put_article(payload)

    stored = _stored()
    assert stored["detail_status"] == "partial"
    assert stored["summaries"] == {}


def _save_requested_detail(payload):
    table = postprocess.dynamodb.Table(postprocess.TABLE_NAME)
    key = {"pk": "SOURCE#source-1", "sk": "ITEM#item-1"}
    if "Item" not in table.get_item(Key=key):
        postprocess.put_article(_build_payload())
    table.update_item(
        Key=key,
        UpdateExpression="SET detail_status = :p, detail_request_id = :id, detail_requested_at = :t",
        ExpressionAttributeValues={":p": "pending", ":id": "attempt", ":t": 1712345678},
    )
    postprocess.put_detail(table, key, "attempt", payload)


def test_put_detail_preserves_request_time() -> None:
    payload = _build_payload(
        request_context={"reason": "detail", "requested_at": "1712345678"},
        generate_detailed_summary=True,
    )

    _save_requested_detail(payload)

    stored = _stored()
    assert stored["detail_status"] == "ready"
    assert stored["summaries"]["summary_long"] == "長い要約のテキスト"
    assert stored["detail_requested_at"] == 1712345678


def test_put_detail_translates_non_japanese_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _build_payload(
        summaries={
            "summary_long": "This is an English summary.",
        },
        request_context={"reason": "detail", "requested_at": "1712345678"},
        generate_detailed_summary=True,
    )

    translated_text = "これは翻訳された要約です。"
    monkeypatch.setattr(
        postprocess,
        "_translate_text_to_japanese",
        lambda text: translated_text,
        raising=False,
    )

    _save_requested_detail(payload)

    stored = _stored()
    assert stored["summaries"]["summary_long"] == translated_text


def test_ingest_preserves_existing_ready_summary() -> None:
    table = postprocess.dynamodb.Table(postprocess.TABLE_NAME)
    table.put_item(
        Item={
            "pk": "SOURCE#source-1",
            "sk": "ITEM#item-1",
            "summaries": {"summary_long": "既存の要約"},
            "detail_status": "ready",
            "detail_ready_at": 1700000000,
        }
    )

    payload = _build_payload(request_context={"reason": "ingest"})

    postprocess.put_article(payload)

    stored = _stored()
    assert stored["detail_status"] == "ready"
    assert stored["summaries"]["summary_long"] == "既存の要約"


def test_put_detail_strips_english_segments() -> None:
    payload = _build_payload(
        summaries={
            "summary_long": "This is an English sentence. 日本語の説明です。",
        },
        request_context={"reason": "detail", "requested_at": "1712345678"},
        generate_detailed_summary=True,
    )

    _save_requested_detail(payload)

    stored = _stored()
    assert stored["summaries"]["summary_long"] == "日本語の説明です。"


def test_put_detail_rejects_unusable_non_japanese_output() -> None:
    payload = _build_payload(
        summaries={
            "summary_long": "Completely English summary without Japanese.",
        },
        request_context={"reason": "detail", "requested_at": "1712345678"},
        generate_detailed_summary=True,
    )

    with pytest.raises(ValueError, match="No usable Japanese summary"):
        _save_requested_detail(payload)
    assert _stored()["detail_status"] == "pending"


def test_reuses_translated_title_on_ingestion_and_detail_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    def translate(title, article_body=""):
        calls.append(title)
        return "G7首脳が2027年の貿易協議を開始"
    monkeypatch.setattr(postprocess, "_translate_headline", translate)
    postprocess.put_article(_build_payload(request_context={"reason": "ingest"}))
    postprocess.put_article(_build_payload(request_context={"reason": "ingest"}))
    _save_requested_detail(_build_payload())
    stored = _stored()
    assert calls == ["Sample headline"]
    assert stored["headline_translated"] == "G7首脳が2027年の貿易協議を開始"
    assert stored["headline_translation_hash"] == postprocess.title_hash("Sample headline")
    assert stored["summaries"]["summary_long"] == "長い要約のテキスト"


def test_changed_title_is_translated_again(monkeypatch: pytest.MonkeyPatch) -> None:
    translations = iter(["最初の日本語見出し", "変更後の日本語見出し"])
    monkeypatch.setattr(postprocess, "_translate_headline", lambda _, article_body="": next(translations))
    postprocess.put_article(_build_payload())
    changed = _build_payload()
    changed["item"]["title"] = "An edited headline"
    postprocess.put_article(changed)
    stored = _stored()
    assert stored["headline_translated"] == "変更後の日本語見出し"
    assert stored["headline_translation_hash"] == postprocess.title_hash("An edited headline")


def test_missing_translation_never_uses_a_summary_as_the_title() -> None:
    _save_requested_detail(_build_payload())
    stored = _stored()
    assert stored["title"] == "Sample headline"
    assert "headline_translated" not in stored
    assert stored["summaries"]["summary_long"] == "長い要約のテキスト"


def test_bedrock_translation_is_stored_and_not_requested_again(monkeypatch: pytest.MonkeyPatch) -> None:
    client = Mock()
    client.converse.return_value = {
        "stopReason": "end_turn",
        "output": {"message": {"content": [{"text": "G7首脳が2027年の貿易協議を開始"}]}},
    }
    monkeypatch.setattr(postprocess, "ENABLE_TITLE_TRANSLATION", True)
    monkeypatch.setattr(postprocess, "TITLE_TRANSLATION_PROVIDER", "bedrock")
    monkeypatch.setattr(postprocess, "SOURCE_STATUS_TABLE", "news-status")
    monkeypatch.setattr(postprocess, "bedrock", client)
    for _ in range(2):
        postprocess.put_article(_build_payload(request_context={"reason": "ingest"}))
    _save_requested_detail(_build_payload())
    stored = _stored()
    assert stored["headline_translated"] == "G7首脳が2027年の貿易協議を開始"
    client.converse.assert_called_once()
    assert postprocess.dynamodb.Table("news-status").scan()["Items"][0]["count"] == 1
