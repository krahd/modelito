"""Private HTTP transport with a wall-clock deadline, including partial reads."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import errno
import http.client
import io
import math
import ipaddress
import queue
import select
import socket
import ssl
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urlsplit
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

# An explicit, context-local acceptance boundary, not a change to legacy defaults.
_DIRECT_ORIGIN: ContextVar[tuple[str, str | None, int | None] | None] = ContextVar(
    "modelito_direct_origin", default=None,
)


@contextmanager
def _direct_origin(endpoint: str):
    """Fence this synchronous acceptance run to its prevalidated local origin."""
    parsed = urlsplit(endpoint)
    token = _DIRECT_ORIGIN.set((parsed.scheme, parsed.hostname, parsed.port))
    try:
        yield
    finally:
        _DIRECT_ORIGIN.reset(token)


class HTTPCallCancelled(InterruptedError):
    """The client stopped waiting; server-side cancellation is unconfirmed."""


class HTTPConnectRefused(ConnectionRefusedError):
    """Every address in a checked direct endpoint refused the connection."""


@dataclass(frozen=True)
class _ResolvedAddresses:
    host: str
    port: int
    addresses: tuple[tuple[Any, ...], ...]


def _resolve_addresses(host, port, remaining, cancellation=None):
    """Bound the DNS wait; a detached resolver cannot issue a request."""
    remaining()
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

        unregister = (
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
            unregister()
        if isinstance(addresses, Exception):
            raise addresses
    else:
        addresses = socket.getaddrinfo(
            host, port, 0, socket.SOCK_STREAM, 0, socket.AI_NUMERICHOST
        )
    remaining()
    return _ResolvedAddresses(host, port, tuple(addresses))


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


def read_ndjson_tail(
    response: Any, remaining: Callable[[], float], *, max_bytes: int = 64 * 1024
) -> bytes | None:
    """After a semantic terminal record, require bounded HTTP-body completion.

    Return the first contradictory non-whitespace record for route-specific
    error handling. Do not drain after a contradiction. A fixed-length
    HTTPResponse.readline can return EOF without raising IncompleteRead;
    check its remaining declared length explicitly. For chunked responses,
    avoid readline's peek path, which can suppress IncompleteRead. Keep the
    original deadline.
    """
    if type(max_bytes) is not int or not 0 <= max_bytes <= 64 * 1024:
        raise ValueError("Invalid terminal padding bound")
    budget = max_bytes
    if getattr(response, "chunked", False):
        pending = bytearray()
        while True:
            remaining()
            piece = response.read1(min(8192, budget + 1))
            remaining()
            if not piece:
                # readline/peek can suppress IncompleteRead and close the
                # connection. Only an observed zero chunk and complete
                # trailer can attest chunked completion.
                if not getattr(response, "_strict_chunk_complete", False):
                    raise http.client.IncompleteRead(b"")
                return bytes(pending) if pending.strip(b" \t\r\n") else None
            budget -= len(piece)
            if budget < 0:
                raise ValueError("NDJSON terminal padding exceeds size limit")
            pending.extend(piece)
            while (end := pending.find(b"\n")) >= 0:
                line = bytes(pending[:end + 1])
                del pending[:end + 1]
                if line.strip(b" \t\r\n"):
                    return line
    while True:
        remaining()
        line = response.readline(budget + 1)
        remaining()
        if not line:
            if response.length not in (None, 0):
                raise http.client.IncompleteRead(b"", response.length)
            return None
        budget -= len(line)
        if budget < 0:
            raise ValueError("NDJSON terminal padding exceeds size limit")
        if line.strip(b" \t\r\n"):
            return line


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class _AllowlistedHTTPSRedirect(HTTPRedirectHandler):
    """Check each HTTPS release redirect before a new network request."""

    def __init__(self, hosts: frozenset[str]):
        self._hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not isinstance(newurl, str) or any(
            ord(char) < 33 or ord(char) == 127 for char in newurl
        ):
            raise ValueError("Invalid distribution redirect")
        target = urlsplit(newurl)
        if (
            target.scheme != "https" or target.hostname not in self._hosts
            or target.username is not None or target.password is not None
            or target.port not in (None, 443)
        ):
            raise ValueError("Distribution redirect is outside trusted HTTPS origins")
        return super().redirect_request(req, fp, code, msg, headers, newurl)



@contextmanager
def urlopen(
    url, timeout=60.0, *, cancellation=None, follow_redirects=True,
    use_proxies=True, resolved_addresses=None, on_connection=None,
    strict_ndjson=False, allowed_redirect_hosts=None, return_http_errors=False,
):
    """Open one request with a total deadline and optional cancellation.

    Existing callers retain urllib's redirect behaviour. Strict callers can
    refuse redirects to preserve the explicitly selected endpoint. Local
    lifecycle operations disable proxies and supply checked, frozen addresses
    bound to the original host and port. Strict NDJSON callers additionally
    require a complete chunk trailer terminator. Default HTTP behaviour is
    unchanged.
    """
    direct_origin = _DIRECT_ORIGIN.get()
    if direct_origin is not None:
        target = urlsplit(url if isinstance(url, str) else url.full_url)
        if (target.scheme, target.hostname, target.port) != direct_origin:
            raise ValueError("Request outside the accepted direct origin")
        use_proxies = False
        follow_redirects = False
    if allowed_redirect_hosts is not None:
        if (
            not isinstance(allowed_redirect_hosts, frozenset)
            or not allowed_redirect_hosts
            or any(not isinstance(host, str) or host != host.lower()
                   for host in allowed_redirect_hosts)
            or follow_redirects is not True or use_proxies is not False
            or resolved_addresses is not None
        ):
            raise ValueError("Strict release redirects require direct HTTPS transport")
        initial = urlsplit(url if isinstance(url, str) else url.full_url)
        if (
            initial.scheme != "https" or initial.hostname not in allowed_redirect_hosts
            or initial.username is not None or initial.password is not None
            or initial.port not in (None, 443)
        ):
            raise ValueError("Distribution request is outside trusted HTTPS origins")
    if resolved_addresses is not None and (
        not isinstance(resolved_addresses, _ResolvedAddresses)
        or use_proxies is not False
        or follow_redirects is not False
    ):
        raise ValueError("Frozen HTTP addresses require direct, non-redirected transport")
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

    def wait_for_socket(sock, *, writing=False):
        # On Windows, closing a socket from another thread need not wake the
        # select inside a blocking recv. Short waits observe cancellation even
        # when the peer keeps its connection open after our shutdown.
        while True:
            interval = min(remaining(), 0.05)
            readable, writable, exceptional = select.select(
                [] if writing else [sock], [sock] if writing else [], [sock], interval
            )
            remaining()
            if readable or writable or exceptional:
                return

    def socket_call(sock, operation, *, writing=False):
        # Try the operation before select: TLS may already have decoded bytes
        # buffered even when the underlying TCP socket is not readable.
        while True:
            remaining()
            try:
                result = operation()
            except ssl.SSLWantReadError:
                wait_for_socket(sock)
            except ssl.SSLWantWriteError:
                wait_for_socket(sock, writing=True)
            except (BlockingIOError, InterruptedError):
                wait_for_socket(sock, writing=writing)
            else:
                remaining()
                return result

    class ResponseReader(io.RawIOBase):
        def __init__(self, sock):
            super().__init__()
            self._sock = sock
            self._owner = None
            # Retain socket lifetime using the public makefile contract. Read
            # directly below: retrying a timed-out SocketIO poisons its buffer.
            self._owner = sock.makefile("rb", buffering=0)
            sock.setblocking(False)

        def readable(self):
            return True

        def fileno(self):
            if self._owner is None:
                raise ValueError("HTTP response has no socket owner")
            return self._owner.fileno()

        def readinto(self, buffer):
            if self.closed:
                raise ValueError("Read from closed HTTP response")
            if not buffer:
                return 0
            return socket_call(self._sock, lambda: self._sock.recv_into(buffer))

        def close(self):
            if not self.closed:
                try:
                    if self._owner is not None:
                        self._owner.close()
                finally:
                    super().close()

    class ResponseSocket:
        def __init__(self, sock):
            self._sock = sock

        def makefile(self, mode):
            if mode != "rb":
                raise ValueError("HTTP response requires a binary reader")
            return io.BufferedReader(ResponseReader(self._sock))

    class Response(http.client.HTTPResponse):
        def __init__(self, sock, *args, **kwargs):
            super().__init__(
                ResponseSocket(sock) if cancellation is not None else sock,
                *args, **kwargs,
            )

        _strict_chunk_complete = False

        def begin(self):
            super().begin()
            if not strict_ndjson:
                return
            # The stdlib silently treats invalid Content-Length and
            # unsupported Transfer-Encoding as close-delimited bodies.
            # Reject ambiguous framing before consuming any terminal record.
            # A malformed field name can make the email header parser stop
            # recognising later framing fields. Do not mistake that for an
            # intentionally close-delimited response.
            if self.headers.defects:
                raise http.client.IncompleteRead(b"")
            lengths = self.headers.get_all("Content-Length", [])
            encodings = self.headers.get_all("Transfer-Encoding", [])
            if encodings:
                if (
                    lengths or len(encodings) != 1
                    or encodings[0].strip(" \t").lower() != "chunked"
                    or not self.chunked
                ):
                    raise http.client.IncompleteRead(b"")
            elif lengths:
                value = lengths[0].strip(" \t")
                # RFC 9110 permits rejection of duplicate or combined lengths,
                # even when identical; avoid the stdlib's first-value choice.
                if (
                    len(lengths) != 1 or not value.isascii() or not value.isdecimal()
                    or self.length is None
                ):
                    raise http.client.IncompleteRead(b"")

        def _get_chunk_left(self):
            if strict_ndjson and self.chunk_left == 0:
                # The stdlib discards any two bytes here. A strict route
                # requires the actual delimiter before the next chunk.
                if self._safe_read(2) != b"\r\n":
                    raise http.client.IncompleteRead(b"")
                self.chunk_left = None
            return super()._get_chunk_left()

        def _read_next_chunk_size(self):
            if not strict_ndjson:
                return super()._read_next_chunk_size()
            budget = 64 * 1024
            line = self.fp.readline(budget + 1)
            size = line[:-2].partition(b";")[0]
            if (
                len(line) > budget or not line.endswith(b"\r\n")
                or not size or any(char not in b"0123456789abcdefABCDEF" for char in size)
            ):
                raise http.client.IncompleteRead(b"")
            return int(size, 16)

        def _read_and_discard_trailer(self):
            if not strict_ndjson:
                return super()._read_and_discard_trailer()
            # http.client accepts EOF after the zero chunk as a compatibility
            # concession. The strict NDJSON routes require the final CRLF.
            budget = 64 * 1024
            while budget > 0:
                line = self.fp.readline(budget + 1)
                if not line.endswith(b"\r\n") or len(line) > budget:
                    raise http.client.IncompleteRead(b"")
                budget -= len(line)
                if line == b"\r\n":
                    self._strict_chunk_complete = True
                    return
            raise http.client.IncompleteRead(b"")

    class SendSocket:
        def __init__(self, sock):
            self._sock = sock

        def sendall(self, data):
            # Advance only by the known sent count. Retrying builtin sendall
            # after a timeout could duplicate a partly transmitted request.
            self._sock.setblocking(False)
            view = memoryview(data).cast("B")
            while view:
                sent = socket_call(
                    self._sock, lambda: self._sock.send(view), writing=True
                )
                if sent == 0:
                    raise ConnectionError("HTTP socket closed during send")
                view = view[sent:]

    class CancellableConnection:
        response_class = Response

        def send(self, data):
            if cancellation is None:
                return super().send(data)
            if self.sock is None:
                if self.auto_open:
                    self.connect()
                else:
                    raise http.client.NotConnected()
            original = self.sock
            self.sock = SendSocket(original)
            try:
                # Retain stdlib body iteration, encoding and audit behaviour.
                return super().send(data)
            finally:
                self.sock = original

    def create_connection(address, timeout=None, source_address=None, **kwargs):
        host, port = address
        if resolved_addresses is not None:
            if host != resolved_addresses.host or port != resolved_addresses.port:
                raise ValueError("Frozen HTTP addresses do not match the request origin")
            addresses = resolved_addresses.addresses
        else:
            addresses = _resolve_addresses(host, port, remaining, cancellation).addresses
        error = None
        all_refused = bool(addresses)
        for family, kind, proto, _, target in addresses:
            budget = remaining()
            sock = socket.socket(family, kind, proto)
            with lock:
                sockets.append(sock)
            try:
                if source_address:
                    sock.bind(source_address)
                if cancellation is None:
                    sock.settimeout(min(budget, remaining()))
                    sock.connect(target)
                else:
                    sock.setblocking(False)
                    remaining()
                    result = sock.connect_ex(target)
                    pending = {
                        getattr(errno, name)
                        for name in (
                            "EINPROGRESS", "EWOULDBLOCK", "EALREADY", "EINTR",
                            "WSAEWOULDBLOCK", "WSAEINPROGRESS", "WSAEALREADY",
                        )
                        if hasattr(errno, name)
                    }
                    if result in pending:
                        wait_for_socket(sock, writing=True)
                        result = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                    if result:
                        raise OSError(result, "HTTP connection failed")
                remaining()
                if on_connection is not None:
                    on_connection(sock.getpeername())
                return sock
            except OSError as exc:
                sock.close()
                error = exc
                all_refused = all_refused and exc.errno in {
                    errno.ECONNREFUSED, getattr(errno, "WSAECONNREFUSED", 10061)
                }
        if error is not None:
            if resolved_addresses is not None and all_refused:
                raise HTTPConnectRefused(errno.ECONNREFUSED, "Direct endpoint refused connections") from None
            raise error
        raise OSError("No addresses for HTTP endpoint")

    class Connection(CancellableConnection, http.client.HTTPConnection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._create_connection = create_connection

    class TLSConnection(CancellableConnection, http.client.HTTPSConnection):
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
            if cancellation is None:
                self.sock.settimeout(remaining())
                self.sock.do_handshake()
            else:
                self.sock.setblocking(False)
                socket_call(self.sock, self.sock.do_handshake)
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
        handlers = [
            ProxyHandler(_PROXIES if use_proxies else {}),
            HTTP(), HTTPS(context=_TLS_CONTEXT),
        ]
        if not follow_redirects:
            handlers.append(_NoRedirect())
        elif allowed_redirect_hosts is not None:
            handlers.append(_AllowlistedHTTPSRedirect(allowed_redirect_hosts))
        try:
            response = build_opener(*handlers).open(url, timeout=timeout)
        except HTTPError as error:
            if not return_http_errors:
                raise
            # Read optional diagnostics under the same deadline as the request.
            response = error
        with response:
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
