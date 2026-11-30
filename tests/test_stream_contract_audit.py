"""Regression tests for the 2026-11-27 stream/response contract audit.

Each test pins a defect that existed in 1.4.8: silent stream truncation,
unpropagated in-stream errors, weak raw completion validation, incomplete SSE
parsing, fallback output appended after real streamed output, and structured
JSON type checks.
"""

from __future__ import annotations

import asyncio
import copy
import json
import socket
import threading
from typing import Any, Iterable, List
from urllib.error import URLError

import pytest

from modelito import errors as modelito_errors
from modelito._sse import iter_sse_data
from modelito.client import Client
from modelito.exceptions import (
    ModelitoBadResponseError,
    ModelitoConnectionError,
    ModelitoProviderError,
)
from modelito.mock_provider import MockProvider
from modelito.ollama import OllamaProvider
from modelito.openai import OpenAIProvider
from modelito.openai_compat import OpenAICompatibleHTTPProvider

CHUNK = {
    "id": "c",
    "object": "chat.completion.chunk",
    "choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": None}],
}


class _LineResponse:
    """Minimal urlopen response whose readline replays bytes lines."""

    def __init__(self, lines: Iterable[Any], fail_after: bool = False) -> None:
        # Split multi-line strings the way a socket's readline would.
        self._lines: List[Any] = []
        for line in lines:
            if isinstance(line, str):
                self._lines.extend(line.splitlines(keepends=True))
            else:
                self._lines.append(line)
        self._fail_after = fail_after

    def __enter__(self) -> "_LineResponse":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def readline(self) -> bytes:
        if self._lines:
            line = self._lines.pop(0)
            return line.encode("utf-8") if isinstance(line, str) else line
        if self._fail_after:
            raise ConnectionResetError("peer reset mid-stream")
        return b""


def _frame(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


def _ollama(monkeypatch, lines, *, strict=True, fail_after=False) -> OllamaProvider:
    monkeypatch.setattr(
        "modelito.ollama.urlopen",
        lambda req, timeout=0: _LineResponse(lines, fail_after=fail_after),
    )
    return OllamaProvider(model="m", strict=strict)


def _compat(
    monkeypatch, lines, *, strict=True, fail_after=False
) -> OpenAICompatibleHTTPProvider:
    monkeypatch.setattr(
        "modelito.openai_compat.urlopen",
        lambda req, timeout=0: _LineResponse(lines, fail_after=fail_after),
    )
    return OpenAICompatibleHTTPProvider(
        base_url="http://example.test/v1", model="m", strict=strict
    )


RAW_FACTORIES = [_ollama, _compat]
PAYLOAD = {"messages": [{"role": "user", "content": "hello"}]}


# ---------------------------------------------------------------------------
# Raw stream termination and error events
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_strict_raw_stream_eof_without_done_raises(monkeypatch, factory):
    provider = factory(monkeypatch, [_frame(CHUNK)])
    events = []
    with pytest.raises(ModelitoBadResponseError, match=r"\[DONE\]"):
        for event in provider.raw_stream(PAYLOAD):
            events.append(event)
    assert events == [CHUNK]


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_strict_raw_stream_with_done_completes(monkeypatch, factory):
    provider = factory(monkeypatch, [_frame(CHUNK), "data: [DONE]\n\n"])
    assert list(provider.raw_stream(PAYLOAD)) == [CHUNK]


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_raw_stream_error_event_raises_provider_error(monkeypatch, factory):
    lines = [
        _frame(CHUNK),
        _frame({"error": {"message": "model not found", "type": "not_found"}}),
        "data: [DONE]\n\n",
    ]
    provider = factory(monkeypatch, lines)
    with pytest.raises(ModelitoProviderError, match="model not found"):
        list(provider.raw_stream(PAYLOAD))


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_raw_stream_sse_error_event_type_raises(monkeypatch, factory):
    lines = ["event: error\n", 'data: {"message": "overloaded"}\n', "\n"]
    provider = factory(monkeypatch, lines)
    with pytest.raises(ModelitoProviderError, match="overloaded"):
        list(provider.raw_stream(PAYLOAD))


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_strict_raw_stream_rejects_non_object_event(monkeypatch, factory):
    provider = factory(monkeypatch, ["data: [1, 2]\n\n", "data: [DONE]\n\n"])
    with pytest.raises(ModelitoBadResponseError):
        list(provider.raw_stream(PAYLOAD))


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_strict_raw_stream_rejects_invalid_utf8(monkeypatch, factory):
    provider = factory(
        monkeypatch, [b'data: {"x": "\xff"}\n', b"\n", b"data: [DONE]\n\n"]
    )
    with pytest.raises(ModelitoBadResponseError):
        list(provider.raw_stream(PAYLOAD))


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_non_strict_raw_stream_failure_after_events_is_not_padded(
    monkeypatch, factory
):
    provider = factory(monkeypatch, [_frame(CHUNK)], strict=False, fail_after=True)
    events = []
    with pytest.raises(ModelitoConnectionError):
        for event in provider.raw_stream(PAYLOAD):
            events.append(event)
    # Only the real chunk; no fabricated fallback completion after it.
    assert events == [CHUNK]


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_non_strict_raw_stream_failure_before_events_still_falls_back(
    monkeypatch, factory
):
    provider = factory(monkeypatch, [], strict=False, fail_after=True)
    events = list(provider.raw_stream(PAYLOAD))
    assert events[-1]["choices"][0]["finish_reason"] == "stop"


@pytest.mark.parametrize("factory", RAW_FACTORIES)
@pytest.mark.parametrize(
    "lines",
    [
        [_frame({"error": {"message": "model not found"}})],
        ["event: error\n", 'data: {"message": "model not found"}\n', "\n"],
    ],
)
def test_non_strict_raw_stream_first_error_is_not_a_fallback(
    monkeypatch, factory, lines
):
    provider = factory(monkeypatch, lines, strict=False)
    with pytest.raises(ModelitoProviderError, match="model not found"):
        list(provider.raw_stream(PAYLOAD))


# ---------------------------------------------------------------------------
# SSE parsing
# ---------------------------------------------------------------------------


def _parse(lines: Iterable[Any], strict: bool = True):
    response = _LineResponse(lines)
    return list(iter_sse_data(response.readline, strict=strict))


def test_sse_comments_and_metadata_fields_are_ignored():
    lines = [
        ": keep-alive\n",
        "id: 7\n",
        "retry: 1000\n",
        "event: message\n",
        'data: {"a": 1}\n',
        "\n",
    ]
    assert _parse(lines) == [("message", '{"a": 1}')]


def test_sse_multiline_data_is_joined_and_crlf_handled():
    lines = ['data: {"a":\r\n', "data: 1}\r\n", "\r\n"]
    assert _parse(lines) == [(None, '{"a":\n1}')]


def test_sse_without_blank_line_separators_still_splits_events():
    lines = ['data: {"a": 1}\n', 'data: {"b": 2}\n', "data: [DONE]\n"]
    assert [data for _, data in _parse(lines)] == ['{"a": 1}', '{"b": 2}', "[DONE]"]


def test_sse_bare_json_lines_are_accepted():
    assert _parse(['{"a": 1}\n', '{"b": 2}\n']) == [
        (None, '{"a": 1}'),
        (None, '{"b": 2}'),
    ]


@pytest.mark.parametrize("factory", RAW_FACTORIES)
def test_raw_stream_tolerates_sse_comments(monkeypatch, factory):
    lines = [": ping\n", "event: message\n", _frame(CHUNK), "data: [DONE]\n\n"]
    provider = factory(monkeypatch, lines)
    assert list(provider.raw_stream(PAYLOAD)) == [CHUNK]


# ---------------------------------------------------------------------------
# Raw completion validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [{"choices": "invalid"}, {"choices": []}, {"choices": ["text"]}, [1, 2]],
)
def test_strict_ollama_raw_complete_validates_choices(monkeypatch, body):
    monkeypatch.setattr("modelito.ollama.json_post", lambda *a, **k: body)
    with pytest.raises(ModelitoBadResponseError):
        OllamaProvider(model="m").raw_complete(PAYLOAD)


@pytest.mark.parametrize(
    "body",
    [{"choices": "invalid"}, {"choices": []}, {"choices": ["text"]}, [1, 2]],
)
def test_strict_compat_raw_complete_validates_choices(monkeypatch, body):
    monkeypatch.setattr(
        "modelito.openai_compat.urlopen",
        lambda req, timeout=0: _BodyResponse(json.dumps(body)),
    )
    provider = OpenAICompatibleHTTPProvider(
        base_url="http://example.test/v1", model="m", strict=True
    )
    with pytest.raises(ModelitoBadResponseError):
        provider.raw_complete(PAYLOAD)


class _BodyResponse:
    def __init__(self, body: str) -> None:
        self._body = body.encode("utf-8")

    def __enter__(self) -> "_BodyResponse":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def test_strict_compat_raw_complete_error_body_is_provider_error(monkeypatch):
    monkeypatch.setattr(
        "modelito.openai_compat.urlopen",
        lambda req, timeout=0: _BodyResponse('{"error": {"message": "boom"}}'),
    )
    provider = OpenAICompatibleHTTPProvider(
        base_url="http://example.test/v1", model="m", strict=True
    )
    with pytest.raises(ModelitoProviderError, match="boom"):
        provider.raw_complete(PAYLOAD)


def test_strict_ollama_raw_complete_classifies_connection_errors(monkeypatch):
    seen = {}

    def failing_json_post(url, payload, timeout, policy=None):
        seen["max_attempts"] = policy.max_attempts if policy else None
        try:
            raise URLError(ConnectionRefusedError(61, "Connection refused"))
        except URLError as exc:
            raise modelito_errors.ProviderError(str(exc)) from exc

    monkeypatch.setattr("modelito.ollama.json_post", failing_json_post)
    with pytest.raises(ModelitoConnectionError):
        OllamaProvider(model="m").raw_complete(PAYLOAD)
    # Strict completions are single-attempt: a retried POST can generate twice.
    assert seen["max_attempts"] == 1


def test_strict_ollama_raw_complete_against_closed_port_is_connection_error():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    provider = OllamaProvider(host="http://127.0.0.1", port=port, model="m")
    with pytest.raises(ModelitoConnectionError):
        provider.raw_complete(PAYLOAD)


# ---------------------------------------------------------------------------
# Native Ollama streaming
# ---------------------------------------------------------------------------


def _ndjson(*events: dict) -> List[str]:
    return [json.dumps(event) + "\n" for event in events]


def test_strict_native_stream_accepts_thinking_chunk_without_content(monkeypatch):
    lines = _ndjson(
        {"model": "m", "message": {"role": "assistant", "thinking": "hmm"}, "done": False},
        {"model": "m", "message": {"role": "assistant", "content": "ok"}, "done": False},
        {"model": "m", "message": {"role": "assistant", "content": ""}, "done": True},
    )
    provider = _ollama(monkeypatch, lines)
    assert list(provider.stream([{"role": "user", "content": "x"}])) == ["ok"]


def test_strict_native_generate_stream_accepts_thinking_chunk(monkeypatch):
    lines = _ndjson(
        {"model": "m", "thinking": "hmm", "done": False},
        {"model": "m", "response": "ok", "done": False},
        {"model": "m", "response": "", "done": True},
    )
    provider = _ollama(monkeypatch, lines)
    assert list(provider.stream([])) == ["ok"]


def test_strict_native_stream_still_rejects_chunk_without_any_channel(monkeypatch):
    lines = _ndjson({"model": "m", "message": {"role": "assistant"}, "done": False})
    provider = _ollama(monkeypatch, lines)
    with pytest.raises(ModelitoBadResponseError):
        list(provider.stream([{"role": "user", "content": "x"}]))


def test_non_strict_native_stream_failure_after_text_is_not_padded(monkeypatch):
    lines = _ndjson({"model": "m", "message": {"content": "partial"}, "done": False})
    provider = _ollama(monkeypatch, lines, strict=False, fail_after=True)
    chunks = []
    with pytest.warns(RuntimeWarning):
        with pytest.raises(ModelitoConnectionError):
            for chunk in provider.stream([{"role": "user", "content": "prompt"}]):
                chunks.append(chunk)
    assert chunks == ["partial"]


# ---------------------------------------------------------------------------
# Client structured output and attribute delegation
# ---------------------------------------------------------------------------


class _TextProvider:
    def __init__(self, text: Any) -> None:
        self.text = text

    def list_models(self) -> List[str]:
        return []

    def summarize(self, messages, settings=None):
        return self.text


@pytest.mark.parametrize("text", ["[]", '"text"', "42", "null"])
def test_chat_json_rejects_non_object_json(text):
    client = Client(provider=_TextProvider(text))
    with pytest.raises(ValueError, match="not an object"):
        client.chat_json([{"role": "user", "content": "x"}])


def test_chat_json_rejects_non_text_response():
    client = Client(provider=_TextProvider(None))
    with pytest.raises(ValueError):
        client.chat_json([{"role": "user", "content": "x"}])


def test_chat_json_accepts_object():
    client = Client(provider=_TextProvider('{"a": 1}'))
    assert client.chat_json([{"role": "user", "content": "x"}]) == {"a": 1}


def test_client_can_be_copied_without_recursion():
    client = Client(provider=MockProvider())
    clone = copy.copy(client)
    assert clone.provider is client.provider


def test_client_getattr_before_init_raises_attribute_error():
    bare = Client.__new__(Client)
    with pytest.raises(AttributeError):
        bare.anything  # noqa: B018


# ---------------------------------------------------------------------------
# OpenAI SDK provider
# ---------------------------------------------------------------------------


class _StreamManager:
    """Mimics openai>=1 ChatCompletionStreamManager: not iterable."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None


def _sdk_client(create, stream=None):
    completions = type("Completions", (), {})()
    completions.create = create
    if stream is not None:
        completions.stream = stream
    chat = type("Chat", (), {})()
    chat.completions = completions
    client = type("Client", (), {})()
    client.chat = chat
    return client


def test_openai_raw_stream_prefers_create_over_stream_manager():
    def create(**kwargs):
        assert kwargs["stream"] is True
        return iter([CHUNK])

    def stream(**kwargs):
        return _StreamManager()

    provider = OpenAIProvider(client=_sdk_client(create, stream), strict=True)
    assert list(provider.raw_stream(PAYLOAD)) == [CHUNK]


def test_openai_stream_prefers_create_over_stream_manager():
    def create(**kwargs):
        assert kwargs["stream"] is True
        return iter([CHUNK])

    provider = OpenAIProvider(
        client=_sdk_client(create, lambda **kw: _StreamManager()), strict=True
    )
    assert list(provider.stream([{"role": "user", "content": "x"}])) == ["hi"]


def test_openai_stream_failure_after_text_is_not_padded():
    def create(**kwargs):
        def gen():
            yield CHUNK
            raise RuntimeError("connection dropped")

        return gen()

    provider = OpenAIProvider(client=_sdk_client(create), strict=False)
    chunks = []
    with pytest.raises(ModelitoProviderError):
        for chunk in provider.stream([{"role": "user", "content": "prompt"}]):
            chunks.append(chunk)
    assert chunks == ["hi"]


def test_openai_strict_summarize_does_not_echo_prompt_on_error():
    def create(**kwargs):
        raise RuntimeError("auth failed")

    provider = OpenAIProvider(client=_sdk_client(create), strict=True)
    with pytest.raises(ModelitoProviderError, match="auth failed"):
        provider.summarize([{"role": "user", "content": "secret prompt"}])


def test_openai_strict_stream_does_not_echo_prompt_on_error():
    def create(**kwargs):
        raise RuntimeError("auth failed")

    provider = OpenAIProvider(client=_sdk_client(create), strict=True)
    with pytest.raises(ModelitoProviderError):
        list(provider.stream([{"role": "user", "content": "secret prompt"}]))


def test_openai_list_models_uses_modern_models_api():
    client = _sdk_client(lambda **kw: None)
    models_api = type("Models", (), {})()
    models_api.list = lambda: type(
        "Page", (), {"data": [type("M", (), {"id": "gpt-x"})()]}
    )()
    client.models = models_api
    assert OpenAIProvider(client=client).list_models() == ["gpt-x"]


def test_openai_summarize_uses_injected_client_without_sdk(monkeypatch):
    def create(**kwargs):
        return {"choices": [{"message": {"content": "real answer"}}]}

    provider = OpenAIProvider(client=_sdk_client(create))
    provider._openai = None  # simulate the openai package being absent
    assert provider.summarize([{"role": "user", "content": "q"}]) == "real answer"


# ---------------------------------------------------------------------------
# modelito-serve stream framing
# ---------------------------------------------------------------------------


def test_serve_stream_body_withholds_done_after_mid_stream_failure():
    from modelito.serve import _stream_response_body

    def events():
        yield CHUNK
        raise ModelitoBadResponseError("stream ended before [DONE]")

    body = list(_stream_response_body(events()))
    assert body[0].startswith("data: {")
    assert "data: [DONE]\n\n" not in body
    error = json.loads(body[-1][len("data: "):])
    assert "stream ended before [DONE]" in error["error"]["message"]


@pytest.mark.parametrize("consume_first", [False, True])
def test_serve_primed_stream_close_releases_upstream(consume_first):
    from modelito.serve import _prime_stream

    closed = []

    def events():
        try:
            yield CHUNK
            yield CHUNK
        finally:
            closed.append(True)

    upstream = events()
    primed = _prime_stream(upstream)
    try:
        if consume_first:
            assert next(primed) == CHUNK
        primed.close()
        primed.close()
        assert closed == [True]
        assert list(primed) == []
    finally:
        upstream.close()


def test_serve_body_close_releases_primed_upstream():
    from modelito.serve import _prime_stream, _stream_response_body

    closed = []

    def events():
        try:
            yield CHUNK
            yield CHUNK
        finally:
            closed.append(True)

    upstream = events()
    body = _stream_response_body(_prime_stream(upstream))
    try:
        assert next(body).startswith("data: {")
        body.close()
        assert closed == [True]
    finally:
        upstream.close()


@pytest.mark.parametrize("disconnect_at", ["http.response.start", "http.response.body"])
def test_serve_disconnect_closes_primed_upstream(disconnect_at):
    pytest.importorskip("fastapi")
    pytest.importorskip("uvicorn")
    from starlette.requests import ClientDisconnect

    from modelito.serve import ServeConfig, ServeRuntime, create_app

    closed = []

    def events():
        try:
            yield CHUNK
            yield CHUNK
        finally:
            closed.append(True)

    upstream = events()

    class RawProvider:
        def raw_stream(self, payload):
            return upstream

    class Request:
        async def json(self):
            return dict(PAYLOAD, stream=True)

    provider = RawProvider()
    runtime = ServeRuntime(
        config=ServeConfig(),
        client=Client(provider=MockProvider()),
        provider=provider,
        raw_provider=provider,
    )
    app = create_app(runtime)
    handler = next(
        route.endpoint for route in app.routes
        if getattr(route, "path", None) == "/v1/chat/completions"
    )

    async def run():
        response = await handler(Request())

        async def send(message):
            if message["type"] == disconnect_at:
                raise OSError("client disconnected")

        async def receive():
            return {"type": "http.disconnect"}

        with pytest.raises(ClientDisconnect):
            await response(
                {"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send
            )
        assert closed == [True]

    try:
        asyncio.run(run())
    finally:
        upstream.close()


def test_serve_cancellation_defers_close_until_upstream_read_finishes():
    pytest.importorskip("fastapi")
    pytest.importorskip("uvicorn")
    from modelito.serve import ServeConfig, ServeRuntime, create_app

    release_read = threading.Event()
    closed = threading.Event()

    async def run():
        loop = asyncio.get_running_loop()
        read_started = asyncio.Event()

        def events():
            try:
                yield CHUNK
                loop.call_soon_threadsafe(read_started.set)
                assert release_read.wait(3), "test did not release the upstream read"
                yield CHUNK
            finally:
                closed.set()

        upstream = events()

        class RawProvider:
            def raw_stream(self, payload):
                return upstream

        class Request:
            async def json(self):
                return dict(PAYLOAD, stream=True)

        provider = RawProvider()
        app = create_app(ServeRuntime(
            config=ServeConfig(),
            client=Client(provider=MockProvider()),
            provider=provider,
            raw_provider=provider,
        ))
        handler = next(
            route.endpoint for route in app.routes
            if getattr(route, "path", None) == "/v1/chat/completions"
        )
        response = await handler(Request())

        async def send(message):
            pass

        async def receive():
            await asyncio.Event().wait()

        task = asyncio.create_task(response(
            {"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send
        ))
        try:
            await asyncio.wait_for(read_started.wait(), timeout=3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            # Cancellation must return promptly without closing an executing
            # generator or waiting for its blocking provider read to finish.
            assert not closed.is_set()
            release_read.set()
            assert await asyncio.to_thread(closed.wait, 3)
        finally:
            release_read.set()
            if not task.done():
                task.cancel()

    asyncio.run(run())


def test_serve_post_routes_accept_json_body_with_real_fastapi():
    """POST handlers must receive the request, not demand a ``request`` query."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    pytest.importorskip("uvicorn")
    from fastapi.testclient import TestClient

    from modelito.serve import ServeConfig, ServeRuntime, create_app

    provider = MockProvider()
    runtime = ServeRuntime(
        config=ServeConfig(strict=False),
        client=Client(provider=provider),
        provider=provider,
        raw_provider=None,
    )
    client = TestClient(create_app(runtime))
    chat = client.post(
        "/v1/chat/completions",
        json={"model": "m", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert chat.status_code == 200, chat.text
    assert chat.json()["choices"][0]["message"]["role"] == "assistant"
    embeddings = client.post("/v1/embeddings", json={"model": "m", "input": "hi"})
    assert embeddings.status_code == 200, embeddings.text


def test_flatten_message_inputs_does_not_invent_none_text():
    from modelito.messages import flatten_message_inputs

    flat = flatten_message_inputs(
        [
            {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
            {"role": "user", "content": [{"type": "text", "text": "a"}, "b"]},
        ]
    )
    assert flat == [
        {"role": "assistant", "content": ""},
        {"role": "user", "content": "ab"},
    ]


def test_flatten_message_inputs_accepts_non_dict_mappings():
    from types import MappingProxyType

    from modelito.messages import flatten_message_inputs

    flat = flatten_message_inputs([MappingProxyType({"role": "user", "content": "x"})])
    assert flat == [{"role": "user", "content": "x"}]


def test_mock_provider_accepts_protocol_message_inputs():
    from modelito.messages import Message

    out = MockProvider().summarize(
        [Message(role="user", content="a"), "b", {"role": "user", "content": "c"}]
    )
    assert out == "[MOCK] a b c"


def test_connector_preserves_typed_provider_errors():
    from modelito.connector import OllamaConnector as Connector
    from modelito.exceptions import ModelitoTimeoutError
    from modelito.messages import Message

    class SlowProvider:
        def summarize(self, messages, settings=None):
            raise ModelitoTimeoutError("too slow")

    connector = Connector(provider=SlowProvider())
    with pytest.raises(ModelitoTimeoutError):
        connector.send_sync("c", [Message(role="user", content="hi")])

    async def run():
        await connector.acomplete("c", [Message(role="user", content="hi")])

    with pytest.raises(ModelitoTimeoutError):
        asyncio.run(run())


def test_connector_acomplete_records_generator_messages_in_history():
    from modelito.connector import OllamaConnector as Connector
    from modelito.messages import Message

    connector = Connector(provider=MockProvider())
    gen = (m for m in [Message(role="user", content="hello")])
    asyncio.run(connector.acomplete("c", gen))
    roles = [m.role for m in connector.get_history("c")]
    assert roles == ["user", "assistant"]
