"""Explicit native Ollama downloads and endpoint-bound inventory.

This initial runtime facade implements only download and inventory. It does not
install software, launch processes, select models, or manage process ownership.
Legacy administration helpers retain their existing behaviour.
"""

from __future__ import annotations

from collections.abc import Generator, Iterator
from dataclasses import dataclass, field
import json
import math
from os import PathLike
from pathlib import Path
import re
import threading
import time
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request
from uuid import uuid4

from ._http_deadline import CancellationToken, HTTPCallCancelled, urlopen
from .exceptions import LLMProviderError

__all__ = [
    "CancellationToken",
    "DownloadCompleted",
    "DownloadEvent",
    "DownloadIdentity",
    "DownloadOperation",
    "DownloadProgress",
    "InstalledModel",
    "RuntimeCancelledError",
    "RuntimeDownloadError",
    "RuntimeManager",
]

_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@+-]*\Z")
_MAX_EVENT_BYTES = 1024 * 1024
_MAX_INVENTORY_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class DownloadIdentity:
    provider: str
    endpoint: str
    model: str
    operation_id: str
    application_id: str


@dataclass(frozen=True)
class InstalledModel:
    """An inventory entry, which may refer to remote weights or an Ollama alias.

    Inventory presence does not authenticate local model files. Remote metadata
    is preserved as reported; this type never authorises an inference request.
    """

    name: str
    digest: str | None = None
    size_bytes: int | None = None
    remote_model: str | None = None
    remote_host: str | None = None


@dataclass(frozen=True)
class DownloadProgress:
    """One provider update; byte counts refer to its layer, never the whole model.

    Missing counts and missing layer identity remain unknown. In particular,
    zero bytes is not used to represent an unknown total.
    """

    identity: DownloadIdentity
    status: str
    layer_digest: str | None = None
    completed_bytes: int | None = None
    total_bytes: int | None = None
    kind: Literal["progress"] = field(default="progress", init=False)


@dataclass(frozen=True)
class DownloadCompleted:
    """Provider success followed by verified inventory at the same endpoint.

    This establishes inventory presence, not authenticated local model weights.
    Inspect ``installed_model`` for reported remote/cloud alias metadata.
    """

    identity: DownloadIdentity
    installed_model: InstalledModel
    kind: Literal["completed"] = field(default="completed", init=False)


DownloadEvent = DownloadProgress | DownloadCompleted


class RuntimeDownloadError(LLMProviderError):
    """A failed runtime operation, with no implicit retry or fallback."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        identity: DownloadIdentity | None = None,
        status_code: int | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.identity = identity
        self.status_code = status_code


class RuntimeCancelledError(RuntimeDownloadError):
    """Client cancellation; whether the server stopped is unknown."""

    server_cancellation: Literal["unknown"] = "unknown"

    def __init__(self, identity: DownloadIdentity | None = None):
        super().__init__(
            "Runtime operation cancelled by the client",
            code="cancelled",
            identity=identity,
        )


def _timeout(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("timeout must be finite and positive")
    try:
        value = float(value)
    except (OverflowError, TypeError, ValueError):
        raise ValueError("timeout must be finite and positive") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError("timeout must be finite and positive")
    return value


def _remaining(deadline: float, cancellation: CancellationToken) -> float:
    if cancellation.cancelled:
        raise RuntimeCancelledError()
    value = deadline - time.monotonic()
    if value <= 0:
        raise RuntimeDownloadError(
            "Runtime operation deadline exceeded", code="timeout"
        )
    return value


def _model(value: Any) -> str:
    if not isinstance(value, str) or not _MODEL_NAME.fullmatch(value):
        raise ValueError("model must be a non-empty Ollama model identifier")
    return value


def _canonical_model(value: str) -> str:
    if ":" not in value.rsplit("/", 1)[-1] and "@" not in value:
        return value + ":latest"
    return value


def _protocol(message: str) -> RuntimeDownloadError:
    return RuntimeDownloadError(message, code="protocol")


def _optional_string(obj: dict[str, Any], key: str) -> str | None:
    if key not in obj:
        return None
    value = obj[key]
    if not isinstance(value, str) or not value.strip():
        raise _protocol(f"Ollama {key} must be a non-empty string")
    return value


def _optional_bytes(obj: dict[str, Any], key: str) -> int | None:
    if key not in obj:
        return None
    value = obj[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _protocol(f"Ollama {key} must be a non-negative integer")
    return value


def _remote_host(obj: dict[str, Any]) -> str | None:
    value = _optional_string(obj, "remote_host")
    if value is None:
        return None
    try:
        parsed = urlsplit(value)
        if (
            any(char.isspace() for char in value)
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (parsed.port is not None and not 1 <= parsed.port <= 65535)
            or parsed.netloc.endswith(":")
        ):
            raise ValueError
    except ValueError:
        raise _protocol(
            "Ollama remote_host must be an HTTP(S) URL without credentials, query or fragment"
        ) from None
    return value


def _decode_object(body: bytes) -> dict[str, Any]:
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError("non-finite JSON number")

    try:
        value = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=invalid_constant,
        )
    except (ValueError, UnicodeError):
        raise _protocol("Ollama returned invalid JSON") from None
    if not isinstance(value, dict):
        raise _protocol("Ollama returned a non-object response")
    if "error" in value:
        raise RuntimeDownloadError("Ollama reported a runtime error", code="provider")
    return value


def _map_error(
    exc: Exception, identity: DownloadIdentity | None = None
) -> RuntimeDownloadError:
    if isinstance(exc, RuntimeDownloadError):
        exc.identity = identity
        return exc
    if isinstance(exc, HTTPCallCancelled):
        return RuntimeCancelledError(identity)
    if isinstance(exc, HTTPError):
        code = exc.code
        exc.close()
        return RuntimeDownloadError(
            f"Ollama returned HTTP {code}",
            code="http",
            identity=identity,
            status_code=code,
        )
    if isinstance(exc, TimeoutError) or (
        isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)
    ):
        return RuntimeDownloadError(
            "Runtime operation deadline exceeded", code="timeout", identity=identity
        )
    return RuntimeDownloadError(
        "Ollama runtime transport failed", code="connection", identity=identity
    )


class DownloadOperation(Iterator[DownloadEvent]):
    """A lazy download with its own state and cancellation lifetime.

    Use a context manager, or call ``close()`` when leaving iteration early.
    ``cancel()`` can be called from another thread and interrupts blocked reads.
    The total deadline starts on first iteration and includes consumer pauses.
    A completed result is stable: later cancellation does not revoke it.
    """

    def __init__(
        self,
        manager: RuntimeManager,
        model: str,
        timeout: float,
        cancellation: CancellationToken | None,
    ):
        self.identity = DownloadIdentity(
            manager.provider,
            manager.endpoint,
            model,
            uuid4().hex,
            manager.application_id,
        )
        self.result: DownloadCompleted | None = None
        self.last_event: DownloadEvent | None = None
        self.error: RuntimeDownloadError | None = None
        self.state: Literal[
            "pending",
            "running",
            "verifying",
            "completed",
            "failed",
            "cancelled",
            "closed",
        ] = "pending"
        self._manager = manager
        self._timeout = timeout
        self._cancellation = CancellationToken()
        self._lock = threading.RLock()
        self._next_lock = threading.Lock()
        self._iterator = self._run()
        self._unregister = (
            cancellation._register(self.cancel) if cancellation else lambda: None
        )

    def __iter__(self) -> DownloadOperation:
        return self

    def __next__(self) -> DownloadEvent:
        if self.state == "closed":
            raise StopIteration
        if not self._next_lock.acquire(blocking=False):
            raise RuntimeError("Consume a download operation from one thread at a time")
        try:
            return next(self._iterator)
        finally:
            self._next_lock.release()

    def __enter__(self) -> DownloadOperation:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def cancel(self) -> None:
        with self._lock:
            if self.state in {"completed", "failed", "closed"}:
                return
            self._cancellation.cancel()
            self.state = "cancelled"

    def close(self) -> None:
        with self._lock:
            if self.state not in {"completed", "failed", "closed"}:
                self._cancellation.cancel()
                self.state = "closed"
            self._unregister()
        if self._next_lock.acquire(blocking=False):
            try:
                self._iterator.close()
            finally:
                self._next_lock.release()
        # A concurrently blocked next() is interrupted by cancellation and owns
        # its cleanup; never call generator.close() while it is executing.

    def _run(self) -> Generator[DownloadEvent, None, None]:
        deadline = time.monotonic() + self._timeout
        try:
            _remaining(deadline, self._cancellation)
            self.state = "running"
            request = Request(
                self.identity.endpoint + "/api/pull",
                data=json.dumps({"model": self.identity.model, "stream": True}).encode(
                    "utf-8"
                ),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/x-ndjson, application/json",
                },
                method="POST",
            )
            with urlopen(
                request,
                timeout=_remaining(deadline, self._cancellation),
                cancellation=self._cancellation,
                follow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise _protocol("Ollama pull requires HTTP 200")
                while True:
                    _remaining(deadline, self._cancellation)
                    line = response.readline(_MAX_EVENT_BYTES + 1)
                    _remaining(deadline, self._cancellation)
                    if not line:
                        raise _protocol("Ollama pull ended without a success event")
                    if len(line) > _MAX_EVENT_BYTES:
                        raise _protocol("Ollama pull event exceeds the size limit")
                    event = _decode_object(line)
                    status = _optional_string(event, "status")
                    if status is None:
                        raise _protocol("Ollama pull event has no status")
                    digest = _optional_string(event, "digest")
                    completed = _optional_bytes(event, "completed")
                    total = _optional_bytes(event, "total")
                    if (
                        completed is not None
                        and total is not None
                        and completed > total
                    ):
                        raise _protocol("Ollama completed bytes exceed the layer total")
                    if status == "success":
                        break
                    progress = DownloadProgress(
                        self.identity, status, digest, completed, total
                    )
                    self.last_event = progress
                    yield progress

            self.state = "verifying"
            models = self._manager._list_models(deadline, self._cancellation)
            matching = [
                item
                for item in models
                if _canonical_model(item.name) == _canonical_model(self.identity.model)
            ]
            if len(matching) != 1:
                raise RuntimeDownloadError(
                    "Downloaded model was not uniquely verified in endpoint inventory",
                    code="unverified",
                )
            with self._lock:
                _remaining(deadline, self._cancellation)
                completed_event = DownloadCompleted(self.identity, matching[0])
                self.result = completed_event
                self.last_event = completed_event
                self.state = "completed"
                self._unregister()
            # Both HTTP contexts have closed before a terminal result escapes.
            yield completed_event
        except GeneratorExit:
            if self.result is None:
                self.state = "closed"
            raise
        except Exception as exc:
            error = _map_error(exc, self.identity)
            self.error = error
            if self.state != "closed":
                self.state = (
                    "cancelled"
                    if isinstance(error, RuntimeCancelledError)
                    else "failed"
                )
            raise error from None
        finally:
            self._unregister()


class RuntimeManager:
    """An explicit endpoint and application identity; construction has no I/O.

    Only native Ollama inventory and downloads are implemented here. ``state_dir``
    is reserved for subsequent ownership operations and is not created or read.
    A local executable is neither discovered nor required for these operations.
    """

    def __init__(
        self,
        *,
        provider: str = "ollama",
        endpoint: str,
        application_id: str,
        state_dir: str | PathLike[str] | None = None,
    ):
        if provider != "ollama":
            raise ValueError(
                "This runtime facade currently supports provider='ollama' only"
            )
        if not isinstance(endpoint, str) or any(char.isspace() for char in endpoint):
            raise ValueError("endpoint must be an explicit HTTP(S) base URL")
        parsed = urlsplit(endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "endpoint must be an HTTP(S) base URL without credentials, query or fragment"
            )
        port = parsed.port
        if (port is not None and not 1 <= port <= 65535) or parsed.netloc.endswith(":"):
            raise ValueError("endpoint must use a valid TCP port")
        host = parsed.hostname
        if ":" in host:
            host = f"[{host}]"
        if port is not None and port != (443 if parsed.scheme == "https" else 80):
            host += f":{port}"
        if not isinstance(application_id, str) or not application_id.strip():
            raise ValueError("application_id must be a non-empty string")
        self._provider = provider
        self._endpoint = urlunsplit(
            (parsed.scheme, host, parsed.path.rstrip("/"), "", "")
        )
        self._application_id = application_id
        self._state_dir = Path(state_dir) if state_dir is not None else None

    @property
    def provider(self) -> str:
        return self._provider

    @property
    def endpoint(self) -> str:
        return self._endpoint

    @property
    def application_id(self) -> str:
        return self._application_id

    @property
    def state_dir(self) -> Path | None:
        return self._state_dir

    def download(
        self,
        model: str,
        *,
        timeout: float = 600.0,
        cancellation: CancellationToken | None = None,
    ) -> DownloadOperation:
        """Prepare one pull; network work starts on iteration, never on construction."""
        return DownloadOperation(self, _model(model), _timeout(timeout), cancellation)

    def list_models(
        self,
        *,
        timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
    ) -> tuple[InstalledModel, ...]:
        """Read this endpoint's inventory once, without CLI or endpoint fallback."""
        deadline = time.monotonic() + _timeout(timeout)
        try:
            return self._list_models(deadline, cancellation or CancellationToken())
        except Exception as exc:
            error = _map_error(exc)
            raise error from None

    def _list_models(
        self, deadline: float, cancellation: CancellationToken
    ) -> tuple[InstalledModel, ...]:
        request = Request(
            self.endpoint + "/api/tags",
            headers={"Accept": "application/json"},
            method="GET",
        )
        with urlopen(
            request,
            timeout=_remaining(deadline, cancellation),
            cancellation=cancellation,
            follow_redirects=False,
        ) as response:
            if response.status != 200:
                raise _protocol("Ollama inventory requires HTTP 200")
            body = response.read(_MAX_INVENTORY_BYTES + 1)
            _remaining(deadline, cancellation)
        if len(body) > _MAX_INVENTORY_BYTES:
            raise _protocol("Ollama inventory exceeds the size limit")
        data = _decode_object(body)
        entries = data.get("models")
        if not isinstance(entries, list):
            raise _protocol("Ollama inventory must contain a models list")
        result = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise _protocol("Ollama model inventory entry must be an object")
            name = _optional_string(entry, "name")
            model = _optional_string(entry, "model")
            if name is None and model is None:
                raise _protocol("Ollama model inventory entry has no name")
            if (
                name is not None
                and model is not None
                and _canonical_model(name) != _canonical_model(model)
            ):
                raise _protocol("Ollama model inventory names disagree")
            try:
                name = _model(name if name is not None else model)
            except ValueError:
                raise _protocol("Ollama returned an invalid model name") from None
            result.append(
                InstalledModel(
                    name,
                    _optional_string(entry, "digest"),
                    _optional_bytes(entry, "size"),
                    _optional_string(entry, "remote_model"),
                    _remote_host(entry),
                )
            )
        _remaining(deadline, cancellation)
        return tuple(result)
