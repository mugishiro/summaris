import io
import json

import pytest
from botocore.exceptions import ClientError

from backend.lambdas.summarizer import handler as summarizer  # noqa: E402


def test_default_prompt_preserves_article_and_guardrails(monkeypatch):
    monkeypatch.setattr(summarizer, "SECRET_NAME", "")
    prompt = summarizer.build_prompt(summarizer.load_prompt(), "確認する記事の本文")
    assert "確認する記事の本文" in prompt.user
    assert summarizer.GUARDRAIL_PROMPT in prompt.user
    assert "Japanese" in prompt.system


def test_nova_converse_response_can_be_parsed(monkeypatch):
    class Client:
        def converse(self, **kwargs):
            assert kwargs["modelId"] == "apac.amazon.nova-micro-v1:0"
            assert kwargs["messages"][0]["content"][0]["text"] == "article"
            return {"stopReason": "end_turn",
                    "output": {"message": {"content": [{"text": '{"summary_long":"日本語の要約"}'}]}}}

    monkeypatch.setattr(summarizer, "bedrock", Client())
    monkeypatch.setattr(summarizer, "BEDROCK_MODEL_ID", "apac.amazon.nova-micro-v1:0")
    response = summarizer.call_bedrock(summarizer.PromptPayload(system="instructions", user="article"))
    assert summarizer.parse_bedrock_response(response)["summary_long"] == "日本語の要約"


@pytest.mark.parametrize("reason", ["max_tokens", "content_filtered", None])
def test_nova_requires_normal_completion_even_with_valid_json(monkeypatch, reason):
    from unittest.mock import Mock

    client = Mock()
    client.converse.return_value = {
        "stopReason": reason,
        "output": {"message": {"content": [{"text": '{"summary_long":"日本で新たな"}'}]}},
    }
    monkeypatch.setattr(summarizer, "bedrock", client)
    monkeypatch.setattr(summarizer, "BEDROCK_MODEL_ID", "apac.amazon.nova-micro-v1:0")
    with pytest.raises(summarizer.ExternalServiceError, match="Incomplete"):
        summarizer.call_bedrock(summarizer.PromptPayload(system="", user="article"))
    client.converse.assert_called_once()


@pytest.mark.parametrize("text", [
    '{"summary_long":"日本で新たな', '日本で新たな', '[]', '{}', '{"summary_long": 123}',
    '{"summary_long":" "}', '{"summary_long":"日本語"} trailing', json.dumps({"summary_long": "長" * 501}),
])
def test_invalid_summaries_are_never_recovered_as_plain_text(text):
    with pytest.raises(summarizer.ExternalServiceError):
        summarizer.parse_bedrock_response({"content": [{"type": "text", "text": text}]})
    with pytest.raises(summarizer.ExternalServiceError):
        summarizer.parse_cloudflare_response({"result": {"response": text}})


def test_daily_limit_fails_before_calling_model(monkeypatch):
    class Table:
        def update_item(self, **kwargs):
            assert kwargs["ExpressionAttributeValues"][":limit"] == 100
            assert kwargs["Key"]["pk"] == "USAGE#SUMMARIES"
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

    class Resource:
        def Table(self, name):
            assert name == "usage-table"
            return Table()

    monkeypatch.setattr(summarizer, "MAX_DAILY_SUMMARIES", 100)
    monkeypatch.setattr(summarizer, "USAGE_TABLE_NAME", "usage-table")
    monkeypatch.setattr(summarizer, "SECRET_NAME", "")
    monkeypatch.setattr(summarizer.boto3, "resource", lambda *args, **kwargs: Resource())
    monkeypatch.setattr(summarizer, "call_bedrock", lambda *args: pytest.fail("Paid model must not be called"))
    monkeypatch.setattr(summarizer, "call_cloudflare", lambda *args: pytest.fail("Paid model must not be called"))
    with pytest.raises(summarizer.DailySummaryLimitExceeded):
        summarizer.handle({"article_body": "記事本文", "generate_detailed_summary": True}, None)


def test_build_prompt_includes_article_and_guidance():
    config = summarizer.PromptConfig(
        system="system prompt",
        user_template="記事:\n{article_body}\n\n{guidance}",
    )
    payload = summarizer.build_prompt(config, "本文テキスト")

    assert payload.system == "system prompt"
    assert "本文テキスト" in payload.user
    assert "JSON は次の仕様" in payload.user


def test_parse_response_extracts_json_payload():
    raw = {
        "content": [
            {
                "type": "text",
                "text": "```json\n{\n"
                '  "summary_long": "長い要約"\n'
                "}\n```"
            }
        ]
    }

    result = summarizer.parse_bedrock_response(raw)
    assert result["summary_long"] == "長い要約"


def test_parse_cloudflare_response_extracts_json_payload():
    raw = {
        "success": True,
        "result": {
            "response": "```json\n{\n"
            '  "summary_long": "長い要約"\n'
            "}\n```"
        },
    }

    result = summarizer.parse_cloudflare_response(raw)
    assert result["summary_long"] == "長い要約"


def test_should_generate_detailed_requires_requested_at():
    event = {
        "article_body": "本文",
        "request_context": {
            "reason": "detail",
        },
    }

    assert summarizer._should_generate_detailed(event) is False  # pylint: disable=protected-access


def test_should_generate_detailed_accepts_flag_or_timestamp():
    with_flag = {
        "article_body": "本文",
        "generate_detailed_summary": True,
        "request_context": {
            "reason": "ingest",
        },
    }
    with_timestamp = {
        "article_body": "本文",
        "request_context": {
            "reason": "manual_detail",
            "requested_at": "1712345678",
        },
    }

    assert summarizer._should_generate_detailed(with_flag) is True  # pylint: disable=protected-access
    assert summarizer._should_generate_detailed(with_timestamp) is True  # pylint: disable=protected-access


def test_call_bedrock_retries_on_throttling(monkeypatch: pytest.MonkeyPatch):
    class DummyClient:
        def __init__(self):
            self.calls = 0

        def invoke_model(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise ClientError(
                    {"Error": {"Code": "ThrottlingException", "Message": "slow down"}},
                    "InvokeModel",
                )
            return {"body": io.BytesIO(b'{"ok": true}')}

    dummy = DummyClient()
    monkeypatch.setattr(summarizer, "bedrock", dummy)
    monkeypatch.setattr(summarizer.time, "sleep", lambda s: None)

    result = summarizer.call_bedrock(summarizer.PromptPayload(system="", user=""))
    assert result["ok"] is True
    assert dummy.calls == 2


def test_handle_returns_summaries(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        summarizer,
        "load_prompt",
        lambda: summarizer.PromptConfig(system="sys", user_template="{article_body}{guidance}"),
    )
    monkeypatch.setattr(
        summarizer,
        "call_bedrock",
        lambda prompt: {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "summary_long": "長い",
                        }
                    )
                }
            ]
        },
    )
    monkeypatch.setattr(summarizer, "_enforce_summary_quality", lambda article, summary: summary)

    event = {"article_body": "本文", "source": {"id": "bbc"}, "generate_detailed_summary": True}
    result = summarizer.handle(event, context=None)

    assert result["summaries"]["summary_long"] == "長い"
    assert result["llm"]["model_id"] == summarizer.BEDROCK_MODEL_ID
    assert result["llm"]["provider"] == "bedrock"


def test_handle_cloudflare_fallback(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(summarizer, "SUMMARIZER_PROVIDER", "cloudflare", raising=False)
    monkeypatch.setattr(
        summarizer,
        "load_prompt",
        lambda: summarizer.PromptConfig(system="sys", user_template="{article_body}{guidance}"),
    )
    def raise_cloudflare_error(prompt):
        raise summarizer.ExternalServiceError("boom")

    monkeypatch.setattr(summarizer, "call_cloudflare", raise_cloudflare_error)
    monkeypatch.setattr(
        summarizer,
        "call_bedrock",
        lambda prompt: {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "summary_long": "長い",
                        }
                    )
                }
            ]
        },
    )
    monkeypatch.setattr(summarizer, "_enforce_summary_quality", lambda article, summary: summary)

    event = {"article_body": "本文", "source": {"id": "bbc"}, "generate_detailed_summary": True}
    result = summarizer.handle(event, context=None)

    assert result["summaries"]["summary_long"] == "長い"
    assert result["llm"]["provider"] == "bedrock"
    assert result["llm"]["fallback_origin"]["provider"] == "cloudflare"


def test_japanese_paraphrase_can_match_without_copying_a_clause():
    article = "市内の鉄道会社が来月から運賃の値上げを行うと発表しました。"
    summary = {"summary_long": "鉄道運賃が来月改定されます。"}
    assert summarizer._enforce_summary_quality(article, summary) == summary
    unrelated = {"summary_long": "宇宙探査船が月面に着陸したと発表しました。"}
    assert not summarizer._enforce_summary_quality(article, unrelated)["summary_long"]
    assert not summarizer._has_article_overlap(article, "発表。")
