"""Opt-in transport controls preserve legacy redirects and bound cancellation."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import errno
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from modelito._http_deadline import CancellationToken, HTTPCallCancelled, urlopen


@pytest.fixture(autouse=True)
def no_proxies(monkeypatch):
    monkeypatch.setattr("modelito._http_deadline._PROXIES", {})


@pytest.mark.parametrize("follow_redirects", [None, False])
def test_redirect_refusal_is_opt_in(follow_redirects):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            requests.append(("POST", self.path))
            self.send_response(302)
            self.send_header("Location", "/redirected")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            requests.append(("GET", self.path))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    worker.start()
    try:
        request = Request(
            f"http://127.0.0.1:{server.server_port}/original", data=b"{}", method="POST"
        )
        if follow_redirects is None:
            with urlopen(request, timeout=1) as response:
                assert response.read() == b"ok"
            assert requests == [("POST", "/original"), ("GET", "/redirected")]
        else:
            with pytest.raises(HTTPError) as failure:
                with urlopen(request, timeout=1, follow_redirects=False):
                    pytest.fail("followed redirect")
            assert failure.value.code == 302
            failure.value.close()
            assert requests == [("POST", "/original")]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=1)
        assert not worker.is_alive()


def test_already_cancelled_transport_performs_no_network(monkeypatch):
    token = CancellationToken()
    token.cancel()
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **kw: pytest.fail("DNS requested")
    )
    with pytest.raises(HTTPCallCancelled):
        with urlopen("http://not-requested.invalid/", timeout=1, cancellation=token):
            pytest.fail("request opened")
    assert not token._callbacks


def test_cancellation_wakes_dns_wait_without_a_watcher_thread(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    resolved = threading.Event()
    outcome = []
    token = CancellationToken()
    original = socket.getaddrinfo

    def lookup(host, *args, **kwargs):
        if host != "blocked.invalid":
            return original(host, *args, **kwargs)
        entered.set()
        try:
            release.wait(timeout=2)
            return original("127.0.0.1", *args, **kwargs)
        finally:
            resolved.set()

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(
        socket.socket,
        "connect",
        lambda *a, **kw: pytest.fail("request connected after cancellation"),
    )

    def call():
        try:
            with urlopen("http://blocked.invalid/", timeout=10, cancellation=token):
                outcome.append("opened")
        except Exception as exc:
            outcome.append(exc)

    worker = threading.Thread(target=call)
    worker.start()
    try:
        assert entered.wait(1)
        token.cancel()
        worker.join(timeout=1)
        assert not worker.is_alive()
        assert len(outcome) == 1 and isinstance(outcome[0], HTTPCallCancelled)
        assert not token._callbacks
    finally:
        # System DNS itself is not cancellable. Release the test-owned resolver;
        # production bounds the caller and never gives this daemon a socket.
        release.set()
        assert resolved.wait(1)
        worker.join(timeout=1)


@pytest.mark.parametrize("phase", ["headers", "partial-headers", "body", "write"])
def test_cancelled_transport_does_not_wait_for_peer_eof(phase):
    """The peer deliberately stays open after our FIN, as can happen in Ollama."""
    entered, release = threading.Event(), threading.Event()
    requests, outcomes = [], []
    token = CancellationToken()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            requests.append(self.path)
            if phase == "write":
                entered.set()
                release.wait(3)
                self.close_connection = True
                return
            self.rfile.read(int(self.headers["Content-Length"]))
            try:
                if phase == "partial-headers":
                    self.connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Len")
                elif phase == "body":
                    self.send_response(200)
                    self.send_header("Content-Length", "100")
                    self.end_headers()
                    self.wfile.write(b"partial")
                    self.wfile.flush()
                entered.set()
                release.wait(3)
            except OSError:
                pass
            finally:
                self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serving = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}
    )
    serving.start()
    body = b"x" * (16 * 1024 * 1024) if phase == "write" else b"{}"

    def call():
        try:
            request = Request(f"http://127.0.0.1:{server.server_port}/once", data=body)
            with urlopen(request, timeout=10, cancellation=token) as response:
                outcomes.append(response.read())
        except Exception as exc:
            outcomes.append(exc)

    reader = threading.Thread(target=call)
    reader.start()
    try:
        assert entered.wait(2)
        started = time.monotonic()
        token.cancel()
        reader.join(timeout=0.6)
        assert not reader.is_alive()
        assert time.monotonic() - started < 0.6
        assert not release.is_set()
        assert len(outcomes) == 1 and isinstance(outcomes[0], HTTPCallCancelled)
        assert requests == ["/once"] and not token._callbacks
    finally:
        token.cancel()
        release.set()
        reader.join(timeout=2)
        server.shutdown()
        server.server_close()
        serving.join(timeout=2)
        assert not reader.is_alive() and not serving.is_alive()


def test_cancelled_tls_handshake_does_not_wait_for_peer_eof():
    entered, release = threading.Event(), threading.Event()
    outcomes = []
    token = CancellationToken()

    class Handler(BaseRequestHandler):
        def handle(self):
            # Receive only the beginning of ClientHello, then deliberately keep
            # the connection open without completing TLS or reading our FIN.
            if self.request.recv(1):
                entered.set()
            release.wait(3)

    server = ThreadingTCPServer(("127.0.0.1", 0), Handler)
    serving = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}
    )
    serving.start()

    def call():
        try:
            with urlopen(
                f"https://127.0.0.1:{server.server_address[1]}/", timeout=10,
                cancellation=token,
            ):
                outcomes.append("unexpected TLS completion")
        except Exception as exc:
            outcomes.append(exc)

    reader = threading.Thread(target=call)
    reader.start()
    try:
        assert entered.wait(2)
        token.cancel()
        reader.join(timeout=0.6)
        assert not reader.is_alive() and not release.is_set()
        assert len(outcomes) == 1 and isinstance(outcomes[0], HTTPCallCancelled)
        assert not token._callbacks
    finally:
        token.cancel()
        release.set()
        reader.join(timeout=2)
        server.shutdown()
        server.server_close()
        serving.join(timeout=2)
        assert not reader.is_alive() and not serving.is_alive()


def test_cancellation_observed_while_nonblocking_connect_is_pending(monkeypatch):
    import modelito._http_deadline as transport

    entered = threading.Event()
    outcomes, sockets = [], []
    token = CancellationToken()

    class PendingSocket:
        closed = False

        def __init__(self, *_args):
            sockets.append(self)

        def setblocking(self, _blocking):
            pass

        def connect_ex(self, _target):
            entered.set()
            return errno.EINPROGRESS

        def shutdown(self, _how):
            pass  # Deliberately does not wake the simulated pending connect.

        def close(self):
            self.closed = True

    def poll(_read, _write, _exceptional, timeout):
        time.sleep(timeout)
        return [], [], []

    monkeypatch.setattr(transport.socket, "socket", PendingSocket)
    monkeypatch.setattr(transport.select, "select", poll)

    def call():
        try:
            with urlopen("http://127.0.0.1:1/", timeout=10, cancellation=token):
                outcomes.append("unexpected connection")
        except Exception as exc:
            outcomes.append(exc)

    worker = threading.Thread(target=call)
    worker.start()
    try:
        assert entered.wait(1)
        token.cancel()
        worker.join(timeout=0.6)
        assert not worker.is_alive()
        assert len(sockets) == 1 and sockets[0].closed
        assert len(outcomes) == 1 and isinstance(outcomes[0], HTTPCallCancelled)
        assert not token._callbacks
    finally:
        token.cancel()
        worker.join(timeout=1)


def test_cancellable_reader_preserves_split_headers_and_chunked_body():
    body = "á不動\n".encode()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            requests.append(self.path)
            wire = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
            wire += b"".join(b"1\r\n" + bytes([byte]) + b"\r\n" for byte in body)
            wire += b"0\r\n\r\n"
            for byte in wire:
                self.connection.sendall(bytes([byte]))
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serving = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}
    )
    serving.start()
    token = CancellationToken()
    try:
        with urlopen(
            f"http://127.0.0.1:{server.server_port}/", timeout=2, cancellation=token
        ) as response:
            assert response.read() == body
        assert requests == ["/"] and not token._callbacks
    finally:
        server.shutdown()
        server.server_close()
        serving.join(timeout=1)
        assert not serving.is_alive()
