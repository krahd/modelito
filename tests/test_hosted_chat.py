from contextlib import contextmanager
from email.message import Message
import io
import json

import pytest

from modelito import ChatOptions, Client
from modelito import hosted_chat
from modelito.exceptions import ModelitoBadResponseError, ModelitoConfigurationError
from modelito.provider_registry import get_provider_capabilities


@pytest.fixture
def request_log(monkeypatch):
    calls = []

    def respond(body):
        @contextmanager
        def opener(request, **kwargs):
            calls.append((request, kwargs))
            response = io.BytesIO(json.dumps(body).encode("utf-8"))
            response.status = 200
            response.length = 0
            response.headers = Message()
            response.headers["Content-Type"] = "application/json; charset=utf-8"
            yield response

        monkeypatch.setattr(hosted_chat, "urlopen", opener)
        return calls

    return respond


def test_anthropic_uses_explicit_messages_and_labels_summary(request_log):
    calls = request_log(
        {
            "type": "message",
            "role": "assistant",
            "model": "claude-fixture",
            "stop_reason": "end_turn",
            "content": [
                {"type": "thinking", "thinking": "summary", "signature": "opaque"},
                {"type": "text", "text": "answer"},
            ],
            "usage": {"input_tokens": 8, "output_tokens": 10, "thinking_tokens": 4},
        }
    )
    client = Client(
        "anthropic-messages", model="claude-fixture", api_key="fixture", timeout=10
    )
    result = client.chat(
        [{"role": "system", "content": "instruction"}, "question"],
        {"max_output_tokens": 32, "thinking": "summarized"},
        options=ChatOptions(capture_reasoning=True),
    )
    assert (result.text, result.reasoning_text, result.reasoning_parts[0].kind) == (
        "answer",
        "summary",
        "summary",
    )
    assert (result.tokens_in, result.tokens_out, result.reasoning_tokens) == (8, 10, 4)
    assert result.raw is None and result.continuation is None
    assert len(calls) == 1
    request, kwargs = calls[0]
    assert request.full_url == "https://api.anthropic.com/v1/messages"
    assert request.get_header("X-api-key") == "fixture"
    assert json.loads(request.data) == {
        "model": "claude-fixture",
        "system": "instruction",
        "messages": [{"role": "user", "content": "question"}],
        "max_tokens": 32,
        "thinking": {"type": "adaptive", "display": "summarized"},
        "stream": False,
    }
    assert kwargs["follow_redirects"] is False and kwargs["use_proxies"] is False


def test_gemini_preserves_reported_version_usage_and_part_index(request_log):
    calls = request_log(
        {
            "modelVersion": "gemini-fixture-version",
            "candidates": [
                {
                    "index": 0,
                    "finishReason": "MAX_TOKENS",
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "thought": True,
                                "text": "summary",
                                "thoughtSignature": "opaque",
                            },
                            {"text": "answer"},
                        ],
                    },
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 12,
                "candidatesTokenCount": 3,
                "thoughtsTokenCount": 2,
            },
        }
    )
    client = Client(
        "gemini-generate-content", model="gemini-fixture", api_key="fixture", timeout=10
    )
    result = client.chat(
        ["question", {"role": "assistant", "content": "previous"}, "again"],
        {"max_output_tokens": 32, "include_thoughts": True},
        options=ChatOptions(capture_reasoning=True),
    )
    assert (result.status, result.text, result.reasoning_text) == (
        "incomplete",
        "answer",
        "summary",
    )
    assert result.reasoning_parts[0].kind == "summary"
    assert result.answer_parts[0].block_index == 1
    assert (result.model, result.requested_model) == (
        "gemini-fixture-version",
        "gemini-fixture",
    )
    assert (result.tokens_in, result.tokens_out, result.reasoning_tokens) == (12, 3, 2)
    assert len(calls) == 1
    payload = json.loads(calls[0][0].data)
    assert payload["contents"][1]["role"] == "model"
    assert payload["generationConfig"]["thinkingConfig"] == {"includeThoughts": True}


def test_prompt_refusal_and_malformed_candidate(request_log):
    client = Client(
        "gemini-generate-content", model="gemini-fixture", api_key="fixture", timeout=2
    )
    request_log({"promptFeedback": {"blockReason": "SAFETY"}})
    assert (
        client.chat(
            ["question"], {"max_output_tokens": 32}, options=ChatOptions()
        ).status
        == "refused"
    )
    request_log(
        {
            "modelVersion": "gemini-fixture",
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": "wrong", "thought": "true"}]},
                }
            ],
        }
    )
    with pytest.raises(ModelitoBadResponseError):
        client.chat(["question"], {"max_output_tokens": 32}, options=ChatOptions())


@pytest.mark.parametrize("route", ["anthropic-messages", "gemini-generate-content"])
def test_typed_hosted_routes_are_never_selected_by_auto(monkeypatch, route):
    assert get_provider_capabilities(route) == frozenset({"typed_chat"})
    assert route not in Client.available_embedders()
    monkeypatch.setattr(Client, "_provider_from_project_profile", lambda *a: route)
    with pytest.raises(ModelitoConfigurationError, match="explicit provider selection"):
        Client("auto", model="fixture-model", api_key="fixture", timeout=2)
