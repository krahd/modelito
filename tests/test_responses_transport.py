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
def wire(monkeypatch, *, status=200, body=None, mode=None):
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


@pytest.mark.parametrize("status", [301, 302, 307, 308, 400, 401, 403, 404, 429, 500])
def test_error_never_retries_redirects_or_leaks_body(monkeypatch, status):
    with wire(monkeypatch, status=status, body=b'{"error":"private-body"}') as (requests, _):
        with pytest.raises(ModelitoProviderError) as error:
            request()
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
