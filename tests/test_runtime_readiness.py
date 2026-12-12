"""Read-only protocol inspection and explicit, bounded native preparation."""

from contextlib import contextmanager
from dataclasses import FrozenInstanceError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import traceback
from types import SimpleNamespace
from urllib.error import URLError

import pytest

from modelito import runtime
from modelito.runtime import (
    CancellationToken,
    DeletedModel,
    RunningModel,
    RuntimeCancelledError,
    RuntimeDownloadError,
    RuntimeManager,
    RuntimeOperationError,
    UnloadedModel,
)


@pytest.fixture(autouse=True)
def isolated_native_operations(monkeypatch):
    monkeypatch.setattr("modelito._http_deadline._PROXIES", {})
    for name in (
        "get_ollama_binary",
        "ollama_installed",
        "run_ollama_command",
        "download_model",
        "start_detached_ollama_serve",
    ):
        monkeypatch.setattr(
            f"modelito.ollama_service.{name}",
            lambda *a, **kw: pytest.fail(
                "Implicit CLI, lifecycle or download operation"
            ),
        )


def _send(handler, value, *, status=200, location=None):
    body = value if isinstance(value, bytes) else json.dumps(value).encode()
    handler.send_response(status)
    handler.send_header("Content-Length", str(len(body)))
    if location:
        handler.send_header("Location", location)
    handler.end_headers()
    try:
        handler.wfile.write(body)
        handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError):
        pass


def _stall(handler, peer, *, headers=True):
    if headers:
        handler.send_response(200)
        handler.end_headers()
        handler.wfile.write(b'{"private-unfinished":')
        handler.wfile.flush()
    peer.blocked.set()
    handler.connection.settimeout(2)
    try:
        if handler.connection.recv(1) == b"":
            peer.disconnected.set()
    except (ConnectionResetError, ConnectionAbortedError):
        peer.disconnected.set()
    except TimeoutError:
        pass


@contextmanager
def _server(**responses):
    defaults = {
        "version": {"version": "0.12.6"},
        "tags": {"models": [{"name": "tiny:latest", "digest": "manifest", "size": 10}]},
        "generate": {
            "model": "tiny:latest",
            "done": True,
            "done_reason": "load",
            "response": "",
        },
        "pull": b'{"status":"success"}\n',
    }
    defaults.update(responses)
    peer = SimpleNamespace(
        requests=[], blocked=threading.Event(), disconnected=threading.Event()
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def handle_call(self, method):
            payload = None
            if method in {"POST", "DELETE"}:
                payload = json.loads(
                    self.rfile.read(int(self.headers.get("Content-Length", "0")))
                )
            peer.requests.append((method, self.path, payload))
            selected = self.path.rsplit("/", 1)[-1]
            if selected not in defaults:
                _send(self, {}, status=404)
                return
            value = defaults[selected]
            if callable(value):
                value(self, peer)
            else:
                _send(self, value)

        def do_GET(self):
            self.handle_call("GET")

        def do_POST(self):
            self.handle_call("POST")

        def do_DELETE(self):
            self.handle_call("DELETE")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(
        target=lambda: server.serve_forever(poll_interval=0.01), daemon=True
    )
    worker.start()
    peer.endpoint = f"http://127.0.0.1:{server.server_port}"
    try:
        yield peer
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
        assert not worker.is_alive()


def _manager(peer, **kwargs):
    return RuntimeManager(
        endpoint=peer.endpoint, application_id="readiness-test", **kwargs
    )


def test_inspection_verifies_protocol_without_cli_inventory_or_mutation(tmp_path):
    with _server() as peer:
        state_dir = tmp_path / "not-created"
        manager = _manager(peer, state_dir=state_dir)
        assert peer.requests == []
        result = manager.inspect()
        assert result.reachable is True and result.verified_runtime is True
        assert result.version == "0.12.6" and result.failure is None
        assert result.model is None and result.model_present is None
        assert result.installed_model is None and result.model_ready is None
        assert result.installed is None and result.ownership == "unknown"
        assert (
            result.endpoint == peer.endpoint
            and result.application_id == "readiness-test"
        )
        assert peer.requests == [("GET", "/api/version", None)]
        assert not state_dir.exists()
        with pytest.raises(FrozenInstanceError):
            result.model_ready = True


def test_model_presence_is_read_only_and_does_not_establish_readiness():
    with _server() as peer:
        result = _manager(peer).inspect("tiny")
        assert result.model == "tiny" and result.model_present is True
        assert result.model_ready is None and result.failure is None
        assert result.installed_model.name == "tiny:latest"
        assert result.installed_model.digest == "manifest"
        assert [path for _, path, _ in peer.requests] == ["/api/version", "/api/tags"]
        assert all(method == "GET" for method, _, _ in peer.requests)


@pytest.mark.parametrize(
    "models,code,present",
    [
        ([], "model_missing", False),
        ([{"name": "other"}], "model_missing", False),
        ([{"name": "tiny"}, {"name": "tiny:latest"}], "model_ambiguous", True),
    ],
)
def test_missing_or_ambiguous_inventory_never_warms(models, code, present):
    with _server(tags={"models": models}) as peer:
        manager = _manager(peer)
        result = manager.inspect("tiny")
        assert result.verified_runtime is True and result.model_present is present
        assert result.model_ready is None and result.installed_model is None
        assert result.failure.code == code and result.failure.action
        with pytest.raises(RuntimeOperationError) as caught:
            manager.prepare("tiny")
        assert caught.value.code == code
        assert all(method == "GET" for method, _, _ in peer.requests)


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "tiny", "remote_model": "upstream:large"},
        {"name": "tiny", "remote_host": "https://remote.example"},
        {
            "name": "tiny",
            "remote_model": "upstream:large",
            "remote_host": "https://remote.example",
        },
    ],
)
def test_remote_alias_is_reported_but_never_prepared(entry):
    with _server(tags={"models": [entry]}) as peer:
        manager = _manager(peer)
        result = manager.inspect("tiny")
        assert result.model_present is True and result.model_ready is None
        assert result.installed_model.remote_model == entry.get("remote_model")
        assert result.installed_model.remote_host == entry.get("remote_host")
        with pytest.raises(RuntimeOperationError) as caught:
            manager.prepare("tiny")
        assert caught.value.code == "remote_model"
        assert all(method == "GET" for method, _, _ in peer.requests)


@pytest.mark.parametrize(
    "response",
    [
        {},
        [],
        {"version": None},
        {"version": ""},
        {"version": "  "},
        {"version": 1},
        {"version": True},
        b"<html>another server</html>",
        b'{"version":"0.1","version":"0.2"}',
    ],
)
def test_open_http_listener_without_valid_version_is_not_verified(response):
    with _server(version=response) as peer:
        manager = _manager(peer)
        result = manager.inspect("tiny")
        assert result.reachable is True and result.verified_runtime is False
        assert result.version is None and result.model_present is None
        assert result.model_ready is None and result.failure.code == "protocol"
        with pytest.raises(RuntimeOperationError):
            manager.prepare("tiny")
        assert [path for _, path, _ in peer.requests] == [
            "/api/version",
            "/api/version",
        ]


@pytest.mark.parametrize(
    "error,reachable,code",
    [
        (URLError(ConnectionRefusedError("private-connection")), False, "connection"),
        (TimeoutError("private-timeout"), None, "timeout"),
    ],
)
def test_unknown_and_unreachable_are_distinct_and_content_free(
    monkeypatch, error, reachable, code
):
    def failed(*a, **kw):
        raise error

    monkeypatch.setattr(runtime, "urlopen", failed)
    result = RuntimeManager(
        endpoint="http://remote.example:1234", application_id="app"
    ).inspect()
    assert result.reachable is reachable and result.verified_runtime is None
    assert result.failure.code == code and "private" not in repr(result)


def test_connection_loss_after_http_headers_preserves_reachability(monkeypatch):
    closed = []

    @contextmanager
    def broken_response(*a, **kw):
        def read(_limit):
            raise ConnectionResetError("private-body-reset")

        try:
            yield SimpleNamespace(status=200, read=read, getheader=lambda _name: None)
        finally:
            closed.append(True)

    monkeypatch.setattr(runtime, "urlopen", broken_response)
    result = RuntimeManager(
        endpoint="http://remote.example", application_id="app"
    ).inspect()
    assert result.reachable is True and result.verified_runtime is None
    assert result.failure.code == "connection" and closed == [True]
    assert "private" not in repr(result)


def test_failed_inventory_preserves_verified_version_without_inventing_presence():
    with _server(tags={"models": "private-invalid-inventory"}) as peer:
        result = _manager(peer).inspect("tiny")
        assert result.reachable is True and result.verified_runtime is True
        assert result.version == "0.12.6" and result.model_present is None
        assert result.model_ready is None and result.failure.code == "protocol"
        assert "private" not in repr(result)


def _truncated_json(handler, peer):
    values = {
        "version": {"version": "0.12.6"},
        "tags": {"models": [{"name": "tiny"}]},
        "generate": {"model": "tiny", "done": True, "done_reason": "load"},
    }
    body = json.dumps(values[handler.path.rsplit("/", 1)[-1]]).encode()
    handler.send_response(200)
    handler.send_header("Content-Length", str(len(body) + 100))
    handler.end_headers()
    handler.wfile.write(body)
    handler.wfile.flush()


@pytest.mark.parametrize("phase", ["version", "tags", "generate"])
def test_complete_json_prefix_in_truncated_http_body_never_establishes_readiness(phase):
    with _server(**{phase: _truncated_json}) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _manager(peer).prepare("tiny")
        assert caught.value.code == "protocol"
        assert len(peer.requests) == ["version", "tags", "generate"].index(phase) + 1


def test_truncated_version_body_is_reachable_but_unverified():
    with _server(version=_truncated_json) as peer:
        result = _manager(peer).inspect()
        assert result.reachable is True and result.verified_runtime is False
        assert result.version is None and result.failure.code == "protocol"


def test_download_inventory_uses_the_same_complete_body_validation():
    with _server(tags=_truncated_json) as peer:
        operation = _manager(peer).download("tiny")
        with pytest.raises(RuntimeDownloadError) as caught:
            list(operation)
        assert caught.value.code == "protocol" and operation.result is None
        assert [path for _, path, _ in peer.requests] == ["/api/pull", "/api/tags"]


@pytest.mark.parametrize("framing", ["connection_close", "chunked"])
def test_complete_warmup_without_content_length_remains_supported(framing):
    def response(handler, peer):
        body = b'{"model":"tiny","done":true,"done_reason":"load"}'
        handler.send_response(200)
        if framing == "chunked":
            handler.send_header("Transfer-Encoding", "chunked")
            body = f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
        handler.end_headers()
        handler.wfile.write(body)
        handler.wfile.flush()

    with _server(generate=response) as peer:
        assert _manager(peer).prepare("tiny").ready is True
        assert len(peer.requests) == 3


@pytest.mark.parametrize("length", ["", "-1", "invalid", "1, 2", "999999999"])
def test_invalid_or_oversized_declared_body_does_not_verify_runtime(length):
    def response(handler, peer):
        handler.send_response(200)
        handler.send_header("Content-Length", length)
        handler.end_headers()

    with _server(version=response) as peer:
        result = _manager(peer).inspect(timeout=0.1)
        assert result.reachable is True and result.verified_runtime is False
        assert result.failure.code == "protocol"


@pytest.mark.parametrize(
    "warmup",
    [
        {"model": "tiny", "done": True},
        {"model": "tiny:latest", "done": True, "response": ""},
        {"model": "tiny", "done": True, "done_reason": "load", "response": ""},
        {"model": "tiny", "done": True, "done_reason": "stop", "response": "warm"},
    ],
)
def test_preparation_preserves_no_prompt_warmup_and_returns_only_verified_evidence(
    warmup,
):
    with _server(generate=warmup) as peer:
        manager = RuntimeManager(
            endpoint=peer.endpoint + "/proxy/", application_id="explicit-app"
        )
        result = manager.prepare("tiny")
        assert result.ready is True and result.keep_alive == "30m"
        assert result.endpoint == peer.endpoint + "/proxy"
        assert result.model == "tiny" and result.installed_model.name == "tiny:latest"
        assert result.version == "0.12.6" and result.application_id == "explicit-app"
        assert not hasattr(result, "raw") and not hasattr(result, "response")
        assert peer.requests == [
            ("GET", "/proxy/api/version", None),
            ("GET", "/proxy/api/tags", None),
            (
                "POST",
                "/proxy/api/generate",
                {"model": "tiny", "keep_alive": "30m", "stream": False},
            ),
        ]
        assert manager.inspect("tiny").model_ready is None
        assert [method for method, _, _ in peer.requests].count("POST") == 1


@pytest.mark.parametrize(
    "response,code",
    [
        ({}, "unverified"),
        ({"model": "tiny", "done": False}, "unverified"),
        ({"model": "tiny", "done": 1}, "unverified"),
        ({"model": "wrong", "done": True}, "unverified"),
        ({"done": True}, "unverified"),
        ({"model": "tiny", "done": True, "response": None}, "protocol"),
        ({"model": "tiny", "done": True, "response": 42}, "protocol"),
        ({"model": "tiny", "done": True, "thinking": []}, "protocol"),
        ({"model": "tiny", "done": True, "message": {"content": "M"}}, "protocol"),
        ({"model": "tiny", "done": True, "tool_calls": [{}]}, "protocol"),
        ({"model": "tiny", "done": True, "images": ["private"]}, "protocol"),
        ({"error": "private-provider-error"}, "provider"),
        (b'{"model":"tiny","done":true,"response":NaN}', "protocol"),
        (b'{"model":"tiny","done":false,"done":true}', "protocol"),
    ],
)
def test_unverified_or_malformed_warmup_has_no_success_or_retry(response, code):
    with _server(generate=response) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _manager(peer).prepare("tiny")
        assert caught.value.code == code
        assert "private" not in "".join(traceback.format_exception(caught.value))
        assert [method for method, _, _ in peer.requests].count("POST") == 1
        assert len(peer.requests) == 3


@pytest.mark.parametrize(
    "reason", ["length", "unload", "tool_call", "new", "", None, [], 1]
)
def test_explicit_unsuccessful_or_unknown_reason_cannot_claim_ready(reason):
    with _server(
        generate={"model": "tiny", "done": True, "done_reason": reason}
    ) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _manager(peer).prepare("tiny")
        assert caught.value.code == "unverified" and len(peer.requests) == 3


@pytest.mark.parametrize("phase", ["version", "tags", "generate"])
@pytest.mark.parametrize("status", [302, 307, 401, 503])
def test_http_failure_does_not_redirect_retry_or_switch_endpoint(phase, status):
    def fail(handler, peer):
        _send(
            handler,
            {"error": "private-provider-body"},
            status=status,
            location=peer.endpoint + "/other",
        )

    with _server(**{phase: fail}) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _manager(peer).prepare("tiny")
        assert caught.value.code == "http" and caught.value.status_code == status
        assert "private" not in "".join(traceback.format_exception(caught.value))
        assert len(peer.requests) == ["version", "tags", "generate"].index(phase) + 1
        assert all(path != "/other" for _, path, _ in peer.requests)


@pytest.mark.parametrize("phase", ["version", "tags", "generate"])
@pytest.mark.parametrize("headers", [False, True])
def test_total_deadline_interrupts_every_preparation_phase(phase, headers):
    with _server(**{phase: lambda h, p: _stall(h, p, headers=headers)}) as peer:
        started = time.monotonic()
        with pytest.raises(RuntimeOperationError) as caught:
            _manager(peer).prepare("tiny", timeout=0.04)
        assert caught.value.code == "timeout"
        assert time.monotonic() - started < 0.5
        assert peer.disconnected.wait(0.5)
        assert len(peer.requests) == ["version", "tags", "generate"].index(phase) + 1


@pytest.mark.parametrize("phase", ["version", "tags"])
def test_inspection_deadline_returns_unknown_model_and_actionable_failure(phase):
    with _server(**{phase: _stall}) as peer:
        result = _manager(peer).inspect("tiny", timeout=0.04)
        assert result.failure.code == "timeout" and result.failure.action
        assert result.reachable is True
        assert result.model_ready is None and result.model_present is None
        assert result.verified_runtime is (True if phase == "tags" else None)
        assert peer.disconnected.wait(0.5)
        assert all(method == "GET" for method, _, _ in peer.requests)


def test_timeout_without_response_headers_does_not_claim_reachability():
    with _server(version=lambda h, p: _stall(h, p, headers=False)) as peer:
        result = _manager(peer).inspect(timeout=0.04)
        assert result.reachable is None and result.verified_runtime is None
        assert result.failure.code == "timeout"
        assert peer.disconnected.wait(0.5)


def test_preparation_uses_one_budget_across_version_inventory_and_warmup():
    def delayed(handler, peer):
        time.sleep(0.11)
        _send(
            handler,
            (
                {"version": "0.12.6"}
                if handler.path.endswith("version")
                else {"models": [{"name": "tiny"}]}
            ),
        )

    with _server(version=delayed, tags=delayed) as peer:
        started = time.monotonic()
        with pytest.raises(RuntimeOperationError) as caught:
            _manager(peer).prepare("tiny", timeout=0.2)
        assert caught.value.code == "timeout"
        assert time.monotonic() - started < 0.6
        assert [path for _, path, _ in peer.requests] == ["/api/version", "/api/tags"]


@pytest.mark.parametrize(
    "operation,phase",
    [
        ("inspect", "version"),
        ("inspect", "tags"),
        ("prepare", "version"),
        ("prepare", "tags"),
        ("prepare", "generate"),
    ],
)
def test_cancellation_interrupts_active_operation_without_result(operation, phase):
    token = CancellationToken()
    results, failures = [], []
    with _server(**{phase: _stall}) as peer:

        def work():
            try:
                results.append(
                    getattr(_manager(peer), operation)("tiny", cancellation=token)
                )
            except Exception as exc:
                failures.append(exc)

        worker = threading.Thread(target=work)
        worker.start()
        assert peer.blocked.wait(1)
        token.cancel()
        worker.join(timeout=0.5)
        assert not worker.is_alive() and results == []
        assert len(failures) == 1 and isinstance(failures[0], RuntimeCancelledError)
        assert failures[0].server_cancellation == "unknown"
        assert peer.disconnected.wait(0.5)


@pytest.mark.parametrize("operation", ["inspect", "prepare"])
def test_cancelled_token_prevents_any_request(operation):
    token = CancellationToken()
    token.cancel()
    with _server() as peer:
        with pytest.raises(RuntimeCancelledError):
            getattr(_manager(peer), operation)("tiny", cancellation=token)
        assert peer.requests == []


def test_cancellation_after_terminal_validation_prevents_ready_result(monkeypatch):
    token = CancellationToken()
    original = runtime._verify_warmup

    def validated_then_cancelled(native, model):
        original(native, model)
        token.cancel()

    monkeypatch.setattr(runtime, "_verify_warmup", validated_then_cancelled)
    with _server() as peer:
        with pytest.raises(RuntimeCancelledError):
            _manager(peer).prepare("tiny", cancellation=token)
        assert len(peer.requests) == 3


@pytest.mark.parametrize("operation", ["inspect", "prepare"])
@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": True},
        {"timeout": 0},
        {"timeout": -1},
        {"timeout": "1"},
        {"timeout": float("nan")},
        {"timeout": float("inf")},
        {"timeout": 10**1000},
        {"cancellation": False},
        {"cancellation": object()},
    ],
)
def test_invalid_options_fail_before_network(operation, kwargs):
    with _server() as peer:
        with pytest.raises(ValueError):
            getattr(_manager(peer), operation)("tiny", **kwargs)
        assert peer.requests == []


@pytest.mark.parametrize("operation", ["inspect", "prepare"])
@pytest.mark.parametrize("model", ["", "two words", False, 3])
def test_invalid_model_fails_before_network(operation, model):
    with _server() as peer:
        with pytest.raises(ValueError):
            getattr(_manager(peer), operation)(model)
        assert peer.requests == []


def test_generic_error_name_preserves_download_compatibility():
    assert RuntimeOperationError is RuntimeDownloadError
    assert issubclass(RuntimeCancelledError, RuntimeOperationError)


def test_running_inventory_is_distinct_from_installed_and_readiness(tmp_path):
    entry = {
        "name": "tiny:latest", "model": "tiny", "digest": "manifest",
        "size": 120, "size_vram": 0, "context_length": 4096,
        "expires_at": "2026-12-04T00:00:00Z",
    }
    with _server(ps={"models": [entry]}) as peer:
        manager = _manager(peer, state_dir=tmp_path / "not-created")
        result = manager.list_running_models()
        assert result == (RunningModel(
            "tiny:latest", "manifest", 120, 0, 4096, entry["expires_at"],
        ),)
        assert peer.requests == [("GET", "/api/ps", None)]
        assert not manager.state_dir.exists()
        with pytest.raises(FrozenInstanceError):
            result[0].size_bytes = 42


def test_running_inventory_preserves_unknown_and_remote_metadata():
    with _server(ps={"models": [
        {"model": "tiny"},
        {"name": "cloud:latest", "remote_model": "remote", "remote_host": "https://example.invalid"},
    ]}) as peer:
        result = _manager(peer).list_running_models()
        assert result == (
            RunningModel("tiny"),
            RunningModel("cloud:latest", remote_model="remote", remote_host="https://example.invalid"),
        )


def test_running_inventory_observed_empty_is_not_failure():
    with _server(ps={"models": []}) as peer:
        assert _manager(peer).list_running_models() == ()


@pytest.mark.parametrize("response", [
    {},
    {"models": None},
    {"models": ["tiny"]},
    {"models": [{"name": "tiny", "model": "different"}]},
    {"models": [{"name": "tiny", "size_vram": -1}]},
    {"models": [{"name": "tiny", "context_length": True}]},
    {"models": [{"name": "tiny", "expires_at": 42}]},
    {"models": [{"name": "tiny", "remote_host": "http://user:secret@example.invalid"}]},
])
def test_running_inventory_malformed_response_fails_without_partial_results(response):
    with _server(ps=response) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _manager(peer).list_running_models()
        assert caught.value.code == "protocol"
        assert "secret" not in str(caught.value)
        assert peer.requests == [("GET", "/api/ps", None)]


def test_running_inventory_validates_cancellation_before_request():
    with _server(ps={"models": []}) as peer:
        with pytest.raises(ValueError):
            _manager(peer).list_running_models(cancellation=object())
        token = CancellationToken()
        token.cancel()
        with pytest.raises(RuntimeCancelledError):
            _manager(peer).list_running_models(cancellation=token)
        assert peer.requests == []


def test_running_inventory_does_not_fall_back_on_http_failure():
    with _server() as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _manager(peer).list_running_models()
        assert caught.value.code == "http"
        assert peer.requests == [("GET", "/api/ps", None)]


def _unload(manager, **kwargs):
    return manager.unload(
        "tiny", expected_digest="manifest", confirm_shared=True, **kwargs
    )


def test_explicit_unload_observes_acknowledgement_and_running_absence(tmp_path):
    def running(handler, peer):
        seen = any(method == "POST" for method, _, _ in peer.requests)
        entries = [] if seen else [{"name": "tiny:latest", "digest": "manifest"}]
        _send(handler, {"models": entries + [{"name": "other", "digest": "other"}]})

    with _server(ps=running, generate={
        "model": "tiny:latest", "done": True, "done_reason": "unload", "response": "",
    }) as peer:
        manager = _manager(peer, state_dir=tmp_path / "not-created")
        result = _unload(manager)
        assert result == UnloadedModel(
            "ollama", peer.endpoint, "readiness-test", "tiny", "manifest", "unloaded",
        )
        assert peer.requests == [
            ("GET", "/api/version", None), ("GET", "/api/tags", None),
            ("GET", "/api/ps", None),
            ("POST", "/api/generate", {
                "model": "tiny", "prompt": "", "keep_alive": 0, "stream": False,
            }),
            ("GET", "/api/ps", None),
        ]
        assert not manager.state_dir.exists()


def test_explicit_unload_already_absent_does_not_generate():
    with _server(ps={"models": []}) as peer:
        assert _unload(_manager(peer)).disposition == "already_absent"
        assert all(method == "GET" for method, _, _ in peer.requests)


@pytest.mark.parametrize("entries", [
    [{"name": "tiny:latest", "digest": "new"}],
    [{"name": "tiny:latest"}],
    [{"name": "alias:latest", "digest": "manifest"}],
    [{"name": "tiny", "digest": "manifest"}, {"name": "tiny:latest", "digest": "manifest"}],
    [{"name": "tiny", "digest": "manifest"}, {"name": "alias", "digest": "manifest"}],
    [{"name": "tiny", "digest": "manifest", "remote_model": "remote"}],
])
def test_unload_refuses_ambiguous_or_changed_running_identity(entries):
    with _server(ps={"models": entries}) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _unload(_manager(peer))
        assert caught.value.code in {"target_changed", "remote_model"}
        assert all(method == "GET" for method, _, _ in peer.requests)


@pytest.mark.parametrize("entry", [
    {"name": "tiny", "digest": "changed"},
    {"name": "tiny"},
    {"name": "tiny", "digest": "manifest", "remote_model": "remote"},
])
def test_unload_refuses_changed_or_remote_installed_target(entry):
    with _server(tags={"models": [entry]}) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _unload(_manager(peer))
        assert caught.value.code in {"target_changed", "remote_model"}
        assert [path for _, path, _ in peer.requests] == ["/api/version", "/api/tags"]


@pytest.mark.parametrize("overrides", [
    {"done": False}, {"done_reason": "stop"}, {"model": "wrong"},
    {"response": "unexpected"}, {"thinking": "unexpected"}, {"tool_calls": []},
])
def test_unload_rejects_unverified_acknowledgements_without_retry(overrides):
    response = {
        "model": "tiny", "done": True, "done_reason": "unload", "response": "",
    }
    response.update(overrides)
    with _server(ps={"models": [{"name": "tiny", "digest": "manifest"}]}, generate=response) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _unload(_manager(peer))
        assert caught.value.code == "unverified"
        assert sum(method == "POST" for method, _, _ in peer.requests) == 1


def test_unload_acknowledgement_without_observed_absence_is_unverified():
    with _server(
        ps={"models": [{"name": "tiny", "digest": "manifest"}]},
        generate={"model": "tiny", "done": True, "done_reason": "unload", "response": ""},
    ) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _unload(_manager(peer))
        assert caught.value.code == "unverified"
        assert sum(method == "POST" for method, _, _ in peer.requests) == 1


@pytest.mark.parametrize("confirmation", [False, None, 1, "true"])
def test_unload_requires_explicit_confirmation_before_network(confirmation):
    with _server() as peer:
        with pytest.raises(ValueError):
            _manager(peer).unload(
                "tiny", expected_digest="manifest", confirm_shared=confirmation,
            )
        assert peer.requests == []


def test_unload_timeout_during_mutation_has_no_retry_or_success():
    with _server(
        ps={"models": [{"name": "tiny", "digest": "manifest"}]},
        generate=_stall,
    ) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _unload(_manager(peer), timeout=0.5)
        assert caught.value.code == "timeout"
        assert sum(method == "POST" for method, _, _ in peer.requests) == 1

def _delete(manager, **kwargs):
    return manager.delete(
        "tiny", expected_digest="manifest", confirm_shared=True, **kwargs
    )


@pytest.mark.parametrize("acknowledgement", [b"", {}])
def test_delete_requires_acknowledgement_and_observed_tag_absence(acknowledgement):
    def tags(handler, peer):
        deleted = any(method == "DELETE" for method, _, _ in peer.requests)
        entries = [] if deleted else [{"name": "tiny:latest", "digest": "manifest"}]
        # Another installed tag with identical weights is not the selected tag.
        _send(handler, {"models": entries + [{"name": "alias:latest", "digest": "manifest"}]})

    with _server(tags=tags, ps={"models": []}, delete=acknowledgement) as peer:
        assert _delete(_manager(peer)) == DeletedModel(
            "ollama", peer.endpoint, "readiness-test", "tiny", "manifest"
        )
        assert peer.requests == [
            ("GET", "/api/version", None), ("GET", "/api/tags", None),
            ("GET", "/api/ps", None), ("GET", "/api/tags", None),
            ("DELETE", "/api/delete", {"model": "tiny:latest"}),
            ("GET", "/api/tags", None),
        ]


@pytest.mark.parametrize("running", [
    {"name": "tiny:latest", "digest": "manifest"},
    {"name": "tiny:latest"},
    {"name": "alias:latest", "digest": "manifest"},
])
def test_delete_refuses_running_target_without_unloading(running):
    with _server(ps={"models": [running]}) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _delete(_manager(peer))
        assert caught.value.code == "model_running"
        assert all(method == "GET" for method, _, _ in peer.requests)


@pytest.mark.parametrize("entry", [
    {"name": "tiny", "digest": "changed"},
    {"name": "tiny"},
    {"name": "tiny", "digest": "manifest", "remote_host": "https://example.invalid"},
])
def test_delete_refuses_unverified_or_remote_installed_target(entry):
    with _server(tags={"models": [entry]}, ps={"models": []}) as peer:
        with pytest.raises(RuntimeOperationError):
            _delete(_manager(peer))
        assert all(method == "GET" for method, _, _ in peer.requests)


def test_delete_refuses_changed_target_after_running_inventory():
    def tags(handler, peer):
        count = sum(path == "/api/tags" for _, path, _ in peer.requests)
        _send(handler, {"models": [{"name": "tiny", "digest": "manifest" if count == 1 else "new"}]})

    with _server(tags=tags, ps={"models": []}) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _delete(_manager(peer))
        assert caught.value.code == "target_changed"
        assert all(method == "GET" for method, _, _ in peer.requests)


@pytest.mark.parametrize("ack", [{"error": "secret"}, {"unexpected": True}, b"invalid"])
def test_delete_refuses_unverified_acknowledgement(ack):
    with _server(ps={"models": []}, delete=ack) as peer:
        with pytest.raises(RuntimeOperationError):
            _delete(_manager(peer))
        assert sum(method == "DELETE" for method, _, _ in peer.requests) == 1


def test_delete_acknowledgement_without_absence_is_not_success():
    with _server(ps={"models": []}, delete=b"") as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _delete(_manager(peer))
        assert caught.value.code == "unverified"
        assert sum(method == "DELETE" for method, _, _ in peer.requests) == 1


@pytest.mark.parametrize("confirmation", [False, None, 1, "true"])
def test_delete_requires_explicit_confirmation(confirmation):
    with _server() as peer:
        with pytest.raises(ValueError):
            _manager(peer).delete("tiny", expected_digest="manifest", confirm_shared=confirmation)
        assert peer.requests == []


def test_delete_timeout_after_request_delivery_does_not_retry():
    with _server(ps={"models": []}, delete=_stall) as peer:
        with pytest.raises(RuntimeOperationError) as caught:
            _delete(_manager(peer), timeout=0.5)
        assert caught.value.code == "timeout"
        assert sum(method == "DELETE" for method, _, _ in peer.requests) == 1


def test_delete_does_not_relax_other_json_response_contracts():
    with _server(version=b"") as peer:
        assert _manager(peer).inspect().failure.code == "protocol"


def test_direct_cloud_and_model_origin_observations(monkeypatch, tmp_path):
    original = runtime.urlopen
    calls = []

    def checked(request, **kwargs):
        calls.append((kwargs.get("use_proxies"), kwargs.get("follow_redirects")))
        return original(request, **kwargs)

    monkeypatch.setattr(runtime, "urlopen", checked)
    with _server(
        status={"cloud": {"disabled": True, "source": "both"}},
        show={
            "remote_model": "remote:latest",
            "remote_host": "https://upstream.example",
            "details": {
                "remote_model": "nested:latest",
                "remote_host": "https://nested.example",
            },
        },
    ) as peer:
        manager = _manager(peer, state_dir=tmp_path / "not-created")
        cloud = manager.inspect_cloud_policy()
        assert cloud.disabled is True and cloud.source == "both"
        assert cloud.provider == "ollama" and cloud.endpoint == peer.endpoint
        assert cloud.application_id == "readiness-test"
        origin = manager.inspect_model_origin("tiny:latest")
        assert origin.model == "tiny:latest"
        assert origin.remote_model == "remote:latest"
        assert origin.remote_host == "https://upstream.example"
        assert origin.details_remote_model == "nested:latest"
        assert origin.details_remote_host == "https://nested.example"
        with pytest.raises(FrozenInstanceError):
            setattr(cloud, "disabled", False)
        assert peer.requests == [
            ("GET", "/api/status", None),
            ("POST", "/api/show", {"model": "tiny:latest"}),
        ]
        assert calls == [(False, False), (False, False)]
        assert not manager.state_dir.exists()


def test_missing_markers_remain_unknown_and_enabled_cloud_is_preserved():
    with _server(status={"cloud": {"disabled": False}}, show={"details": {}}) as peer:
        manager = _manager(peer)
        cloud = manager.inspect_cloud_policy()
        assert cloud.disabled is False and cloud.source is None
        evidence = manager.inspect_model_origin("tiny")
        assert evidence.model == "tiny"
        assert evidence.remote_model is None and evidence.remote_host is None
        assert evidence.details_remote_model is None and evidence.details_remote_host is None
        assert peer.requests == [
            ("GET", "/api/status", None),
            ("POST", "/api/show", {"model": "tiny"}),
        ]


@pytest.mark.parametrize("body", [
    {}, {"cloud": None}, {"cloud": {"disabled": 1}},
    {"cloud": {"disabled": "true"}}, {"cloud": {"disabled": True, "source": ""}},
    {"cloud": {"disabled": True, "source": "x" * 65}},
    b'{"cloud":{"disabled":true,"disabled":false}}',
    {"error": "private-provider-message"},
])
def test_cloud_policy_invalid_evidence_is_not_local_only(body):
    with _server(status=body) as peer:
        with pytest.raises(RuntimeDownloadError) as caught:
            _manager(peer).inspect_cloud_policy()
        assert "private-provider-message" not in str(caught.value)
        assert peer.requests == [("GET", "/api/status", None)]


@pytest.mark.parametrize("body", [
    {}, {"details": []}, {"details": {"remote_model": False}},
    {"details": {}, "remote_host": "https://user:password@upstream.example"},
    {"details": {"remote_host": "file:///unreviewed"}},
])
def test_model_origin_invalid_evidence_is_rejected(body):
    with _server(show=body) as peer:
        with pytest.raises(RuntimeDownloadError) as caught:
            _manager(peer).inspect_model_origin("tiny:latest")
        assert "password" not in str(caught.value)
        assert peer.requests == [("POST", "/api/show", {"model": "tiny:latest"})]


def test_cloud_policy_does_not_follow_redirect_or_retry():
    def redirect(handler, _peer):
        _send(handler, {}, status=302, location="/api/version")

    with _server(status=redirect) as peer:
        with pytest.raises(RuntimeDownloadError):
            _manager(peer).inspect_cloud_policy()
        assert peer.requests == [("GET", "/api/status", None)]


def test_runtime_evidence_pre_cancelled_and_invalid_model_do_not_connect():
    with _server() as peer:
        manager = _manager(peer)
        token = CancellationToken()
        token.cancel()
        with pytest.raises(RuntimeCancelledError):
            manager.inspect_cloud_policy(cancellation=token)
        with pytest.raises(RuntimeCancelledError):
            manager.inspect_model_origin("tiny", cancellation=token)
        with pytest.raises(ValueError):
            manager.inspect_model_origin("invalid model")
        assert peer.requests == []


def test_direct_runtime_observations_bypass_actual_proxy(monkeypatch):
    """Both legs of inspection and independent inventories bypass the proxy."""
    with _server(
        version={"version": "proxy-version"},
        tags={"models": [{"name": "tiny", "digest": "proxy-manifest"}]},
        ps={"models": [{"name": "tiny", "digest": "proxy-running"}]},
    ) as proxy, _server(
        ps={"models": [{"name": "tiny", "digest": "direct-running"}]},
    ) as peer:
        monkeypatch.setattr("modelito._http_deadline._PROXIES", {"http": proxy.endpoint})
        monkeypatch.setattr("urllib.request.proxy_bypass", lambda _host: False)
        manager = _manager(peer)
        legacy = manager.inspect("tiny")
        assert legacy.version == "proxy-version"
        assert legacy.installed_model.digest == "proxy-manifest"
        assert manager.list_models()[0].digest == "proxy-manifest"
        assert manager.list_running_models()[0].digest == "proxy-running"
        assert len(proxy.requests) == 4
        assert peer.requests == []

        direct = manager.inspect("tiny", use_proxies=False)
        assert direct.failure is None and direct.version == "0.12.6"
        assert direct.installed_model.digest == "manifest"
        assert manager.list_models(use_proxies=False)[0].digest == "manifest"
        assert manager.list_running_models(use_proxies=False)[0].digest == "direct-running"
        assert peer.requests == [
            ("GET", "/api/version", None), ("GET", "/api/tags", None),
            ("GET", "/api/tags", None), ("GET", "/api/ps", None),
        ]
        assert len(proxy.requests) == 4


@pytest.mark.parametrize("operation", ["inspect", "list_models", "list_running_models"])
@pytest.mark.parametrize("invalid", [None, 0, 1, "false"])
def test_runtime_observation_rejects_non_boolean_proxy_policy(operation, invalid):
    with _server() as peer:
        with pytest.raises(ValueError, match="use_proxies"):
            getattr(_manager(peer), operation)(use_proxies=invalid)
        assert peer.requests == []


@pytest.mark.parametrize("operation", ["inspect", "list_models", "list_running_models"])
def test_direct_runtime_observation_pre_cancelled(operation):
    with _server() as peer:
        token = CancellationToken()
        token.cancel()
        with pytest.raises(RuntimeCancelledError):
            getattr(_manager(peer), operation)(use_proxies=False, cancellation=token)
        assert peer.requests == []


@pytest.mark.parametrize("operation,route", [
    ("inspect", "version"), ("list_models", "tags"), ("list_running_models", "ps"),
])
def test_direct_runtime_observations_refuse_redirects(operation, route):
    def redirect(handler, _peer):
        _send(handler, {}, status=302, location="/api/other")

    with _server(**{route: redirect}) as peer:
        method = getattr(_manager(peer), operation)
        if operation == "inspect":
            result = method(use_proxies=False)
            assert result.failure is not None and result.failure.code == "http"
        else:
            with pytest.raises(RuntimeDownloadError) as caught:
                method(use_proxies=False)
            assert caught.value.code == "http"
        assert peer.requests == [("GET", "/api/" + route, None)]


def test_direct_inspection_does_not_retry_failed_inventory_via_proxy(monkeypatch):
    with _server() as proxy, _server(tags={"models": None}) as peer:
        monkeypatch.setattr("modelito._http_deadline._PROXIES", {"http": proxy.endpoint})
        monkeypatch.setattr("urllib.request.proxy_bypass", lambda _host: False)
        result = _manager(peer).inspect("tiny", use_proxies=False)
        assert result.version == "0.12.6" and result.verified_runtime is True
        assert result.failure.code == "protocol" and result.model_present is None
        assert peer.requests == [
            ("GET", "/api/version", None), ("GET", "/api/tags", None),
        ]
        assert proxy.requests == []


@pytest.mark.parametrize("operation", ["inspect", "list_models", "list_running_models"])
@pytest.mark.parametrize("use_proxies", [True, False])
@pytest.mark.parametrize("invalid", [False, 0, "", [], object()])
def test_inventory_observations_validate_cancellation_before_io(operation, use_proxies, invalid):
    with _server() as peer:
        with pytest.raises(ValueError, match="cancellation must be a CancellationToken or None"):
            getattr(_manager(peer), operation)(cancellation=invalid, use_proxies=use_proxies)
        assert peer.requests == []
