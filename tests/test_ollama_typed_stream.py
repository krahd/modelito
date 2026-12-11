"""Native typed chat/generate parity, terminal validation and stream cleanup."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import traceback

import pytest

from modelito import (
    AnswerDelta,
    ChatFinished,
    ChatOptions,
    Client,
    Message,
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoProviderError,
    ModelitoTimeoutError,
    ModelitoUnsupportedCapabilityError,
    ReasoningDelta,
    get_provider_capabilities,
)
from modelito.ollama import OllamaProvider, OllamaStreamLimits


def frame(*, generate=False, answer=None, thinking=None, done=False, **metadata):
    result = {"model": "qwen3:latest", "done": done, **metadata}
    carrier = result if generate else {}
    if answer is not None:
        carrier["response" if generate else "content"] = answer
    if thinking is not None:
        carrier["thinking"] = thinking
    if not generate and carrier:
        result["message"] = carrier
    return result


def wire_line(value):
    if isinstance(value, bytes):
        return value
    return json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n"


@pytest.fixture
def native_stream(monkeypatch):
    state = {"frames": [], "calls": [], "closed": False, "reads": 0}

    class Transport:
        length = None

        def __init__(self):
            self.lines = iter(wire_line(item) for item in state["frames"])

        def readline(self, limit=-1):
            state["reads"] += 1
            return next(self.lines, b"")

    @contextmanager
    def opened(request, timeout, **kwargs):
        assert kwargs["follow_redirects"] is False
        assert kwargs["cancellation"].cancelled is False
        state["calls"].append((request.full_url, json.loads(request.data), timeout))
        try:
            yield Transport()
        finally:
            state["closed"] = True

    monkeypatch.setattr("modelito.ollama.urlopen", opened)
    return state


def stream(*, generate=False, settings=None, options=None, provider=None):
    client = Client(provider or OllamaProvider(model="qwen3"))
    return client.stream_events(
        [] if generate else [Message("user", " exact\n")],
        settings=settings,
        options=options,
    )


@pytest.mark.parametrize("generate", [False, True])
@pytest.mark.parametrize("capture_reasoning", [False, True])
@pytest.mark.parametrize("capture_raw", [False, True])
def test_sync_stream_parity_from_same_native_fixture(
    native_stream,
    monkeypatch,
    generate,
    capture_reasoning,
    capture_raw,
):
    frames = [
        frame(generate=generate, thinking="考"),
        frame(generate=generate, answer=" M", thinking="慮"),
        frame(generate=generate),
        frame(
            generate=generate,
            answer="\n",
            done=True,
            done_reason="stop",
            prompt_eval_count=7,
            eval_count=11,
        ),
    ]
    native_stream["frames"] = [b"\n", frames[0], b" \n", *frames[1:]]
    options = ChatOptions(capture_reasoning=capture_reasoning, capture_raw=capture_raw)
    settings = {"prompt": " native prompt\n"} if generate else {}
    events = stream(generate=generate, settings=settings, options=options)
    assert native_stream["calls"] == []
    observed = []
    with events:
        for event in events:
            observed.append(event)
            if isinstance(event, ChatFinished):
                assert native_stream["closed"] is True
    result = observed[-1].response
    assert events.response is result and events.closed
    assert [item.sequence for item in observed] == list(range(len(observed)))
    assert (
        "".join(item.text for item in observed if isinstance(item, AnswerDelta))
        == " M\n"
    )
    assert "".join(
        item.text for item in observed if isinstance(item, ReasoningDelta)
    ) == ("考慮" if capture_reasoning else "")
    assert result.text == " M\n"
    assert result.reasoning_text == ("考慮" if capture_reasoning else None)
    assert result.reasoning_status == (
        "available" if capture_reasoning else "not_requested"
    )
    assert (result.tokens_in, result.tokens_out, result.reasoning_tokens) == (
        7,
        11,
        None,
    )
    assert result.raw == (frames if capture_raw else None)
    assert len(native_stream["calls"]) == 1
    path, payload, _timeout = native_stream["calls"][0]
    assert path.endswith("/api/generate" if generate else "/api/chat")
    assert payload["stream"] is True and "think" not in payload
    if generate:
        assert payload["prompt"] == " native prompt\n" and "messages" not in payload
    else:
        assert payload["messages"] == [{"role": "user", "content": " exact\n"}]

    complete = frame(
        generate=generate,
        answer=" M\n",
        thinking="考慮",
        done=True,
        done_reason="stop",
        prompt_eval_count=7,
        eval_count=11,
    )
    sync_calls = []

    def post(url, payload, **kwargs):
        sync_calls.append((url, payload, kwargs))
        return deepcopy(complete)

    monkeypatch.setattr("modelito.ollama.json_post", post)
    synchronous = Client("ollama", model="qwen3").chat(
        [] if generate else [Message("user", " exact\n")],
        settings,
        options=options,
    )
    assert len(sync_calls) == 1 and sync_calls[0][1]["stream"] is False
    assert replace(synchronous, raw=result.raw) == result
    assert result.api_family == ("ollama-generate" if generate else "ollama-chat")
    assert result.adapter_version == (
        "ollama-native-generate-v1" if generate else "ollama-native-chat-v1"
    )


@pytest.mark.parametrize("generate", [False, True])
def test_terminal_metadata_only_chunk_keeps_prior_text_and_late_usage(
    native_stream, generate
):
    native_stream["frames"] = [
        frame(generate=generate, answer="M"),
        frame(generate=generate, done=True, done_reason="stop", eval_count=0),
    ]
    events = list(stream(generate=generate))
    assert events[-1].response.text == "M"
    assert events[-1].response.tokens_out == 0 and events[-1].response.tokens_in is None


@pytest.mark.parametrize(
    "reason,answer,status",
    [
        ("length", "M", "incomplete"),
        ("stop", "", "no_answer"),
        (None, "M", "unknown"),
        ("new", "M", "unknown"),
        ("load", "", "unknown"),
    ],
)
@pytest.mark.parametrize("generate", [False, True])
def test_terminal_outcomes_are_not_promoted_by_text(
    native_stream, reason, answer, status, generate
):
    native_stream["frames"] = [
        frame(
            generate=generate,
            answer=answer,
            thinking="B",
            done=True,
            done_reason=reason,
        )
    ]
    result = list(
        stream(generate=generate, options=ChatOptions(capture_reasoning=True))
    )[-1].response
    assert (
        result.text == answer
        and result.status == status
        and result.reasoning_text == "B"
    )


@pytest.mark.parametrize(
    "reason,status", [("stop", "tool_call"), ("length", "incomplete")]
)
def test_tool_request_in_an_earlier_chunk_remains_non_executable(
    native_stream, reason, status
):
    first = frame(answer="M")
    first["message"]["tool_calls"] = [{"function": {"name": "move", "arguments": {}}}]
    native_stream["frames"] = [first, frame(done=True, done_reason=reason)]
    assert list(stream())[-1].response.status == status


def test_identical_native_fragments_are_deltas_not_deduplicated_snapshots(
    native_stream,
):
    native_stream["frames"] = [
        frame(answer="M"),
        frame(answer="M"),
        frame(done=True, done_reason="stop"),
    ]
    assert list(stream())[-1].response.text == "MM"


@pytest.mark.parametrize(
    "broken",
    [
        b"not JSON private-sentinel\n",
        b'data: {"done":true}\n',
        b"\xff\n",
        b'{"model":"qwen3","done":false,"done":true}\n',
        b'{"model":"qwen3","done":true,"message":{"content":NaN}}\n',
        b'{"model":"qwen3","done":true,"unknown":1e999}\n',
        [],
        {"error": "private-sentinel"},
        {"model": "different", "done": False, "message": {"content": "B"}},
        {"model": "qwen3", "done": 1, "message": {"content": "B"}},
        {"model": "qwen3", "message": {"content": "B"}},
        frame(answer="B", done_reason="stop"),
        {"model": "qwen3", "done": True, "message": None},
        {"model": "qwen3", "done": True, "message": {"content": 4}},
        {"model": "qwen3", "done": True, "message": {"thinking": None}},
        {"model": "qwen3", "done": True, "message": {"role": "user", "content": "B"}},
        {"model": "qwen3", "done": True, "message": {"tool_calls": None}},
        {"model": "qwen3", "done": True, "message": {"images": ["private-sentinel"]}},
        frame(done=True, done_reason=[]),
        frame(done=True, eval_count=True),
        frame(done=True, prompt_eval_count=-1),
        frame(done=True, choices=[{}, {}]),
        frame(done=True, response="from another API"),
    ],
)
def test_malformed_late_event_fails_without_finished_and_closes(native_stream, broken):
    native_stream["frames"] = [frame(answer="M"), broken]
    events = stream()
    assert next(events) == AnswerDelta(0, "M")
    with pytest.raises((ModelitoBadResponseError, ModelitoProviderError)) as caught:
        list(events)
    assert "private-sentinel" not in "".join(traceback.format_exception(caught.value))
    assert native_stream["closed"] and events.closed and events.response is None
    assert len(native_stream["calls"]) == 1


def test_premature_eof_does_not_return_an_incomplete_success(native_stream):
    native_stream["frames"] = [frame(answer="M")]
    events = stream()
    assert next(events).text == "M"
    with pytest.raises(ModelitoBadResponseError, match="before done"):
        next(events)
    assert events.response is None and native_stream["closed"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("tool_calls", [{"function": {"name": "move", "arguments": {}}}]),
        ("images", ["unsupported-image"]),
    ],
)
def test_misplaced_native_chat_channels_cannot_become_executable_answers(
    native_stream,
    monkeypatch,
    field,
    value,
):
    native = frame(answer="M", done=True, done_reason="stop")
    native[field] = value
    native_stream["frames"] = [native]
    with pytest.raises(ModelitoBadResponseError):
        list(stream())
    monkeypatch.setattr(
        "modelito.ollama.json_post", lambda *args, **kwargs: deepcopy(native)
    )
    with pytest.raises(ModelitoBadResponseError):
        Client("ollama", model="qwen3").chat(["M"], options=ChatOptions())


def test_closing_after_terminal_text_but_before_finished_has_no_result(native_stream):
    native_stream["frames"] = [frame(answer="M", done=True, done_reason="stop")]
    with stream() as events:
        assert next(events).text == "M"
    assert events.response is None and native_stream["closed"]


@pytest.mark.parametrize(
    "generate,settings",
    [
        (False, {"prompt": "cannot flatten history"}),
        (False, {"system": "cannot replace roles"}),
        (False, {"stream": False}),
        (False, {"stream": 1}),
        (True, {"images": []}),
        (True, {"prompt": None}),
        (True, {"system": 3}),
        (True, {"suffix": []}),
        (True, {"raw": "false"}),
        (True, {"tools": []}),
        (True, {"context": [1, 2]}),
    ],
)
def test_route_specific_settings_fail_before_start(native_stream, generate, settings):
    with pytest.raises(ModelitoConfigurationError):
        stream(generate=generate, settings=settings)
    assert native_stream["calls"] == []


def test_continuation_remains_unsupported_before_stream_start(native_stream):
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        stream(options=ChatOptions(capture_continuation=True))
    assert native_stream["calls"] == []


def test_empty_history_generate_uses_empty_prompt_and_preserves_text_settings(
    native_stream,
):
    native_stream["frames"] = [frame(generate=True, done=True, done_reason="load")]
    result = list(
        stream(
            generate=True,
            settings={
                "system": " sys\n",
                "suffix": " fin ",
                "raw": True,
                "max_tokens": 8,
            },
        )
    )[-1].response
    assert result.status == "unknown" and result.text == ""
    assert native_stream["calls"][0][1] == {
        "model": "qwen3",
        "stream": True,
        "prompt": "",
        "system": " sys\n",
        "suffix": " fin ",
        "raw": True,
        "options": {"num_predict": 8},
    }
    assert get_provider_capabilities("ollama") == frozenset(
        {
            "typed_chat",
            "typed_generate",
            "typed_stream",
        }
    )


def test_request_endpoint_model_settings_and_one_shot_input_are_frozen(native_stream):
    native_stream["frames"] = [frame(answer="M", done=True, done_reason="stop")]
    provider = OllamaProvider(model="qwen3", host="http://example.test", port=1234)
    settings = {"options": {"seed": 7}}
    consumed = []

    def messages():
        consumed.append(True)
        yield Message("user", " exact\n")

    events = Client(provider).stream_events(messages(), settings)
    provider.model, provider.host, provider.port = (
        "different",
        "http://wrong.test",
        4321,
    )
    settings["options"]["seed"] = 8
    result = list(events)[-1].response
    assert consumed == [True]
    assert native_stream["calls"][0][0] == "http://example.test:1234/api/chat"
    assert native_stream["calls"][0][1]["options"] == {"seed": 7}
    assert result.requested_model == "qwen3"


@pytest.mark.parametrize("generate", [False, True])
def test_empty_explicit_url_port_is_not_replaced_by_a_default(native_stream, generate):
    provider = OllamaProvider(model="qwen3", host="http://runtime.example:/proxy")
    with pytest.raises(ModelitoConfigurationError):
        stream(generate=generate, provider=provider)
    assert native_stream["calls"] == []


@pytest.fixture
def wire_stream():
    state = {
        "requests": [],
        "chunks": [],
        "delay": 0.0,
        "before_headers": False,
        "release": threading.Event(),
        "started": threading.Event(),
        "written": threading.Event(),
        "status": 200,
        "location": None,
        "show": {},
        "stall_show": False,
        "framing": None,
        "extra_headers": [],
    }

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append((self.path, payload))
            state["started"].set()
            if state["before_headers"] or (
                self.path == "/api/show" and state["stall_show"]
            ):
                state["release"].wait(2)
            if self.path == "/api/show":
                chunks = [json.dumps(state["show"]).encode()]
            else:
                chunks = state["chunks"]
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Connection", "close")
            if state["location"]:
                self.send_header("Location", state["location"])
            framing = state["framing"]
            if framing in {"fixed", "short"}:
                self.send_header("Content-Length", str(sum(map(len, chunks)) + (100 if framing == "short" else 0)))
            elif framing in {"chunked", "unterminated", "missing-trailer", "bad-separator", "bad-size"}:
                self.send_header("Transfer-Encoding", "chunked")
            for name, value in state["extra_headers"]:
                self.send_header(name, value)
            self.end_headers()
            try:
                for chunk in chunks:
                    if framing in {"chunked", "unterminated", "missing-trailer", "bad-separator", "bad-size"}:
                        separator = b"XX" if framing == "bad-separator" else b"\r\n"
                        chunk = f"{len(chunk):x}\r\n".encode() + chunk + separator
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    state["written"].set()
                    if state["delay"]:
                        time.sleep(state["delay"])
                if framing in {"chunked", "missing-trailer", "bad-separator", "bad-size"}:
                    endings = {
                        "chunked": b"0\r\n\r\n", "missing-trailer": b"0\r\n",
                        "bad-separator": b"0\r\n\r\n", "bad-size": b"+0\r\n\r\n",
                    }
                    self.wfile.write(endings[framing])
                    self.wfile.flush()
                if framing is None and not self.path.endswith("/api/show"):
                    state["release"].wait(2)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01))
    worker.start()
    yield server.server_port, state
    state["release"].set()
    server.shutdown()
    server.server_close()
    worker.join(timeout=2)
    assert not worker.is_alive()


def connected_stream(port, *, timeout=1, settings=None, generate=False):
    if generate:
        settings = {"prompt": "M", **(settings or {})}
    return Client(
        "ollama", model="qwen3", host="http://127.0.0.1", port=port, timeout=timeout
    ).stream_events([] if generate else ["M"], settings=settings)


def test_split_utf8_ndjson_and_final_payload_use_real_transport_once(wire_stream):
    port, state = wire_stream
    body = wire_line(frame(answer="á不")) + wire_line(
        frame(answer="動\n", done=True, done_reason="stop", eval_count=3)
    )
    state["chunks"] = [bytes([byte]) for byte in body]
    state["framing"] = "fixed"
    events = list(connected_stream(port))
    assert events[-1].response.text == "á不動\n"
    assert events[-1].response.tokens_out == 3 and len(state["requests"]) == 1


@pytest.mark.parametrize("before_headers", [False, True])
def test_close_interrupts_an_active_read_or_connection_without_finished(
    wire_stream, before_headers
):
    port, state = wire_stream
    state["before_headers"] = before_headers
    state["chunks"] = [b'{"model":"qwen3","message":']
    events = connected_stream(port)
    received, failures = [], []

    def consume():
        try:
            received.extend(events)
        except Exception as exc:
            failures.append(exc)

    reader = threading.Thread(target=consume)
    reader.start()
    assert state["started"].wait(1)
    if not before_headers:
        assert state["written"].wait(1)
    started = time.monotonic()
    events.close()
    assert time.monotonic() - started < 0.2
    reader.join(timeout=0.5)
    assert not reader.is_alive() and failures == [] and received == []
    assert events.response is None and events.server_cancellation == "unknown"
    assert len(state["requests"]) == 1


def test_close_interrupts_thinking_inspection_before_generation(wire_stream):
    port, state = wire_stream
    state["stall_show"] = True
    events = connected_stream(port, settings={"think": True})
    result = []
    reader = threading.Thread(target=lambda: result.extend(events))
    reader.start()
    assert state["started"].wait(1)
    events.close()
    reader.join(timeout=0.5)
    assert not reader.is_alive() and result == []
    assert [path for path, _payload in state["requests"]] == ["/api/show"]


def test_total_deadline_bounds_a_trickling_partial_line(wire_stream):
    port, state = wire_stream
    state["chunks"] = [b" "] * 50
    state["delay"] = 0.01
    events = connected_stream(port, timeout=0.05)
    started = time.monotonic()
    with pytest.raises(ModelitoTimeoutError):
        next(events)
    assert time.monotonic() - started < 0.4
    assert events.closed and events.response is None and len(state["requests"]) == 1


def test_consumer_pause_is_inside_total_deadline(wire_stream):
    port, state = wire_stream
    state["chunks"] = [
        wire_line(frame(answer="M")),
        wire_line(frame(done=True, done_reason="stop")),
    ]
    events = connected_stream(port, timeout=0.04)
    assert next(events).text == "M"
    time.sleep(0.06)
    with pytest.raises(ModelitoTimeoutError):
        next(events)
    assert events.response is None and events.closed


def test_context_exit_after_delta_closes_promptly_while_server_is_stalled(wire_stream):
    port, state = wire_stream
    state["chunks"] = [wire_line(frame(answer="M"))]
    started = time.monotonic()
    with connected_stream(port) as events:
        assert next(events).text == "M"
    assert time.monotonic() - started < 0.3
    assert events.response is None and len(state["requests"]) == 1


def test_native_redirect_is_not_followed(wire_stream):
    port, state = wire_stream
    state.update(status=307, location=f"http://127.0.0.1:{port}/redirected")
    events = connected_stream(port)
    with pytest.raises(ModelitoProviderError):
        next(events)
    assert [path for path, _payload in state["requests"]] == ["/api/chat"]
    assert events.response is None and events.closed


@pytest.mark.parametrize("generate", [False, True])
@pytest.mark.parametrize("framing", ["close", "fixed", "chunked", "short", "unterminated", "missing-trailer", "bad-separator", "bad-size"])
@pytest.mark.parametrize("trailing", [b"", b" \r\n", b'{"error":"private-sentinel"}\n'])
def test_terminal_requires_complete_http_body(wire_stream, monkeypatch, framing, trailing, generate):
    monkeypatch.setattr("modelito._http_deadline._PROXIES", {})
    port, state = wire_stream
    terminal = wire_line(frame(generate=generate, answer="M", done=True, done_reason="stop"))
    chunks = [terminal, trailing] if trailing else [terminal.rstrip(b"\n")]
    state.update(framing=framing, chunks=chunks)
    events = connected_stream(port, generate=generate)
    if framing in {"close", "fixed", "chunked"} and not trailing.strip():
        assert next(events) == AnswerDelta(0, "M")
        assert next(events).response.text == "M"
    else:
        observed = []
        with pytest.raises((ModelitoBadResponseError, ModelitoProviderError)) as failure:
            observed.extend(events)
        # A record without a newline can encounter the framing failure
        # before parsing. Provisional answer delivery is not required on
        # invalid transport, but a finished event must never escape.
        assert observed == [AnswerDelta(0, "M")] or (not trailing and observed == [])
        assert "private-sentinel" not in str(failure.value)
        assert events.response is None and events.closed
    assert [path for path, _payload in state["requests"]] == ["/api/generate" if generate else "/api/chat"]


@pytest.mark.parametrize("generate", [False, True])
def test_post_terminal_stall_times_out_without_finished(wire_stream, generate):
    port, state = wire_stream
    state["chunks"] = [wire_line(frame(generate=generate, answer="M", done=True, done_reason="stop"))]
    events = connected_stream(port, timeout=0.3, generate=generate)
    assert next(events) == AnswerDelta(0, "M")
    with pytest.raises(ModelitoTimeoutError):
        next(events)
    assert events.response is None and events.closed and [path for path, _payload in state["requests"]] == ["/api/generate" if generate else "/api/chat"]


@pytest.mark.parametrize("generate", [False, True])
def test_cancel_while_waiting_for_terminal_http_completion(wire_stream, generate):
    port, state = wire_stream
    state["chunks"] = [wire_line(frame(generate=generate, answer="M", done=True, done_reason="stop"))]
    events = connected_stream(port, generate=generate)
    assert next(events) == AnswerDelta(0, "M")
    received = []
    reader = threading.Thread(target=lambda: received.extend(events))
    reader.start()
    events.close()
    reader.join(0.5)
    assert not reader.is_alive() and received == []
    assert events.response is None and events.closed and [path for path, _payload in state["requests"]] == ["/api/generate" if generate else "/api/chat"]


@pytest.mark.parametrize("generate", [False, True])
@pytest.mark.parametrize("kind", [
    "invalid-length", "signed-length", "duplicate-length", "mixed", "unknown-transfer",
    "malformed-length-name", "hidden-length", "hidden-duplicate-length",
])
def test_terminal_rejects_invalid_framing_headers(wire_stream, monkeypatch, kind, generate):
    monkeypatch.setattr("modelito._http_deadline._PROXIES", {})
    port, state = wire_stream
    body = wire_line(frame(generate=generate, answer="M", done=True, done_reason="stop"))
    framing, headers = {
        "invalid-length": ("close", [("Content-Length", "invalid")]),
        "signed-length": ("close", [("Content-Length", f"+{len(body)}")]),
        "duplicate-length": ("fixed", [("Content-Length", str(len(body) + 100))]),
        "mixed": ("chunked", [("Content-Length", str(len(body) + 100))]),
        "unknown-transfer": ("close", [("Transfer-Encoding", "unknown")]),
        "malformed-length-name": ("close", [("Content-Length ", str(len(body) + 100))]),
        "hidden-length": ("close", [("Broken header", "invalid"), ("Content-Length", str(len(body) + 100))]),
        "hidden-duplicate-length": ("fixed", [("Broken header", "invalid"), ("Content-Length", str(len(body) + 100))]),
    }[kind]
    state.update(framing=framing, chunks=[body], extra_headers=headers)
    events = connected_stream(port, generate=generate)
    with pytest.raises((ModelitoBadResponseError, ModelitoProviderError)):
        next(events)
    assert events.response is None and events.closed and [path for path, _payload in state["requests"]] == ["/api/generate" if generate else "/api/chat"]


def bounded_frame(*, answer="", thinking="", done=False, **metadata):
    result = frame(answer=answer, thinking=thinking, done=done, **metadata)
    result["message"]["role"] = "assistant"
    return result


def bounded_stream(port, *, limits=None, settings=None, options=None, timeout=1):
    if limits is None:
        limits = OllamaStreamLimits(4096, 2048, 10, 100, 8)
    return OllamaProvider(
        host="http://127.0.0.1", port=port, model="qwen3:latest", timeout=timeout
    ).stream_typed(
        ["exact"], {"num_predict": 8, "keep_alive": 0, **(settings or {})},
        options=options or ChatOptions(capture_reasoning=True), limits=limits,
    )


def test_bounded_native_stream_uses_existing_direct_transport(wire_stream, monkeypatch):
    from modelito import _http_deadline

    port, state = wire_stream
    # This proxy is not contacted by either the show or chat request.
    monkeypatch.setattr(_http_deadline, "_PROXIES", {"http": "http://127.0.0.1:1"})
    state.update(framing="chunked", show={"details": {}}, chunks=[
        wire_line(bounded_frame(answer="M", thinking="考")),
        wire_line(bounded_frame(answer="\n", done=True, done_reason="stop",
                                eval_count=2, prompt_eval_count=5, total_duration=42)),
    ])
    events = list(bounded_stream(port, settings={"think": True}))
    result = events[-1].response
    assert (result.text, result.reasoning_text, result.tokens_out) == ("M\n", "考", 2)
    assert result.provider_metadata["native_terminal_metrics"] == {
        "eval_count": 2, "prompt_eval_count": 5, "total_duration": 42,
    }
    assert [path for path, _ in state["requests"]] == ["/api/show", "/api/chat"]
    assert state["requests"][-1][1]["options"]["num_predict"] == 8


@pytest.mark.parametrize("kind", [
    "record", "body", "count", "text", "hidden-reasoning", "model", "remote",
    "role", "tools", "missing-tokens", "tokens", "reason", "torn", "tail",
])
def test_bounded_stream_never_finishes_outside_limits(wire_stream, kind):
    port, state = wire_stream
    limits = OllamaStreamLimits(4096, 2048, 10, 100, 8)
    first = bounded_frame(answer="M")
    terminal = bounded_frame(done=True, done_reason="stop", eval_count=1)
    options = ChatOptions(capture_reasoning=True)
    if kind == "record":
        limits = replace(limits, max_event_bytes=50)
    elif kind == "body":
        n = len(wire_line(first)) + len(wire_line(terminal)) - 1
        limits = replace(limits, max_wire_bytes=n, max_event_bytes=n)
    elif kind == "count":
        limits = replace(limits, max_events=1)
    elif kind == "text":
        first["message"]["content"] = "x" * 101
    elif kind == "hidden-reasoning":
        options = ChatOptions()
        first["message"]["thinking"] = "考" * 34
    elif kind == "model":
        terminal["model"] = "qwen3"
    elif kind == "remote":
        first["remote_host"] = "https://example.invalid"
    elif kind == "role":
        first["message"].pop("role")
    elif kind == "tools":
        first["message"]["tool_calls"] = [{"function": {"name": "unreviewed"}}]
    elif kind == "missing-tokens":
        terminal.pop("eval_count")
    elif kind == "tokens":
        terminal["eval_count"] = 9
    elif kind == "reason":
        terminal["done_reason"] = "load"
    chunks = [wire_line(first), wire_line(terminal)]
    if kind == "torn":
        chunks[-1] = chunks[-1].rstrip(b"\n")
    elif kind == "tail":
        chunks.append(b"\n")
    state.update(framing="fixed", chunks=chunks)
    events = bounded_stream(port, limits=limits, options=options)
    with pytest.raises((ModelitoBadResponseError, ModelitoProviderError)):
        list(events)
    assert events.closed and events.response is None
    assert len(state["requests"]) == 1


def test_bounded_thinking_inspection_refuses_oversized_response_before_chat(wire_stream):
    port, state = wire_stream
    state.update(framing="fixed", show={"details": {"padding": "x" * 5000}})
    events = bounded_stream(port, settings={"think": False})
    with pytest.raises((ModelitoBadResponseError, ModelitoProviderError)):
        list(events)
    assert events.closed and events.response is None
    assert [path for path, _ in state["requests"]] == ["/api/show"]


def test_bounded_stream_requires_explicit_token_limit_and_valid_profile(wire_stream):
    port, state = wire_stream
    with pytest.raises(ModelitoConfigurationError):
        OllamaStreamLimits(4096, 2048, True, 100, 8)
    with pytest.raises(ModelitoConfigurationError):
        bounded_stream(port, settings={"num_predict": 9})
    assert state["requests"] == []
