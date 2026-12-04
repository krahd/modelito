"""Private HTTP transport with a wall-clock deadline, including partial reads."""

from contextlib import contextmanager
import http.client
import math
import ipaddress
import queue
import socket
import ssl
import threading
import time
from typing import Callable
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    build_opener,
    getproxies,
)

# Match urllib's cached default opener: do not repeat OS proxy discovery per request.
_PROXIES = getproxies()
# HTTPSHandler otherwise reloads the trust store even for plain HTTP requests.
# Share an immutable verified context, as urllib's cached default opener does.
_TLS_CONTEXT = ssl.create_default_context()
_TLS_CONTEXT.set_alpn_protocols(["http/1.1"])


class HTTPCallCancelled(InterruptedError):
    """The client stopped waiting; server-side cancellation is unconfirmed."""


class CancellationToken:
    """Thread-safe, cooperative cancellation without a polling thread.

    Cancellation closes registered transports. It does not establish whether a
    server received a request or stopped processing it.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = False
        self._callbacks: set[Callable[[], None]] = set()

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def cancel(self) -> None:
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            callbacks = tuple(self._callbacks)
            self._callbacks.clear()
        for callback in callbacks:
            callback()

    def _register(self, callback: Callable[[], None]) -> Callable[[], None]:
        with self._lock:
            cancelled = self._cancelled
            if not cancelled:
                self._callbacks.add(callback)
        if cancelled:
            callback()

        def unregister():
            with self._lock:
                self._callbacks.discard(callback)

        return unregister


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@contextmanager
def urlopen(url, timeout=60.0, *, cancellation=None, follow_redirects=True):
    """Open one request with a total deadline and optional cancellation.

    Existing callers retain urllib's redirect behaviour. Strict callers can
    refuse redirects to preserve the explicitly selected endpoint.
    """
    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and positive")
    deadline = time.monotonic() + timeout
    expired = threading.Event()
    lock = threading.Lock()
    sockets = []

    def interrupt(*, timed_out=False):
        with lock:
            if timed_out:
                expired.set()
            for sock in sockets:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                # Closing also prevents a not-yet-connected socket from being
                # connected after cancellation raced with its registration.
                if not timed_out:
                    sock.close()

    def expire():
        interrupt(timed_out=True)

    def remaining():
        if cancellation is not None and cancellation.cancelled:
            raise HTTPCallCancelled("HTTP request cancelled by the client")
        budget = deadline - time.monotonic()
        if expired.is_set() or budget <= 0:
            raise TimeoutError("HTTP request deadline exceeded")
        return budget

    def create_connection(address, timeout=None, source_address=None, **kwargs):
        host, port = address
        # System DNS calls have no cancellation API. Bound the caller's wait;
        # the daemon resolver owns no request socket and cannot send a POST.
        try:
            ipaddress.ip_address(host)
        except ValueError:
            resolved = queue.Queue(maxsize=1)

            def publish(value):
                try:
                    resolved.put_nowait(value)
                except queue.Full:
                    pass

            def resolve():
                try:
                    publish(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM))
                except Exception as exc:
                    publish(exc)

            unregister_dns = (
                cancellation._register(
                    lambda: publish(HTTPCallCancelled("HTTP DNS wait cancelled"))
                )
                if cancellation is not None
                else lambda: None
            )
            threading.Thread(target=resolve, daemon=True).start()
            try:
                addresses = resolved.get(timeout=remaining())
            except queue.Empty as exc:
                raise TimeoutError("HTTP DNS deadline exceeded") from exc
            finally:
                unregister_dns()
            if isinstance(addresses, Exception):
                raise addresses
        else:
            addresses = socket.getaddrinfo(
                host, port, 0, socket.SOCK_STREAM, 0, socket.AI_NUMERICHOST
            )
        error = None
        for family, kind, proto, _, target in addresses:
            budget = remaining()
            sock = socket.socket(family, kind, proto)
            with lock:
                sockets.append(sock)
            try:
                sock.settimeout(min(budget, remaining()))
                if source_address:
                    sock.bind(source_address)
                sock.connect(target)
                remaining()
                return sock
            except OSError as exc:
                sock.close()
                error = exc
        if error is not None:
            raise error
        raise OSError("No addresses for HTTP endpoint")

    class Connection(http.client.HTTPConnection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._create_connection = create_connection

    class TLSConnection(http.client.HTTPSConnection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._create_connection = create_connection

        def connect(self):
            http.client.HTTPConnection.connect(self)
            server_hostname = self._tunnel_host or self.host
            with lock:
                self.sock = self._context.wrap_socket(
                    self.sock,
                    server_hostname=server_hostname,
                    do_handshake_on_connect=False,
                )
                sockets.append(self.sock)
            self.sock.settimeout(remaining())
            self.sock.do_handshake()
            remaining()

    class HTTP(HTTPHandler):
        def http_open(self, request):
            return self.do_open(Connection, request)

    class HTTPS(HTTPSHandler):
        def https_open(self, request):
            return self.do_open(TLSConnection, request, context=self._context)

    timer = threading.Timer(timeout, expire)
    timer.daemon = True
    unregister = (
        cancellation._register(interrupt) if cancellation is not None else lambda: None
    )
    timer.start()
    try:
        remaining()
        handlers = [ProxyHandler(_PROXIES), HTTP(), HTTPS(context=_TLS_CONTEXT)]
        if not follow_redirects:
            handlers.append(_NoRedirect())
        with build_opener(*handlers).open(url, timeout=timeout) as response:
            yield response
            remaining()
    except Exception as exc:
        if cancellation is not None and cancellation.cancelled:
            raise HTTPCallCancelled("HTTP request cancelled by the client") from exc
        if expired.is_set() or time.monotonic() >= deadline:
            raise TimeoutError("HTTP request deadline exceeded") from exc
        raise
    finally:
        unregister()
        timer.cancel()
        timer.join()
