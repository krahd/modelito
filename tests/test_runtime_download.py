"""Native download contracts against disposable, test-owned HTTP endpoints."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import traceback
from types import SimpleNamespace

import pytest

from modelito.runtime import (
    CancellationToken,
    DownloadCompleted,
    DownloadProgress,
    RuntimeCancelledError,
    RuntimeDownloadError,
    RuntimeManager,
)


@pytest.fixture(autouse=True)
def no_proxies(monkeypatch):
    monkeypatch.setattr("modelito._http_deadline._PROXIES", {})


def _send(handler, body, *, code=200, headers=None):
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    handler.send_response(code)
    handler.send_header("Content-Length", str(len(body)))
    for key, value in (headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(body)
    handler.wfile.flush()


def _stall(handler, peer, prefix=b"", *, headers=True):
    if headers:
        handler.send_response(200)
        handler.end_headers()
        handler.wfile.write(prefix)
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
def _server(*, pull=None, tags=None):
    peer = SimpleNamespace(
        requests=[], blocked=threading.Event(), disconnected=threading.Event()
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            peer.requests.append(("POST", self.path, json.loads(body)))
            if pull is not None:
                pull(self, peer)
            else:
                _send(self, b'{"status":"success"}\n')

        def do_GET(self):
            peer.requests.append(("GET", self.path, None))
            if callable(tags):
                tags(self, peer)
            else:
                _send(
                    self,
                    (
                        tags
                        if tags is not None
                        else {
                            "models": [
                                {
                                    "name": "tiny:latest",
                                    "digest": "manifest",
                                    "size": 30,
                                }
                            ]
                        }
                    ),
                )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    peer.endpoint = f"http://127.0.0.1:{server.server_port}"
    try:
        yield peer
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        assert not thread.is_alive()


def _manager(peer, **kwargs):
    return RuntimeManager(endpoint=peer.endpoint, application_id="test-app", **kwargs)


def test_download_is_lazy_remote_and_verified(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "modelito.ollama_service.get_ollama_binary",
        lambda: pytest.fail("CLI discovery"),
    )
    body = (
        b"\n".join(
            [
                b'{"status":"pulling manifest"}',
                b'{"status":"pulling layer","digest":"layer-a","completed":4,"total":10}',
                b'{"status":"pulling layer","digest":"layer-b","completed":20}',
                b'{"status":"success"}',
            ]
        )
        + b"\n"
    )
    with _server(pull=lambda h, p: _send(h, body)) as peer:
        state_dir = tmp_path / "not-created"
        manager = _manager(peer, state_dir=state_dir)
        operation = manager.download("tiny")
        assert peer.requests == []
        assert operation.state == "pending"
        with operation:
            events = list(operation)
        assert not state_dir.exists()
        assert [event.kind for event in events] == [
            "progress",
            "progress",
            "progress",
            "completed",
        ]
        assert events[0].total_bytes is None
        assert events[1].completed_bytes == 4 and events[1].total_bytes == 10
        assert events[2].layer_digest == "layer-b" and events[2].total_bytes is None
        final = events[-1]
        assert isinstance(final, DownloadCompleted)
        assert final.identity.model == "tiny"
        assert final.installed_model.name == "tiny:latest"
        assert final.installed_model.digest == "manifest"
        assert final.installed_model.size_bytes == 30
        assert operation.result is final and operation.state == "completed"
        assert peer.requests == [
            ("POST", "/api/pull", {"model": "tiny", "stream": True}),
            ("GET", "/api/tags", None),
        ]


def test_observed_terminal_is_stable_after_cancellation():
    token = CancellationToken()
    with _server() as peer:
        operation = _manager(peer).download("tiny", cancellation=token)
        final = next(operation)
        token.cancel()
        operation.cancel()
        assert isinstance(final, DownloadCompleted)
        assert operation.result is final and operation.state == "completed"
        assert list(operation) == []
        operation.close()
        assert operation.state == "completed"


def test_identity_separates_endpoints_applications_and_operations():
    with _server() as first, _server() as second:
        a = _manager(first).download("tiny")
        b = _manager(first).download("tiny")
        c = RuntimeManager(endpoint=second.endpoint, application_id="other").download(
            "tiny"
        )
        assert a.identity != b.identity
        assert a.identity.endpoint != c.identity.endpoint
        assert a.identity.application_id != c.identity.application_id
        assert list(a)[-1].identity == a.identity
        assert b.result is None and c.result is None
        b.close()
        c.close()


@pytest.mark.parametrize("model", ["", "tiny\n", "../bad model", None])
def test_invalid_model_fails_before_request(model):
    with _server() as peer:
        with pytest.raises(ValueError):
            _manager(peer).download(model)
        assert peer.requests == []


@pytest.mark.parametrize(
    "timeout", [True, 0, -1, float("inf"), float("nan"), "1", None, 10**1000]
)
def test_invalid_timeout_fails_before_request(timeout):
    with _server() as peer:
        with pytest.raises(ValueError, match="finite and positive"):
            _manager(peer).download("tiny", timeout=timeout)
        assert peer.requests == []


@pytest.mark.parametrize(
    "endpoint",
    [
        "localhost:11434",
        "ftp://localhost",
        "http://user:secret@localhost",
        "http://localhost?q=1",
        "http://localhost/#fragment",
        "http://localhost:bad",
        "http://localhost/ has-space",
    ],
)
def test_invalid_endpoint_is_rejected(endpoint):
    with pytest.raises(ValueError):
        RuntimeManager(endpoint=endpoint, application_id="test")


def test_endpoint_prefix_and_read_only_inventory():
    with _server(tags={"models": [{"model": "tiny"}]}) as peer:
        manager = RuntimeManager(
            endpoint=peer.endpoint + "/ollama/", application_id="app"
        )
        assert manager.list_models()[0].name == "tiny"
        assert peer.requests == [("GET", "/ollama/api/tags", None)]


def test_remote_inventory_metadata_is_preserved_without_inference():
    entry = {
        "name": "tiny:latest",
        "remote_model": "upstream:large",
        "remote_host": "https://remote.example",
        "size": 0,
    }
    with _server(tags={"models": [entry]}) as peer:
        manager = _manager(peer)
        model = manager.list_models()[0]
        assert model.remote_model == "upstream:large"
        assert model.remote_host == "https://remote.example"
        assert model.size_bytes == 0
        completed = list(manager.download("tiny"))[-1]
        assert completed.installed_model == model
        assert peer.requests == [
            ("GET", "/api/tags", None),
            ("POST", "/api/pull", {"model": "tiny", "stream": True}),
            ("GET", "/api/tags", None),
        ]


@pytest.mark.parametrize("field", ["remote_host", "remote_model"])
@pytest.mark.parametrize("value", [None, "", 42, False])
def test_remote_inventory_fields_are_strictly_typed(field, value):
    with _server(tags={"models": [{"name": "tiny", field: value}]}) as peer:
        with pytest.raises(RuntimeDownloadError) as failure:
            _manager(peer).list_models()
        assert failure.value.code == "protocol"


@pytest.mark.parametrize(
    "remote_host",
    [
        "https://user:private-remote-token@remote.example",
        "https://remote.example/path?token=private-remote-token",
        "https://remote.example/#private-remote-token",
        "ftp://remote.example",
        "http://remote.example:0",
        "http://remote.example:",
    ],
)
def test_remote_host_rejects_unsupported_urls_without_secret_traceback(remote_host):
    with _server(
        tags={"models": [{"name": "tiny", "remote_host": remote_host}]}
    ) as peer:
        with pytest.raises(RuntimeDownloadError) as failure:
            _manager(peer).list_models()
        error = failure.value
        rendered = "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        )
        assert error.code == "protocol" and error.__cause__ is None
        assert "private-remote-token" not in rendered
        assert len(peer.requests) == 1


@pytest.mark.parametrize("endpoint", ["http://localhost:0", "http://localhost:"])
def test_runtime_endpoint_rejects_invalid_explicit_ports(endpoint):
    with pytest.raises(ValueError, match="TCP port"):
        RuntimeManager(endpoint=endpoint, application_id="test")


def test_runtime_identity_cannot_be_retargeted():
    with _server() as peer:
        manager = _manager(peer)
        with pytest.raises(AttributeError):
            manager.endpoint = "http://other.invalid"
        with pytest.raises(AttributeError):
            manager.application_id = "other"
        assert list(manager.download("tiny"))[-1].identity.endpoint == peer.endpoint


@pytest.mark.parametrize("phase", ["json", "http", "inventory"])
def test_public_errors_suppress_payload_and_http_reason_chains(phase):
    secret = "private-download-token-123"
    malformed = ('{"status":"' + secret + '"').encode()

    def pull(handler, peer):
        if phase == "json":
            _send(handler, malformed)
        elif phase == "http":
            handler.send_response(503, secret)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
        else:
            _send(handler, b'{"status":"success"}\n')

    with _server(pull=pull, tags=lambda h, p: _send(h, malformed)) as peer:
        operation = _manager(peer).download("tiny")
        with pytest.raises(RuntimeDownloadError) as failure:
            list(operation)
        error = failure.value
        rendered = "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        )
        assert secret not in rendered
        assert error.__cause__ is None and error.__suppress_context__
        assert "HTTPError" not in rendered and "JSONDecodeError" not in rendered
        assert operation.result is None


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b'{"status":"pulling manifest"}\n',
        b"[]\n",
        b"bad-json\n",
        b"{}\n",
        b'{"status":42}\n',
        b'{"status":"pulling","completed":true}\n',
        b'{"status":"pulling","total":-1}\n',
        b'{"status":"pulling","completed":1.5}\n',
        b'{"status":"pulling","completed":3,"total":2}\n',
        b'{"status":"pulling","digest":null}\n',
        b'{"status":"success","status":"pulling"}\n',
        b'{"status":"pulling","total":NaN}\n',
    ],
)
def test_malformed_or_unfinished_pull_never_succeeds(body):
    with _server(pull=lambda h, p: _send(h, body)) as peer:
        operation = _manager(peer).download("tiny")
        with pytest.raises(RuntimeDownloadError) as failure:
            list(operation)
        assert failure.value.code == "protocol"
        assert failure.value.identity == operation.identity
        assert operation.result is None and operation.state == "failed"
        assert len(peer.requests) == 1


@pytest.mark.parametrize(
    "code,body,expected",
    [
        (200, b'{"status":"success","error":"disk full"}\n', "provider"),
        (500, b'{"error":"failed"}', "http"),
        (429, b'{"error":"busy"}', "http"),
    ],
)
def test_provider_error_never_retries(code, body, expected):
    with _server(pull=lambda h, p: _send(h, body, code=code)) as peer:
        with pytest.raises(RuntimeDownloadError) as failure:
            list(_manager(peer).download("tiny"))
        assert failure.value.code == expected
        assert len(peer.requests) == 1


@pytest.mark.parametrize(
    "tags,code",
    [
        ({"models": []}, "unverified"),
        ({"models": [{"name": "other"}]}, "unverified"),
        ({"models": [{"name": "namespace/tiny:latest"}]}, "unverified"),
        ({"models": [{"name": "tiny:other"}]}, "unverified"),
        ({"models": [{"name": "tiny"}, {"name": "tiny:latest"}]}, "unverified"),
        ({}, "protocol"),
        ({"models": [42]}, "protocol"),
        ({"models": [{"name": "tiny", "model": "other"}]}, "protocol"),
        ({"models": [{"name": "tiny", "size": False}]}, "protocol"),
        ({"models": [{"name": "tiny", "digest": 42}]}, "protocol"),
    ],
)
def test_success_requires_exact_inventory_verification(tags, code):
    with _server(tags=tags) as peer:
        operation = _manager(peer).download("tiny")
        with pytest.raises(RuntimeDownloadError) as failure:
            list(operation)
        assert failure.value.code == code
        assert operation.result is None
        assert len(peer.requests) == 2


@pytest.mark.parametrize("phase", ["headers", "progress", "partial-json", "inventory"])
def test_total_deadline_interrupts_stalled_phases(phase):
    def pull(handler, peer):
        if phase == "inventory":
            _send(handler, b'{"status":"success"}\n')
        else:
            prefix = (
                b'{"status":"pulling manifest"}\n'
                if phase == "progress"
                else b'{"status":"pull'
            )
            _stall(handler, peer, prefix, headers=phase != "headers")

    def tags(handler, peer):
        _stall(handler, peer, b'{"models":[')

    with _server(pull=pull, tags=tags) as peer:
        operation = _manager(peer).download("tiny", timeout=0.15)
        started = time.monotonic()
        with pytest.raises(RuntimeDownloadError) as failure:
            list(operation)
        assert failure.value.code == "timeout"
        assert time.monotonic() - started < 1
        assert peer.disconnected.wait(0.5)
        assert operation.result is None
        assert [r[0] for r in peer.requests].count("POST") == 1


def test_inventory_receives_only_remaining_total_budget(monkeypatch):
    from modelito import runtime

    original = runtime.urlopen
    budgets = []

    def track(request, **kwargs):
        budgets.append(kwargs["timeout"])
        return original(request, **kwargs)

    monkeypatch.setattr(runtime, "urlopen", track)

    def pull(handler, peer):
        time.sleep(0.06)
        _send(handler, b'{"status":"success"}\n')

    with _server(pull=pull) as peer:
        list(_manager(peer).download("tiny", timeout=1))
    assert len(budgets) == 2
    assert 0 < budgets[1] < budgets[0] - 0.04


def test_cancel_before_iteration_sends_nothing():
    token = CancellationToken()
    token.cancel()
    with _server() as peer:
        operation = _manager(peer).download("tiny", cancellation=token)
        with pytest.raises(RuntimeCancelledError) as failure:
            next(operation)
        assert failure.value.server_cancellation == "unknown"
        assert peer.requests == [] and operation.result is None
        assert operation.state == "cancelled"


@pytest.mark.parametrize("phase", ["partial-json", "inventory"])
@pytest.mark.parametrize("action", ["cancel", "close"])
def test_cancel_or_close_interrupts_blocked_read_and_cleans_transport(
    monkeypatch, phase, action
):
    from modelito import _http_deadline

    original_timer = threading.Timer
    timers = []

    def timer(*args, **kwargs):
        item = original_timer(*args, **kwargs)
        timers.append(item)
        return item

    monkeypatch.setattr(_http_deadline.threading, "Timer", timer)

    def pull(handler, peer):
        if phase == "inventory":
            _send(handler, b'{"status":"success"}\n')
        else:
            _stall(handler, peer, b'{"status":"pull')

    with _server(pull=pull, tags=lambda h, p: _stall(h, p, b'{"models":[')) as peer:
        token = CancellationToken()
        operation = _manager(peer).download("tiny", timeout=10, cancellation=token)
        outcome = []

        def consume():
            try:
                outcome.extend(operation)
            except Exception as exc:
                outcome.append(exc)

        worker = threading.Thread(target=consume)
        worker.start()
        try:
            assert peer.blocked.wait(1)
            started = time.monotonic()
            if action == "cancel":
                token.cancel()
            else:
                operation.close()
            worker.join(timeout=1)
            assert not worker.is_alive()
            assert time.monotonic() - started < 1
            assert peer.disconnected.wait(0.5)
            assert len(outcome) == 1 and isinstance(outcome[0], RuntimeCancelledError)
            assert operation.result is None
            assert operation.state == ("cancelled" if action == "cancel" else "closed")
            assert timers and all(not item.is_alive() for item in timers)
            assert not token._callbacks
        finally:
            operation.close()
            worker.join(timeout=2)


def test_early_context_exit_closes_stream_without_verification():
    with _server(pull=lambda h, p: _stall(h, p, b'{"status":"pulling"}\n')) as peer:
        with _manager(peer).download("tiny") as operation:
            assert isinstance(next(operation), DownloadProgress)
        assert peer.disconnected.wait(0.5)
        assert operation.result is None and operation.state == "closed"
        assert len(peer.requests) == 1


def test_cancellation_between_progress_and_verification():
    body = b'{"status":"pulling"}\n{"status":"success"}\n'
    with _server(pull=lambda h, p: _send(h, body)) as peer:
        operation = _manager(peer).download("tiny")
        next(operation)
        operation.cancel()
        with pytest.raises(RuntimeCancelledError):
            next(operation)
        assert operation.result is None and len(peer.requests) == 1


@pytest.mark.parametrize("phase", ["pull", "inventory"])
def test_redirects_cannot_change_endpoint(phase):
    def redirect(handler, peer):
        _send(
            handler, b"", code=302, headers={"Location": peer.endpoint + "/different"}
        )

    with _server(
        pull=redirect if phase == "pull" else None,
        tags=redirect if phase == "inventory" else None,
    ) as peer:
        with pytest.raises(RuntimeDownloadError) as failure:
            list(_manager(peer).download("tiny"))
        assert failure.value.code == "http" and failure.value.status_code == 302
        assert all(request[1] != "/different" for request in peer.requests)
        assert [request[0] for request in peer.requests].count("POST") == 1


@pytest.mark.parametrize("framing", ["fixed", "chunked", "short", "unterminated", "missing-trailer", "bad-separator", "bad-size"])
@pytest.mark.parametrize("trailing", [b"", b" \r\n", b'{"error":"private-sentinel"}\n'])
def test_pull_success_requires_complete_http_body(framing, trailing):
    def pull(handler, peer):
        terminal = b'{"status":"success"}\n'
        body = terminal + trailing if trailing else terminal.rstrip(b"\n")
        handler.send_response(200)
        if framing in {"fixed", "short"}:
            handler.send_header("Content-Length", str(len(body) + (100 if framing == "short" else 0)))
        else:
            handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        if framing in {"chunked", "unterminated", "missing-trailer", "bad-separator", "bad-size"}:
            separator = b"XX" if framing == "bad-separator" else b"\r\n"
            handler.wfile.write(f"{len(body):x}\r\n".encode() + body + separator)
            if framing in {"chunked", "missing-trailer", "bad-separator", "bad-size"}:
                endings = {
                    "chunked": b"0\r\n\r\n", "missing-trailer": b"0\r\n",
                    "bad-separator": b"0\r\n\r\n", "bad-size": b"+0\r\n\r\n",
                }
                handler.wfile.write(endings[framing])
        else:
            handler.wfile.write(body)
        handler.wfile.flush()
        handler.close_connection = True

    with _server(pull=pull) as peer:
        operation = _manager(peer).download("tiny")
        if framing in {"fixed", "chunked"} and not trailing.strip():
            assert isinstance(next(operation), DownloadCompleted)
            assert [request[1] for request in peer.requests] == ["/api/pull", "/api/tags"]
            operation.close()
        else:
            with pytest.raises(RuntimeDownloadError) as failure:
                next(operation)
            assert "private-sentinel" not in str(failure.value)
            assert operation.result is None and operation.state == "failed"
            assert [request[1] for request in peer.requests] == ["/api/pull"]


def test_post_success_stall_times_out_without_inventory():
    with _server(pull=lambda h, p: _stall(h, p, b'{"status":"success"}\n')) as peer:
        operation = _manager(peer).download("tiny", timeout=0.3)
        with pytest.raises(RuntimeDownloadError) as failure:
            next(operation)
        assert failure.value.code == "timeout"
        assert operation.result is None and peer.disconnected.wait(0.5)
        assert [request[1] for request in peer.requests] == ["/api/pull"]


def test_cancel_while_waiting_for_pull_http_completion():
    token = CancellationToken()
    with _server(pull=lambda h, p: _stall(h, p, b'{"status":"success"}\n')) as peer:
        operation = _manager(peer).download("tiny", timeout=2, cancellation=token)
        received, failures = [], []

        def consume():
            try:
                received.extend(operation)
            except RuntimeCancelledError as exc:
                failures.append(exc)

        reader = threading.Thread(target=consume)
        reader.start()
        assert peer.blocked.wait(1)
        token.cancel()
        reader.join(0.5)
        assert not reader.is_alive() and received == [] and len(failures) == 1
        assert operation.result is None and operation.state == "cancelled"
        assert [request[1] for request in peer.requests] == ["/api/pull"]


@pytest.mark.parametrize("kind", [
    "invalid-length", "signed-length", "duplicate-length", "mixed", "unknown-transfer",
    "malformed-length-name", "hidden-length", "hidden-duplicate-length",
])
def test_pull_rejects_invalid_framing_headers(kind):
    def pull(handler, peer):
        body = b'{"status":"success"}\n'
        handler.send_response(200)
        headers = {
            "invalid-length": [("Content-Length", "invalid")],
            "signed-length": [("Content-Length", f"+{len(body)}")],
            "duplicate-length": [("Content-Length", str(len(body))), ("Content-Length", str(len(body) + 100))],
            "mixed": [("Transfer-Encoding", "chunked"), ("Content-Length", str(len(body) + 100))],
            "unknown-transfer": [("Transfer-Encoding", "unknown")],
            "malformed-length-name": [("Content-Length ", str(len(body) + 100))],
            "hidden-length": [("Broken header", "invalid"), ("Content-Length", str(len(body) + 100))],
            "hidden-duplicate-length": [("Content-Length", str(len(body))), ("Broken header", "invalid"),
                                        ("Content-Length", str(len(body) + 100))],
        }[kind]
        for name, value in headers:
            handler.send_header(name, value)
        handler.end_headers()
        if kind == "mixed":
            body = f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
        handler.wfile.write(body)
        handler.wfile.flush()
        handler.close_connection = True

    with _server(pull=pull) as peer:
        operation = _manager(peer).download("tiny")
        with pytest.raises(RuntimeDownloadError):
            next(operation)
        assert operation.result is None and operation.state == "failed"
        assert [request[1] for request in peer.requests] == ["/api/pull"]
