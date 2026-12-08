"""Internal Responses transport, with no real hosted calls."""

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from modelito import _responses_transport as transport
from modelito.exceptions import (
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoProviderError,
    ModelitoTimeoutError,
    ModelitoUnsupportedCapabilityError,
)
from modelito.messages import ChatOptions, Message

MODEL = "fixture-2026-12-04"
KEY = "fixture-not-a-real-key"
SETTINGS = {"max_output_tokens": 100}
MESSAGES = [Message("system", "  system\n"), {"role": "assistant", "content": "é"}, "  user "]
EXPECTED = [
    {"role": "system", "content": "  system\n"},
    {"role": "assistant", "content": "é"},
    {"role": "user", "content": "  user "},
]


def build(settings=SETTINGS, options=ChatOptions(), messages=MESSAGES):
    return transport.build_responses_request(
        iter(messages), model=MODEL, settings=settings, options=options,
    )


def request(**kwargs):
    args = dict(model=MODEL, api_key=KEY, settings=SETTINGS, options=ChatOptions(), timeout=2)
    args.update(kwargs)
    return transport.request_responses(iter(MESSAGES), **args)


def test_request_capture_independent_and_exact_roles():
    settings = {"max_output_tokens": 100, "reasoning": {"effort": "low", "summary": "auto"}}
    before = json.dumps(settings)
    result = build(settings, ChatOptions(capture_reasoning=True, capture_raw=True))
    assert result == build(settings)
    assert result["input"] == EXPECTED
    assert result["store"] is False and result["stream"] is False
    assert result["background"] is False and result["truncation"] == "disabled"
    assert "reasoning" not in build()
    result["reasoning"]["effort"] = "high"
    assert json.dumps(settings) == before


@pytest.mark.parametrize("settings", [
    None, {}, {"max_output_tokens": True}, {"max_output_tokens": 0},
    {"max_output_tokens": -1}, {"max_output_tokens": 1.5},
    {**SETTINGS, "tools": []}, {**SETTINGS, "previous_response_id": "x"},
    {**SETTINGS, "conversation": "x"}, {**SETTINGS, "stream": True},
    {**SETTINGS, "background": True}, {**SETTINGS, "truncation": "auto"},
    {**SETTINGS, "store": "false"}, {**SETTINGS, "reasoning": {"mode": "pro"}},
    {**SETTINGS, "reasoning": {"effort": "unknown"}},
    {**SETTINGS, "reasoning": {"summary": []}},
    {**SETTINGS, "temperature": float("nan")}, {**SETTINGS, "top_p": True},
    {**SETTINGS, "temperature": 3}, {**SETTINGS, "model": "other"},
])
def test_invalid_settings_fail_before_transport(monkeypatch, settings):
    monkeypatch.setattr(transport, "urlopen", lambda *a, **k: pytest.fail("network attempted"))
    with pytest.raises(ModelitoConfigurationError):
        request(settings=settings)


@pytest.mark.parametrize("key", ["", "x\r\ny", " x", "é", None])
def test_invalid_credentials_fail_before_transport(monkeypatch, key):
    monkeypatch.setattr(transport, "urlopen", lambda *a, **k: pytest.fail("network attempted"))
    with pytest.raises(ModelitoConfigurationError):
        request(api_key=key)


@pytest.mark.parametrize("timeout", [0, -1, True, float("inf"), float("nan"), "2", 10**400])
def test_invalid_deadlines_fail_before_transport(monkeypatch, timeout):
    monkeypatch.setattr(transport, "urlopen", lambda *a, **k: pytest.fail("network attempted"))
    with pytest.raises(ModelitoConfigurationError):
        request(timeout=timeout)


def test_unsupported_history_and_continuation():
    with pytest.raises(ModelitoConfigurationError):
        build(messages=[{"role": "user", "content": [{"type": "image"}]}])
    with pytest.raises(ModelitoConfigurationError):
        build(messages=[])
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        build(options=ChatOptions(capture_continuation=True))


def response_body():
    return {
        "object": "response", "id": "resp_1", "model": MODEL, "status": "completed",
        "output": [
            {"type": "reasoning", "id": "rs_1", "summary": [{"type": "summary_text", "text": "B"}]},
            {"type": "message", "id": "msg_1", "role": "assistant", "phase": "final_answer",
             "status": "completed", "content": [{"type": "output_text", "text": " M \n"}]},
        ],
    }


@contextmanager
def wire(monkeypatch, *, status=200, body=None, mode=None, request_id=None):
    requests = []
    entered = threading.Event()
    released = threading.Event()
    content = json.dumps(response_body()).encode() if body is None else body

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            requests.append((self.path, self.headers.get("Authorization"),
                             json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(status)
            if status in (301, 302, 307, 308):
                self.send_header("Location", "/redirected")
            self.send_header("Content-Type", "application/json")
            if request_id is not None:
                self.send_header("x-request-id", request_id)
            self.send_header("Content-Length", str(len(content) + (20 if mode == "short" else 0)))
            self.end_headers()
            try:
                if mode == "stall":
                    self.wfile.write(content[:5])
                    self.wfile.flush()
                    entered.set()
                    released.wait(5)
                else:
                    self.wfile.write(content)
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    monkeypatch.setattr(transport, "_RESPONSES_URL", f"http://127.0.0.1:{server.server_port}/v1/responses")
    try:
        yield requests, entered
    finally:
        released.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_one_native_request_and_same_response_parser(monkeypatch):
    with wire(monkeypatch) as (requests, _):
        result = request(options=ChatOptions(capture_reasoning=True))
        assert result.text == " M \n" and result.reasoning_text == "B"
        assert result.reasoning_parts[0].kind == "summary"
        assert result.raw is None and result.status == "completed"
        assert requests == [("/v1/responses", "Bearer " + KEY, build())]


@pytest.mark.parametrize("status", [301, 302, 307, 308, 400, 401, 402, 403, 404, 429, 500])
def test_error_never_retries_redirects_or_leaks_body(monkeypatch, status):
    with wire(monkeypatch, status=status, body=b'{"error":"private-body"}') as (requests, _):
        with pytest.raises(ModelitoProviderError) as error:
            request()
        assert error.value.http_status == status
        assert str(status) in str(error.value)
        assert KEY not in str(error.value) and "private-body" not in str(error.value)
        assert len(requests) == 1


@pytest.mark.parametrize("body", [b'{"object":"response","object":"response"}', b'\xff', b'{}'])
def test_invalid_json_or_envelope(monkeypatch, body):
    with wire(monkeypatch, body=body) as (requests, _):
        with pytest.raises(ModelitoBadResponseError):
            request()
        assert len(requests) == 1


def test_partial_body_never_completes(monkeypatch):
    with wire(monkeypatch, mode="short") as (requests, _):
        with pytest.raises(ModelitoBadResponseError):
            request()
        assert len(requests) == 1


def test_total_deadline_after_partial_read(monkeypatch):
    with wire(monkeypatch, mode="stall") as (requests, entered):
        start = time.monotonic()
        with pytest.raises(ModelitoTimeoutError):
            request(timeout=0.7)
        assert time.monotonic() - start < 3
        assert entered.is_set() and len(requests) == 1


def test_response_size_limit(monkeypatch):
    monkeypatch.setattr(transport, "_MAX_RESPONSE_BYTES", 10)
    with wire(monkeypatch) as (requests, _):
        with pytest.raises(ModelitoBadResponseError):
            request()
        assert len(requests) == 1


def test_reported_controls_and_request_id_are_distinct_from_requested(monkeypatch):
    body = response_body()
    body.update(store=False, background=False, truncation="disabled",
                max_output_tokens=80, temperature=None,
                reasoning={"effort": "medium", "summary": "detailed", "other": "private"})
    with wire(monkeypatch, body=json.dumps(body).encode(), request_id="req_fixture123"):
        response = request(settings={**SETTINGS, "reasoning": {"effort": "low", "summary": "auto"}})
    assert response.request_id == "req_fixture123"
    assert response.adapter_version == "responses-http-v1"
    requested = response.provider_metadata["requested_controls"]
    reported = response.provider_metadata["reported_controls"]
    assert requested["reasoning"] == {"effort": "low", "summary": "auto"}
    assert reported["reasoning"] == {"effort": "medium", "summary": "detailed"}
    assert requested["max_output_tokens"] == 100 and reported["max_output_tokens"] == 80
    assert reported["temperature"] is None
    assert "stream" not in reported
    assert "private" not in repr(reported)


@pytest.mark.parametrize("controls", [
    {"store": True}, {"background": True}, {"stream": True},
    {"truncation": "auto"}, {"max_output_tokens": 101},
    {"max_output_tokens": True}, {"temperature": False},
    {"reasoning": []}, {"reasoning": {"effort": "secret"}},
])
def test_conflicting_or_malformed_reported_controls_are_not_success(monkeypatch, controls):
    body = response_body()
    body.update(controls)
    with wire(monkeypatch, body=json.dumps(body).encode()) as (requests, _):
        with pytest.raises(ModelitoBadResponseError) as error:
            request()
        assert "secret" not in str(error.value)
        assert len(requests) == 1


def test_unreported_controls_and_untrusted_request_id_are_not_invented(monkeypatch):
    with wire(monkeypatch, request_id="private header value"):
        response = request()
    assert response.request_id is None
    assert response.provider_metadata["reported_controls"] == {}


def test_explicit_storage_selection_is_transmitted_without_change(monkeypatch):
    body = response_body()
    body["store"] = True
    with wire(monkeypatch, body=json.dumps(body).encode()) as (requests, _):
        response = request(settings={**SETTINGS, "store": True})
    assert requests[0][2]["store"] is True
    assert response.provider_metadata["reported_controls"]["store"] is True


def test_direct_transport_ignores_ambient_proxy(monkeypatch):
    from modelito import _http_deadline
    monkeypatch.setattr(_http_deadline, "_PROXIES", {"http": "http://127.0.0.1:1"})
    monkeypatch.setattr("urllib.request.proxy_bypass", lambda *a: False)
    with wire(monkeypatch) as (requests, _):
        assert request().status == "completed"
    assert len(requests) == 1


def test_explicit_client_route_preserves_one_native_request(monkeypatch):
    from modelito import Client, get_provider_capabilities

    assert get_provider_capabilities("openai-responses") == frozenset({"typed_chat"})
    assert get_provider_capabilities("openai") == frozenset()
    assert "openai-responses" not in Client.available_embedders()
    with wire(monkeypatch) as (requests, _):
        client = Client("openai-responses", model=MODEL, api_key=KEY, timeout=2)
        result = client.chat(iter(MESSAGES), SETTINGS, options=ChatOptions(capture_reasoning=True))
        assert result.text == " M \n"
        assert result.reasoning_text == "B" and result.api_family == "responses"
        assert requests == [("/v1/responses", "Bearer " + KEY, build())]
        assert KEY not in repr(client.provider)


def test_direct_provider_client_and_capture_defaults(monkeypatch):
    from modelito import Client, OpenAIResponsesProvider

    with wire(monkeypatch) as (requests, _):
        provider = OpenAIResponsesProvider(MODEL, api_key=KEY, timeout=2)
        result = Client(provider).chat(MESSAGES, SETTINGS, options=ChatOptions())
        assert result.reasoning_text is None and result.raw is None
        assert result.reasoning_status == "not_requested"
        assert len(requests) == 1


@pytest.mark.parametrize("method", ["chat", "summarize", "stream", "chat_json", "stream_events", "list_models"])
def test_responses_unsupported_surfaces_do_not_generate(monkeypatch, method):
    from modelito import Client

    monkeypatch.setattr(transport, "urlopen", lambda *a, **kw: pytest.fail("network attempted"))
    client = Client("openai-responses", model=MODEL, api_key=KEY, timeout=2)
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        result = getattr(client, method)(*(() if method == "list_models" else (MESSAGES,)))
        if method == "stream":
            list(result)


@pytest.mark.parametrize("kwargs", [
    {"strict": False}, {"base_url": "https://example.invalid"},
    {"max_retries": 2}, {"client": object()},
])
def test_responses_typed_route_rejects_ignored_configuration(monkeypatch, kwargs):
    from modelito import Client

    monkeypatch.setattr(transport, "urlopen", lambda *a, **kw: pytest.fail("network attempted"))
    client = Client("openai-responses", model=MODEL, api_key=KEY, timeout=2, **kwargs)
    with pytest.raises(ModelitoConfigurationError):
        client.chat(MESSAGES, SETTINGS, options=ChatOptions())


def test_no_ambient_credentials_or_auto_hosted_route(monkeypatch):
    from modelito import Client

    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setattr(transport, "urlopen", lambda *a, **kw: pytest.fail("network attempted"))
    with pytest.raises(ModelitoConfigurationError, match="explicit API key"):
        Client("openai-responses", model=MODEL, timeout=2)
    monkeypatch.setattr(Client, "_provider_from_project_profile", lambda *a: "openai-responses")
    with pytest.raises(ModelitoConfigurationError, match="explicit provider selection"):
        Client("auto", model=MODEL, api_key=KEY, timeout=2)


def test_hosted_error_is_not_retried_by_client(monkeypatch):
    from modelito import Client

    with wire(monkeypatch, status=429) as (requests, _):
        client = Client("openai-responses", model=MODEL, api_key=KEY, timeout=2)
        with pytest.raises(ModelitoProviderError, match="429") as error:
            client.chat(MESSAGES, SETTINGS, options=ChatOptions())
        assert error.value.http_status == 429
        assert len(requests) == 1


@pytest.mark.parametrize("kwargs", [
    {"strict": False}, {"base_url": "https://example.invalid"}, {"max_retries": 2},
])
def test_direct_registry_dispatch_cannot_drop_configuration(monkeypatch, kwargs):
    from modelito.provider_registry import get_provider

    monkeypatch.setattr(transport, "urlopen", lambda *a, **kw: pytest.fail("network attempted"))
    provider = get_provider("openai-responses", model=MODEL, api_key=KEY, timeout=2, **kwargs)
    with pytest.raises(ModelitoConfigurationError):
        provider.chat_typed(MESSAGES, SETTINGS, options=ChatOptions())


@pytest.mark.parametrize("source", ["env", "prefer", "default", "remote"])
def test_auto_cannot_select_hosted_candidate_from_other_sources(monkeypatch, source):
    from modelito import Client

    monkeypatch.setattr(Client, "_provider_from_project_profile", lambda *a: None)
    monkeypatch.setattr(Client, "_is_macos_apple_silicon", lambda: False)
    monkeypatch.setattr(Client, "_ollama_probe", lambda *a: {"available": False})
    monkeypatch.delenv("MODELITO_PROVIDER", raising=False)
    monkeypatch.delenv("MODELITO_REMOTE_PROVIDER", raising=False)
    monkeypatch.setattr(transport, "urlopen", lambda *a, **kw: pytest.fail("network attempted"))
    kwargs = {}
    if source == "env":
        monkeypatch.setenv("MODELITO_PROVIDER", "openai-responses")
    elif source == "prefer":
        kwargs["prefer"] = ["openai-responses"]
    elif source == "default":
        kwargs["default_provider"] = "openai-responses"
    else:
        monkeypatch.setenv("MODELITO_REMOTE_PROVIDER", "openai-responses")
    with pytest.raises(ModelitoConfigurationError, match="explicit provider selection"):
        Client("auto", model=MODEL, api_key=KEY, timeout=2, **kwargs)


@pytest.mark.parametrize(("fields", "expected"), [
    ({"code": "rate_limit_exceeded"}, "rate_limit_exceeded"),
    ({"type": "insufficient_quota", "code": None}, "insufficient_quota"),
    ({"type": "insufficient_quota", "code": "project_spend_limit_exceeded"}, "project_spend_limit_exceeded"),
    ({"code": "credit_balance_exhausted"}, "credit_balance_exhausted"),
    ({"code": KEY, "type": "rate_limit_exceeded"}, None),
    ({"code": ["rate_limit_exceeded"]}, None),
])
@pytest.mark.parametrize("status", [429, 200])
def test_safe_provider_code_in_http_and_terminal_failure(monkeypatch, fields, expected, status):
    body = dict(response_body(), status="failed", error=dict(fields, message=KEY, param=KEY))
    with wire(monkeypatch, status=status, body=json.dumps(body).encode()) as (requests, _):
        with pytest.raises(ModelitoProviderError) as error:
            request()
        assert error.value.http_status == status
        assert error.value.provider_code == expected
        assert KEY not in str(error.value)
        assert len(requests) == 1


@pytest.mark.parametrize(("mode", "body"), [
    (None, b'{"error":{"code":"slow_down","code":"insufficient_quota"}}'),
    (None, b'{"error":{"code":"rate_limit_exceeded"}}' + b' ' * 8192),
    ("short", b'{"error":{"code":"rate_limit_exceeded"}}'),
    ("stall", b'{"error":{"code":"rate_limit_exceeded"}}'),
])
def test_unusable_error_body_retains_only_http_status(monkeypatch, mode, body):
    with wire(monkeypatch, status=429, body=body, mode=mode) as (requests, _):
        with pytest.raises(ModelitoProviderError) as error:
            request(timeout=0.3)
        assert (error.value.http_status, error.value.provider_code) == (429, None)
        assert len(requests) == 1
