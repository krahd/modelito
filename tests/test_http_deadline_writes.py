"""Real loopback partial writes with simulated TLS read/write wait states.

The injected SSLWant* exceptions exercise retry direction and byte advancement;
these tests make no claim about TLS handshakes or certificate verification.
"""

import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ssl
import threading
from types import SimpleNamespace
from urllib.error import URLError
from urllib.request import Request

import pytest

from modelito import _http_deadline as transport


@pytest.mark.parametrize("mode", ["success", "failure", "cancellation"])
def test_partial_writes_deliver_exact_bytes_without_replaying_request(
    monkeypatch, mode
):
    real_socket_module = transport.socket
    token = transport.CancellationToken()
    sockets, requests, bodies, injected = [], [], [], []
    emitted = bytearray()
    received = threading.Event()
    payload = bytes(range(256)) * 32

    class Peer(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            requests.append(self.path)
            try:
                # The simulated SSLWantRead occurs after request headers. An
                # informational HTTP response supplies real read readiness
                # while the client still has request-body bytes to transmit.
                if mode == "success":
                    self.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                    self.wfile.flush()
                bodies.append(self.rfile.read(int(self.headers["Content-Length"])))
                received.set()
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
                self.wfile.flush()
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Peer)
    serving = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}
    )
    serving.start()

    class PartialSocket:
        def __init__(self, *args, **kwargs):
            self.inner = real_socket_module.socket(*args, **kwargs)
            self.closed = False
            self.body_attempts = 0
            sockets.append(self)

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def close(self):
            self.closed = True
            self.inner.close()

        def send(self, view):
            if b"\r\n\r\n" in emitted:
                self.body_attempts += 1
                if mode == "success":
                    pending = {
                        1: ssl.SSLWantReadError(ssl.SSL_ERROR_WANT_READ, "want read"),
                        2: ssl.SSLWantWriteError(
                            ssl.SSL_ERROR_WANT_WRITE, "want write"
                        ),
                        3: BlockingIOError(errno.EWOULDBLOCK, "would block"),
                    }.get(self.body_attempts)
                    if pending is not None:
                        injected.append(type(pending).__name__)
                        raise pending
                elif mode == "failure" and self.body_attempts == 5:
                    raise BrokenPipeError(
                        errno.EPIPE, "controlled partial-send failure"
                    )
                elif mode == "cancellation" and self.body_attempts == 5:
                    token.cancel()
                    raise BlockingIOError(errno.EWOULDBLOCK, "cancelled while pending")
            count = self.inner.send(view[:23])
            emitted.extend(bytes(view[:count]))
            return count

    # Replace only this transport module's socket dependency. The server keeps
    # using real sockets and observes the actual bytes that reached loopback.
    socket_api = {
        name: getattr(real_socket_module, name)
        for name in dir(real_socket_module)
        if name != "socket"
    }
    monkeypatch.setattr(
        transport, "socket", SimpleNamespace(**socket_api, socket=PartialSocket)
    )
    monkeypatch.setattr(transport, "_PROXIES", {})
    result, failure = None, None
    try:
        try:
            request = Request(
                f"http://127.0.0.1:{server.server_port}/once", data=payload
            )
            with transport.urlopen(
                request, timeout=5, cancellation=token, follow_redirects=False
            ) as response:
                result = response.read()
        except Exception as exc:
            failure = exc

        assert received.wait(1)
        assert requests == ["/once"] and len(sockets) == 1
        assert not token._callbacks
        assert all(sock.closed and sock.inner.fileno() == -1 for sock in sockets)
        sent_body = bytes(emitted).split(b"\r\n\r\n", 1)[1]
        if mode == "success":
            assert failure is None and result == b"ok"
            assert bodies == [payload] and sent_body == payload
            assert injected == [
                "SSLWantReadError",
                "SSLWantWriteError",
                "BlockingIOError",
            ]
        else:
            assert failure is not None and result is None
            assert 0 < len(sent_body) < len(payload)
            assert bodies == [sent_body] and sent_body == payload[: len(sent_body)]
            if mode == "cancellation":
                assert isinstance(failure, transport.HTTPCallCancelled)
            else:
                assert isinstance(failure, (URLError, BrokenPipeError))
    finally:
        token.cancel()
        server.shutdown()
        server.server_close()
        serving.join(timeout=2)
        assert not serving.is_alive()
