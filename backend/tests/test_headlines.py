from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from backend.lambdas.shared.headlines import cached_translation, title_hash, translate_headline


@pytest.fixture
def clients():
    client = Mock()
    client.converse.return_value = {
        "stopReason": "end_turn",
        "output": {"message": {"content": [{"text": "G7首脳が2027年の貿易協議を開始"}]}},
    }
    return client, Mock()


def translate(title, clients):
    client, usage = clients
    return translate_headline(title, client=client, model_id="test-nova", usage_table=usage, daily_limit=1000)


def test_translates_title_without_dropping_names_and_numbers(clients):
    assert translate("G7 leaders open trade talks for 2027", clients) == "G7首脳が2027年の貿易協議を開始"
    client, usage = clients
    usage.update_item.assert_called_once()
    request = client.converse.call_args.kwargs
    assert request["inferenceConfig"]["maxTokens"] == 256
    assert "G7 leaders open trade talks for 2027" in request["messages"][0]["content"][0]["text"]
    assert usage.update_item.call_args.kwargs["ExpressionAttributeValues"][":limit"] == 1000
    assert usage.update_item.call_args.kwargs["ConditionExpression"] == "attribute_not_exists(#count) OR #count < :limit"


def test_japanese_title_skips_paid_call_and_quota(clients):
    title = "G7首脳が2027年の貿易協議を開始"
    assert translate(title, clients) == title
    clients[0].converse.assert_not_called()
    clients[1].update_item.assert_not_called()


def test_keeps_japanese_translation_with_latin_company_names_and_hashtags(clients):
    translated = "アフリカ：Acrow Bridgeのポール・サリバン氏に聞く - #USAfricaBizSummit2026"
    clients[0].converse.return_value["output"]["message"]["content"][0]["text"] = translated
    assert translate("Africa: Q&A with Acrow Bridge's Paul Sullivan - #USAfricaBizSummit2026", clients) == translated
    assert cached_translation({"headline_translated": translated, "headline_translation_hash": title_hash("Original")}, "Original") == translated


def test_foreign_title_with_a_japanese_name_is_still_translated(clients):
    translate("Japanese readers discuss the phrase ありがとう in a new book", clients)
    clients[0].converse.assert_called_once()


@pytest.mark.parametrize("code", ["ConditionalCheckFailedException", "AccessDeniedException", "ProvisionedThroughputExceededException"])
def test_budget_errors_prevent_any_model_call(clients, code):
    clients[1].update_item.side_effect = ClientError({"Error": {"Code": code}}, "UpdateItem")
    assert translate("An English headline", clients) is None
    clients[0].converse.assert_not_called()


@pytest.mark.parametrize("title", ["", " ", "A" * 501])
def test_empty_and_oversized_titles_do_not_consume_budget(clients, title):
    assert translate(title, clients) is None
    clients[0].converse.assert_not_called()
    clients[1].update_item.assert_not_called()


@pytest.mark.parametrize("text,stop", [
    ("An untranslated headline", "end_turn"),
    ('{"title":"日本語の見出し"}', "end_turn"),
    ("日本語の見出し\n余分な説明", "end_turn"),
    ("日本語の途中", "max_tokens"),
    ("翻訳できません", "content_filtered"),
    ("あ" * 241, "end_turn"),
])
def test_invalid_or_incomplete_results_are_not_saved(clients, text, stop):
    clients[0].converse.return_value = {"stopReason": stop, "output": {"message": {"content": [{"text": text}]}}}
    assert translate("An English headline", clients) is None


def test_service_error_is_nonfatal_and_does_not_retry_the_paid_call(clients):
    clients[0].converse.side_effect = ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse")
    assert translate("An English headline", clients) is None
    clients[0].converse.assert_called_once()
    clients[1].update_item.assert_called_once()


def test_cache_is_bound_to_the_original_title():
    existing = {"headline_translated": "保存した日本語の見出し", "headline_translation_hash": title_hash("Original headline")}
    assert cached_translation(existing, "Original headline") == "保存した日本語の見出し"
    assert cached_translation(existing, "Edited headline") is None
    assert cached_translation({**existing, "headline_translated": "Untranslated text"}, "Original headline") is None
