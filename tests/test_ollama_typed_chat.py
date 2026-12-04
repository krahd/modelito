"""Native protocol regressions for opt-in typed Ollama chat."""

from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import traceback
from urllib.error import URLError

import pytest

from modelito import ChatOptions, Client, Message
from modelito.exceptions import (
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoConnectionError,
    ModelitoProviderError,
    ModelitoTimeoutError,
    ModelitoUnsupportedCapabilityError,
)
from modelito.ollama import OllamaProvider


def completion(content="  M\n", thinking="First, there are two players."):
    return {
        "model": "qwen3:latest", "done": True, "done_reason": "stop",
        "message": {"role": "assistant", "content": content, "thinking": thinking},
        "prompt_eval_count": 10, "eval_count": 20,
    }


@pytest.fixture
def native(monkeypatch):
    calls = []
    response = completion()

    def post(url, payload, timeout, policy, **kwargs):
        calls.append((url, deepcopy(payload), timeout, policy))
        assert policy.max_attempts == 1
        assert kwargs == {"follow_redirects": False, "strict_json": True}
        return deepcopy(response)

    monkeypatch.setattr("modelito.ollama.json_post", post)
    return response, calls


def chat(options=ChatOptions(), settings=None):
    return Client(provider="ollama", model="qwen3").chat(
        [Message("user", "  Do not modify this prompt.\n")],
        settings=settings, options=options,
    )


def test_exact_native_answer_and_optional_channels(native):
    response, calls = native
    actual = chat(ChatOptions(capture_reasoning=True, capture_raw=True))
    assert actual.text == "  M\n"
    assert actual.reasoning_text == response["message"]["thinking"]
    assert actual.reasoning_parts[0].kind == "trace"
    assert actual.status == "completed"
    assert actual.reasoning_status == "available"
    assert actual.answer_parts[0].text == actual.text
    assert actual.raw == response
    assert actual.raw is not response
    assert actual.model == "qwen3:latest"
    assert actual.requested_model == "qwen3"
    assert (actual.provider, actual.api_family) == ("ollama", "ollama-chat")
    assert (actual.tokens_in, actual.tokens_out, actual.reasoning_tokens) == (10, 20, None)
    assert len(calls) == 1
    assert calls[0][0].endswith("/api/chat")
    assert calls[0][1] == {
        "model": "qwen3", "stream": False,
        "messages": [{"role": "user", "content": "  Do not modify this prompt.\n"}],
    }


def test_capture_off_discards_reasoning_without_changing_generation(native):
    result = chat()
    assert result.reasoning_parts == ()
    assert result.reasoning_status == "not_requested"
    assert result.reasoning_text is None and result.raw is None
    assert result.provider_metadata == {}
    assert "think" not in native[1][0][1]


@pytest.mark.parametrize("text", ["First, there are two players...", "<think>B</think>\nM", "I cannot help."])
def test_explanatory_refusal_and_literal_tags_remain_answer(native, text):
    native[0]["message"]["content"] = text
    native[0]["message"]["thinking"] = "B"
    result = chat(ChatOptions(capture_reasoning=True))
    assert result.text == text and result.status == "completed"
    assert result.reasoning_text == "B"


@pytest.mark.parametrize("thinking", ["", None])
def test_absent_or_empty_reasoning_is_not_returned(native, thinking):
    if thinking is None:
        del native[0]["message"]["thinking"]
    else:
        native[0]["message"]["thinking"] = thinking
    result = chat(ChatOptions(capture_reasoning=True))
    assert result.reasoning_status == "not_returned"
    assert result.reasoning_text is None


@pytest.mark.parametrize("reason,text,tools,status", [
    ("stop", "M", [], "completed"),
    ("length", "M", [], "incomplete"),
    ("stop", "", [], "no_answer"),
    (None, "M", [], "unknown"),
    ("new-provider-reason", "M", [], "unknown"),
    ("stop", "M", [{"function": {"name": "move", "arguments": {}}}], "tool_call"),
    ("length", "M", [{"function": {"name": "move", "arguments": {}}}], "incomplete"),
])
def test_terminal_outcomes_do_not_promote_text_to_success(native, reason, text, tools, status):
    native[0]["done_reason"] = reason
    native[0]["message"].update(content=text, tool_calls=tools)
    result = chat()
    assert result.status == status
    assert result.text == text
    assert result.finish_reason == reason


@pytest.mark.parametrize("update", [
    {"done": False}, {"done": 1}, {"done": None}, {"model": "other"},
    {"message": None}, {"message": {"content": None}},
    {"message": {"content": ["M"]}}, {"message": {"content": "M", "thinking": None}},
    {"message": {"role": "user", "content": "M"}},
    {"message": {"content": "M", "tool_calls": "not-a-list"}},
    {"message": {"content": "M", "tool_calls": ["bad"]}},
    {"message": {"content": "M", "images": ["binary"]}},
    {"done_reason": 12}, {"eval_count": -1}, {"eval_count": True},
    {"prompt_eval_count": "10"},
])
def test_malformed_native_output_is_never_coerced(native, update):
    native[0].update(update)
    with pytest.raises(ModelitoBadResponseError):
        chat()


def test_provider_error_does_not_echo_sensitive_payload(native):
    native[0]["error"] = "sensitive prompt or credential"
    with pytest.raises(ModelitoProviderError) as caught:
        chat()
    assert "sensitive" not in str(caught.value)


@pytest.mark.parametrize("settings", [
    {"temperature": "1"}, {"temperature": float("nan")},
    {"stream": True}, {"timeout": 0}, {"timeout": True}, {"timeout": "10"},
    {"timeout": float("inf")}, {"timeout": 10 ** 1000},
    {"unknown": 1}, {"tools": []}, {"max_tokens": True},
    {"response_format": {"type": "json_object"}}, {"think": 1},
    {"options": []}, {"options": {"unknown": 1}},
    {"options": {"num_ctx": "100"}}, {"options": {"temperature": False}},
    {"temperature": 0, "options": {"temperature": False}},
    {"num_ctx": 10, "options": {"num_ctx": 20}},
    {"format": "xml"}, {"logprobs": 1}, {"top_logprobs": -1},
])
def test_bad_or_unsupported_settings_fail_before_network(native, settings):
    with pytest.raises(ModelitoConfigurationError):
        chat(settings=settings)
    assert native[1] == []


def test_legacy_token_limit_alias_preserves_configured_limit(native):
    chat(settings={"max_tokens": 100})
    assert native[1][0][1]["options"] == {"num_predict": 100}


@pytest.mark.parametrize("strict", [False, "false", "true", 1, 0, None])
def test_direct_provider_strict_configuration_retains_caller_intent(native, strict):
    provider = OllamaProvider(model="qwen3", strict=strict)
    with pytest.raises(ModelitoConfigurationError):
        Client(provider).chat(["M"], options=ChatOptions())
    assert native[1] == []


@pytest.mark.parametrize("configuration", [
    {"host": "http://user:secret@localhost"},
    {"host": "http://localhost?key=secret"}, {"host": "http://localhost#fragment"},
    {"host": "ftp://localhost"}, {"host": ""}, {"host": "http://local host"},
    {"host": "http://localhost:0"}, {"port": 0}, {"port": True}, {"port": "11434"},
])
def test_typed_endpoint_rejects_silently_dropped_configuration(native, configuration):
    provider = OllamaProvider(model="qwen3", **configuration)
    with pytest.raises(ModelitoConfigurationError):
        Client(provider).chat(["M"], options=ChatOptions())
    assert native[1] == []


def test_typed_endpoint_preserves_reverse_proxy_prefix(native):
    provider = OllamaProvider(model="qwen3", host="https://runtime.example/ollama", port=443)
    Client(provider).chat(["M"], options=ChatOptions())
    assert native[1][0][0] == "https://runtime.example:443/ollama/api/chat"


@pytest.mark.parametrize("settings", [
    {"max_tokens": 10, "num_predict": 20},
    {"max_tokens": 10, "options": {"num_predict": 20}},
    {"max_tokens": 0, "options": {"num_predict": False}},
])
def test_conflicting_token_limits_fail_before_network(native, settings):
    with pytest.raises(ModelitoConfigurationError):
        chat(settings=settings)
    assert native[1] == []


def test_native_options_are_exact_and_not_mutated(native):
    settings = {"temperature": 0.7, "options": {"num_ctx": 1024}, "keep_alive": "5m"}
    before = deepcopy(settings)
    chat(settings=settings)
    assert settings == before
    assert native[1][0][1]["options"] == {"temperature": 0.7, "num_ctx": 1024}
    assert native[1][0][1]["keep_alive"] == "5m"


def test_explicit_think_uses_show_but_capture_alone_does_not(monkeypatch):
    requests = []

    def post(url, payload, timeout, policy, **kwargs):
        requests.append((url, deepcopy(payload), timeout))
        if url.endswith("/api/show"):
            return {"thinking": {"values": ["low", "medium", "high"], "default": "medium"}}
        return completion()

    monkeypatch.setattr("modelito.ollama.json_post", post)
    result = chat(settings={"think": False})
    assert len(requests) == 2
    assert requests[1][1]["think"] is False
    evidence = result.provider_metadata["thinking_control"]
    assert evidence["capability"] == "known"
    assert "cannot be assumed disabled" in evidence["effect"]
    assert requests[1][2] <= requests[0][2]
    assert result.reasoning_text is None


@pytest.mark.parametrize("metadata,requested", [
    ({"thinking": {"values": ["low", "high"]}}, "medium"),
    ({"thinking": {"values": [False]}}, True),
])
def test_known_unsupported_thinking_control_never_generates(monkeypatch, metadata, requested):
    calls = []
    def post(url, *args, **kwargs):
        calls.append(url)
        return metadata
    monkeypatch.setattr("modelito.ollama.json_post", post)
    with pytest.raises(ModelitoConfigurationError):
        chat(settings={"think": requested})
    assert len(calls) == 1 and calls[0].endswith("/api/show")


def test_missing_thinking_metadata_remains_unknown(monkeypatch):
    monkeypatch.setattr("modelito.ollama.json_post", lambda url, *a, **k:
                        {} if url.endswith("/api/show") else completion())
    result = chat(settings={"think": True})
    assert result.provider_metadata["thinking_control"] == {"requested": True, "capability": "unknown"}


def test_unknown_constructor_empty_history_and_continuation_are_rejected(native):
    with pytest.raises(ModelitoConfigurationError):
        OllamaProvider(model="qwen3", other=1).chat_typed(["x"], options=ChatOptions())
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        OllamaProvider(model="qwen3").chat_typed([], options=ChatOptions())
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        chat(ChatOptions(capture_continuation=True))
    with pytest.raises(ModelitoConfigurationError):
        OllamaProvider(strict=False, model="qwen3").chat_typed(["x"], options=ChatOptions())
    assert native[1] == []


@pytest.mark.parametrize("error,kind", [
    (TimeoutError("sensitive"), ModelitoTimeoutError),
    (URLError("sensitive"), ModelitoConnectionError),
])
def test_transport_error_is_single_attempt_and_sanitised(monkeypatch, error, kind):
    calls = []
    def fail(*args, **kwargs):
        calls.append(kwargs["policy"].max_attempts)
        raise error
    monkeypatch.setattr("modelito.ollama.json_post", fail)
    with pytest.raises(kind) as caught:
        chat()
    assert calls == [1]
    assert "sensitive" not in str(caught.value)


def test_real_native_transport_preserves_fields_and_never_retries(monkeypatch):
    monkeypatch.setattr("modelito._http_deadline._PROXIES", {})
    calls = []
    response = completion()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            calls.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        provider = OllamaProvider(host="http://127.0.0.1", port=server.server_port, model="qwen3", timeout=2)
        result = provider.chat_typed([Message("user", "original\n")], options=ChatOptions(capture_reasoning=True))
        assert result.text == response["message"]["content"]
        assert result.reasoning_text == response["message"]["thinking"]
        assert calls == [("/api/chat", {"model": "qwen3", "messages": [{"role": "user", "content": "original\n"}], "stream": False})]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_capability_probe_and_generation_share_deadline(monkeypatch):
    calls = []
    def post(url, payload, timeout, policy, **kwargs):
        calls.append(url)
        time.sleep(0.025)
        return {} if url.endswith("/api/show") else completion()
    monkeypatch.setattr("modelito.ollama.json_post", post)
    with pytest.raises(ModelitoTimeoutError):
        chat(settings={"timeout": 0.01, "think": True})
    assert len(calls) == 1 and calls[0].endswith("/api/show")


@pytest.mark.parametrize("status,body,error", [
    (301, b"", ModelitoProviderError),
    (302, b"", ModelitoProviderError),
    (303, b"", ModelitoProviderError),
    (307, b"", ModelitoProviderError),
    (308, b"", ModelitoProviderError),
    (200, b'{"done": false, "done": true}', ModelitoBadResponseError),
    (200, b'{"private_field": NaN}', ModelitoBadResponseError),
    (200, b'\xff', ModelitoBadResponseError),
    (500, b'private-provider-detail', ModelitoProviderError),
])
def test_strict_http_refuses_redirects_and_ambiguous_json(monkeypatch, status, body, error):
    monkeypatch.setattr("modelito._http_deadline._PROXIES", {})
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            calls.append(("POST", self.path))
            self.send_response(status)
            self.send_header("Location", "/different-endpoint")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            calls.append(("GET", self.path))
            data = json.dumps(completion("B")).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()
    try:
        provider = OllamaProvider(host="http://127.0.0.1", port=server.server_port, model="qwen3", timeout=2)
        with pytest.raises(error) as caught:
            provider.chat_typed(["M"], options=ChatOptions())
        assert calls == [("POST", "/api/chat")]
        formatted = "".join(traceback.format_exception(caught.type, caught.value, caught.tb))
        assert "private-provider-detail" not in formatted
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
    assert not worker.is_alive()
