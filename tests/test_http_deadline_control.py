"""Opt-in transport controls preserve legacy redirects and bound cancellation."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import threading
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
