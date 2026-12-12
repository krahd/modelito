"""Explicit native Ollama runtime operations with separate mutation boundaries.

Inspection, preparation, downloads and local process lifecycle remain separate
operations. Legacy helpers retain their existing behaviour.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass, field, replace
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

from ._http_deadline import (
    CancellationToken,
    HTTPCallCancelled,
    HTTPConnectRefused,
    _ResolvedAddresses,
    read_ndjson_tail,
    urlopen,
)
from .exceptions import LLMProviderError

__all__ = [
    "CancellationToken",
    "DeletedModel",
    "DownloadCompleted",
    "DownloadEvent",
    "DownloadIdentity",
    "DownloadOperation",
    "DownloadProgress",
    "InstalledModel",
    "PreparedModel",
    "RunningModel",
    "RuntimeCancelledError",
    "RuntimeCloudPolicy",
    "RuntimeDownloadError",
    "RuntimeFailure",
    "RuntimeInspection",
    "RuntimeInstallation",
    "RuntimeInstallPlan",
    "RuntimeLifecycleInspection",
    "RuntimeManager",
    "RuntimeModelOrigin",
    "RuntimeOperationError",
    "RuntimeOwnership",
    "RuntimeReceipt",
    "RuntimeStartResult",
    "RuntimeStopResult",
    "UnloadedModel",
]

_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@+-]*\Z")
_MAX_EVENT_BYTES = 1024 * 1024
_MAX_INVENTORY_BYTES = 8 * 1024 * 1024
_MAX_INSPECTION_BYTES = 1024 * 1024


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
class RunningModel:
    """Provider-reported loaded-model snapshot, not a reservation or readiness guarantee."""

    name: str
    digest: str | None = None
    size_bytes: int | None = None
    size_vram_bytes: int | None = None
    context_length: int | None = None
    expires_at: str | None = None
    remote_model: str | None = None
    remote_host: str | None = None


@dataclass(frozen=True)
class RuntimeCloudPolicy:
    """Provider-reported effective cloud policy, not server authentication."""

    provider: str
    endpoint: str
    application_id: str
    disabled: bool
    source: str | None


@dataclass(frozen=True)
class RuntimeModelOrigin:
    """Remote-alias observations from model metadata, not proof of local weights."""

    provider: str
    endpoint: str
    application_id: str
    model: str
    remote_model: str | None
    remote_host: str | None
    details_remote_model: str | None
    details_remote_host: str | None


@dataclass(frozen=True)
class RuntimeFailure:
    """A content-free failure and an action for the caller to choose explicitly."""

    code: str
    message: str
    action: str
    status_code: int | None = None


@dataclass(frozen=True)
class RuntimeInspection:
    """Read-only protocol and optional model-presence evidence at one endpoint.

    None means unknown, not false. A valid version response is protocol
    consistency evidence, not authentication of the server or its model files.
    Installation, ownership and model readiness are not probed by this method.
    """

    provider: str
    endpoint: str
    application_id: str
    model: str | None = None
    reachable: bool | None = None
    verified_runtime: bool | None = None
    version: str | None = None
    model_present: bool | None = None
    installed_model: InstalledModel | None = None
    failure: RuntimeFailure | None = None
    installed: bool | None = field(default=None, init=False)
    ownership: Literal["unknown"] = field(default="unknown", init=False)
    model_ready: bool | None = field(default=None, init=False)


@dataclass(frozen=True)
class RuntimeInstallation:
    """Local CLI evidence, independent of server availability or readiness."""

    provider: str
    endpoint: str
    application_id: str
    status: Literal["candidate_found", "not_found", "verified", "unknown", "unsupported"]
    executable: str | None = None
    client_version: str | None = None
    failure: RuntimeFailure | None = None


@dataclass(frozen=True)
class RuntimeInstallPlan:
    """Official, user-mediated installation/update steps; never a success receipt."""

    provider: str
    endpoint: str
    application_id: str
    action: Literal["install", "update"]
    platform: str
    status: Literal["awaiting_user", "unsupported"]
    instructions_url: str | None = None
    download_url: str | None = None
    instructions: str = ""
    may_require_privilege: bool | None = None


@dataclass(frozen=True)
class RuntimeReceipt:
    """Recorded launch provenance, never permission to stop a shared service."""

    provider: str
    endpoint: str
    application_id: str
    operation_id: str
    pid: int
    created_at: float
    executable: str
    command: tuple[str, ...]
    schema_version: Literal[1] = field(default=1, init=False)


@dataclass(frozen=True)
class RuntimeOwnership:
    """Receipt and current process evidence; unknown use forbids shutdown."""

    provider: str
    endpoint: str
    application_id: str
    receipt_status: Literal[
        "absent", "invalid", "foreign", "stale", "matched", "unknown"
    ] = "unknown"
    receipt: RuntimeReceipt | None = None
    process_running: bool | None = None
    listener_matches: bool | None = None
    failure: RuntimeFailure | None = None
    shutdown_authority: Literal["unknown"] = field(default="unknown", init=False)


@dataclass(frozen=True)
class RuntimeLifecycleInspection:
    """Read-only direct local protocol and independently observed provenance."""

    provider: str
    endpoint: str
    application_id: str
    inspection: RuntimeInspection
    ownership: RuntimeOwnership


@dataclass(frozen=True)
class RuntimeStartResult:
    """Launch/attach outcome, including the separately bounded failure cleanup."""

    provider: str
    endpoint: str
    application_id: str
    operation_id: str
    disposition: Literal["started", "attached", "failed", "cancelled"]
    inspection: RuntimeInspection | None = None
    ownership: RuntimeOwnership | None = None
    cleanup: Literal["not_needed", "stopped", "unknown"] = "not_needed"
    failure: RuntimeFailure | None = None


@dataclass(frozen=True)
class RuntimeStopResult:
    """Conservative stop assessment; this candidate never signals a service."""

    provider: str
    endpoint: str
    application_id: str
    disposition: Literal[
        "already_stopped", "external_left_running", "ownership_unknown",
        "failed", "cancelled",
    ]
    inspection: RuntimeInspection | None = None
    ownership: RuntimeOwnership | None = None
    failure: RuntimeFailure | None = None


@dataclass(frozen=True)
class PreparedModel:
    """An observed successful warm-up, not a promise of future availability.

    The selected endpoint reported a unique inventory entry without known
    remote-alias metadata and completed one no-prompt warm-up. This does not
    authenticate local weights, reserve the runtime, or establish ownership.
    """

    provider: str
    endpoint: str
    application_id: str
    model: str
    installed_model: InstalledModel
    version: str
    ready: bool = field(default=True, init=False)
    keep_alive: Literal["30m"] = field(default="30m", init=False)


@dataclass(frozen=True)
class UnloadedModel:
    """Observed target absence in running inventory, not exclusive use or future state."""

    provider: str
    endpoint: str
    application_id: str
    model: str
    digest: str
    disposition: Literal["unloaded", "already_absent"]


@dataclass(frozen=True)
class DeletedModel:
    """Observed absence of the confirmed installed tag, not a storage guarantee."""

    provider: str
    endpoint: str
    application_id: str
    model: str
    digest: str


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


# Preserve the original exception identity and existing consumer catch clauses.
RuntimeOperationError = RuntimeDownloadError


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


def _cancellation(value: CancellationToken | None) -> CancellationToken:
    if value is not None and not isinstance(value, CancellationToken):
        raise ValueError("cancellation must be a CancellationToken or None")
    return value if value is not None else CancellationToken()


def _failure(error: RuntimeDownloadError) -> RuntimeFailure:
    messages = {
        "connection_refused": (
            "Every checked local address refused the connection.",
            "Start the selected local runtime explicitly if needed.",
        ),
        "connection": (
            "The connection to the configured Ollama endpoint failed.",
            "Check the endpoint and network connection; start Ollama explicitly if needed.",
        ),
        "timeout": (
            "The runtime operation exceeded its total deadline.",
            "Inspect the endpoint again before explicitly attempting another operation.",
        ),
        "protocol": (
            "The endpoint returned an invalid Ollama protocol response.",
            "Check that the configured endpoint serves the expected Ollama API.",
        ),
        "http": (
            "The endpoint rejected the runtime request.",
            "Check endpoint access and server status before explicitly trying again.",
        ),
        "provider": (
            "Ollama reported a runtime failure.",
            "Inspect the selected model and server diagnostics before explicitly trying again.",
        ),
        "model_missing": (
            "The selected model is absent from this endpoint's inventory.",
            "Select an installed model or explicitly download the selected model.",
        ),
        "model_ambiguous": (
            "The selected model is not unique in this endpoint's inventory.",
            "Resolve the inventory ambiguity before preparing the selected model.",
        ),
        "remote_model": (
            "The selected entry is a remote model alias.",
            "Select a local model; remote or cloud preparation requires a separate explicit flow.",
        ),
        "unverified": (
            "The selected model's warm-up could not be verified.",
            "Inspect the selected model and endpoint before explicitly preparing it again.",
        ),
    }
    message, action = messages.get(
        error.code,
        (
            "The runtime operation failed.",
            "Inspect the endpoint before explicitly trying again.",
        ),
    )
    return RuntimeFailure(error.code, message, action, error.status_code)


def _verify_warmup(native: dict[str, Any], model: str) -> None:
    """Keep the legacy empty-answer load contract without promoting failures."""
    if native.get("done") is not True:
        raise RuntimeOperationError("Ollama warm-up is incomplete", code="unverified")
    actual = _optional_string(native, "model")
    if actual is None or _canonical_model(actual) != _canonical_model(model):
        raise RuntimeOperationError("Ollama warm-up model mismatch", code="unverified")
    if any(
        key in native
        for key in ("message", "tool_calls", "images", "choices", "candidates")
    ):
        raise _protocol("Ollama warm-up returned unsupported channels")
    for key in ("response", "thinking"):
        if key in native and not isinstance(native[key], str):
            raise _protocol("Ollama warm-up returned malformed text")
    # Older documented generate load responses omit the reason. Explicit
    # unload/length/tool/unknown outcomes cannot establish successful loading.
    if "done_reason" in native and native["done_reason"] not in ("load", "stop"):
        raise RuntimeOperationError(
            "Ollama warm-up has an unsuccessful outcome", code="unverified"
        )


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


def _inventory_entries(
    data: dict[str, Any],
) -> Iterator[tuple[dict[str, Any], InstalledModel]]:
    """Validate the shared /api/tags and /api/ps entry fields."""
    entries = data.get("models")
    if not isinstance(entries, list):
        raise _protocol("Ollama inventory must contain a models list")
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
        yield entry, InstalledModel(
            name,
            _optional_string(entry, "digest"),
            _optional_bytes(entry, "size"),
            _optional_string(entry, "remote_model"),
            _remote_host(entry),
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
                strict_ndjson=True,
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
                        try:
                            trailing = read_ndjson_tail(
                                response, lambda: _remaining(deadline, self._cancellation)
                            )
                        except ValueError:
                            raise _protocol("Ollama pull terminal padding exceeds size limit") from None
                        if trailing is not None:
                            _decode_object(trailing)  # Preserve provider-error classification.
                            raise _protocol("Ollama returned a record after pull success")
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

    ``state_dir`` is used only by explicit lifecycle operations. Construction,
    HTTP inspection, preparation and downloads perform no local process work.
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

    def inspect_installation(self) -> RuntimeInstallation:
        """Discover a local CLI candidate without executing it or contacting a server."""
        from ._runtime_installation import inspect_installation

        return inspect_installation(self)

    def plan_installation(
        self, *, action: Literal["install", "update"] = "install",
    ) -> RuntimeInstallPlan:
        """Describe an official interactive workflow without launching or downloading."""
        from ._runtime_installation import plan_installation

        return plan_installation(self, action)

    def verify_installation(
        self, *, expected_executable: str, timeout: float = 5.0,
    ) -> RuntimeInstallation:
        """Explicitly verify the selected CLI's reported client version.

        Reinspect after the user's installer step. The expected path must
        match the current candidate. This is not signature, server readiness
        or installer authenticity verification.
        """
        from ._runtime_installation import verify_installation

        return verify_installation(self, expected_executable, timeout)

    def download_installation_distribution(
        self, plan: RuntimeInstallPlan, *, destination: str | PathLike[str],
        release_version: str, max_bytes: int, confirmed: bool,
        timeout: float = 3600.0, cancellation: CancellationToken | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> str:
        """Fetch an exact official installer asset only after explicit consent.

        The user/application selects an existing destination directory and a
        concrete upper byte budget. Transfer uses only trusted GitHub HTTPS
        origins, a single deadline and bounded reads. Bytes are verified
        against the official release SHA-256 before atomic no-overwrite
        publication. A successful return is an authenticated staged file,
        not installation, permission to execute, OS signing or model readiness.
        """
        from ._runtime_installation import download_installation_distribution

        return download_installation_distribution(
            self, plan, destination, release_version, max_bytes,
            confirmed, timeout, cancellation, on_progress,
        )

    def validate_installation_distribution(
        self, plan: RuntimeInstallPlan, *, artifact: str | PathLike[str],
        release_version: str, timeout: float = 120.0,
        cancellation: CancellationToken | None = None,
    ) -> str:
        """Verify a staged official release asset, without launching or extracting it.

        Fetch the explicitly selected stable release's metadata from the official
        Ollama GitHub repository, then check the local platform asset's size and
        SHA-256. The returned digest is evidence of the observed bytes, not an
        OS signature, an installed binary identity or permission to execute.
        """
        from ._runtime_installation import validate_installation_distribution

        return validate_installation_distribution(
            self, plan, artifact, release_version, timeout, cancellation,
        )

    def handoff_installation_distribution(
        self, plan: RuntimeInstallPlan, *, artifact: str | PathLike[str],
        release_version: str, confirmed: bool, timeout: float = 180.0,
        cancellation: CancellationToken | None = None,
    ) -> RuntimeInstallPlan:
        """Open the verified official native installer only with explicit consent.

        Windows requires a pinned native file/namespace, a valid Authenticode
        signature and verified native suspended-child identity before resume,
        without shell elevation or retry. This
        returns the same awaiting-user plan, never installation or readiness.
        macOS DMGs and Linux archives require the verified manual user step;
        unbound or unavailable native handoff fails closed.
        """
        from ._runtime_installation import handoff_installation_distribution

        return handoff_installation_distribution(
            self, plan, artifact, release_version, confirmed, timeout, cancellation,
        )

    def resume_installation(
        self, plan: RuntimeInstallPlan, *, expected_executable: str,
        release_version: str, user_step_completed: bool, timeout: float = 5.0,
    ) -> RuntimeInstallation:
        """Reinspect and verify an exact CLI version after the user's OS step.

        The original local plan must still match; no installer or automatic
        retry runs. A matching version is CLI evidence, not proof of which
        installer was used, an update transaction or server readiness.
        """
        from ._runtime_installation import resume_installation

        return resume_installation(
            self, plan, expected_executable, release_version, user_step_completed, timeout,
        )

    def inspect_ownership(
        self, *, timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
    ) -> RuntimeOwnership:
        """Read a private receipt and inspect its process without creating files.

        A match records provenance, not exclusive use or shutdown permission.
        Local HTTP loopback origins and an explicit state directory are required.
        """
        from ._runtime_lifecycle import inspect_ownership

        return inspect_ownership(self, timeout=timeout, cancellation=cancellation)

    def inspect_lifecycle(
        self, *, timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
    ) -> RuntimeLifecycleInspection:
        """Inspect direct local protocol and provenance under one budget.

        Checked loopback addresses bypass proxies and redirects. This read-only
        operation never creates files, takes a lock, discovers an executable,
        starts a process or prepares a model. Protocol and ownership failures
        remain separate; cancellation raises RuntimeCancelledError.
        """
        from ._runtime_lifecycle import inspect_lifecycle

        return inspect_lifecycle(self, timeout=timeout, cancellation=cancellation)

    def start(
        self, *, timeout: float = 30.0,
        cancellation: CancellationToken | None = None,
        cleanup_timeout: float = 3.0,
    ) -> RuntimeStartResult:
        """Explicitly attach or launch an installed local Ollama executable.

        Operational failures and cancellation return structured outcomes so
        bounded cleanup uncertainty remains visible. Only the new child of
        this invocation can be cleaned up; an established service is preserved.
        No model is downloaded, loaded, selected or saved.
        """
        from ._runtime_lifecycle import start

        return start(
            self, timeout=timeout, cancellation=cancellation,
            cleanup_timeout=cleanup_timeout,
        )

    def stop(
        self, *, timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
    ) -> RuntimeStopResult:
        """Report why an established service is preserved or already absent.

        This candidate has no observable exclusive shutdown authority and
        therefore never signals an established process, even with a receipt.
        """
        from ._runtime_lifecycle import stop

        return stop(self, timeout=timeout, cancellation=cancellation)

    def download(
        self,
        model: str,
        *,
        timeout: float = 600.0,
        cancellation: CancellationToken | None = None,
    ) -> DownloadOperation:
        """Prepare one pull; network work starts on iteration, never on construction."""
        return DownloadOperation(self, _model(model), _timeout(timeout), cancellation)

    def inspect(
        self,
        model: str | None = None,
        *,
        timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
        use_proxies: bool = True,
    ) -> RuntimeInspection:
        """Read version and optional inventory once, without warming or launching.

        Operational failures are returned as structured evidence. Cancellation
        raises RuntimeCancelledError; invalid arguments raise ValueError before
        network work. Model presence never establishes model readiness.
        Set use_proxies=False for direct version and inventory observations;
        redirects are refused in either mode.
        """
        if type(use_proxies) is not bool:
            raise ValueError("use_proxies must be a boolean")
        selected = _model(model) if model is not None else None
        deadline = time.monotonic() + _timeout(timeout)
        return self._inspect(
            selected, deadline, _cancellation(cancellation), use_proxies=use_proxies
        )

    def _inspect(
        self, model: str | None, deadline: float, cancellation: CancellationToken,
        *, resolved_addresses: _ResolvedAddresses | None = None,
        on_connection: Callable[[tuple[Any, ...]], None] | None = None,
        use_proxies: bool = True,
    ) -> RuntimeInspection:
        snapshot = RuntimeInspection(
            self.provider, self.endpoint, self.application_id, model=model
        )

        def received_response() -> None:
            nonlocal snapshot
            snapshot = replace(snapshot, reachable=True)

        try:
            data = self._request_object(
                "/api/version",
                deadline,
                cancellation,
                limit=_MAX_INSPECTION_BYTES,
                on_response=received_response,
                use_proxies=use_proxies,
                resolved_addresses=resolved_addresses,
                on_connection=on_connection,
            )
            version = _optional_string(data, "version")
            if version is None:
                raise _protocol("Ollama version response has no version")
            snapshot = replace(
                snapshot, reachable=True, verified_runtime=True, version=version
            )
            if model is not None:
                models = self._list_models(
                    deadline, cancellation, use_proxies=use_proxies
                )
                matching = [
                    item
                    for item in models
                    if _canonical_model(item.name) == _canonical_model(model)
                ]
                snapshot = replace(snapshot, model_present=bool(matching))
                if not matching:
                    raise RuntimeOperationError(
                        "Selected model is absent", code="model_missing"
                    )
                if len(matching) != 1:
                    raise RuntimeOperationError(
                        "Selected model is ambiguous", code="model_ambiguous"
                    )
                snapshot = replace(snapshot, installed_model=matching[0])
            _remaining(deadline, cancellation)
            return snapshot
        except Exception as exc:
            error = _map_error(exc)
            cause = exc.reason if isinstance(exc, URLError) else exc
            if resolved_addresses is not None and isinstance(cause, HTTPConnectRefused):
                error = RuntimeOperationError(
                    "Checked local endpoint refused connections", code="connection_refused"
                )
            if isinstance(error, RuntimeCancelledError):
                raise error from None
            if snapshot.verified_runtime is None:
                if error.code in {"http", "protocol", "provider"}:
                    snapshot = replace(snapshot, reachable=True)
                elif error.code in {"connection", "connection_refused"} and snapshot.reachable is None:
                    snapshot = replace(snapshot, reachable=False)
                if error.code == "protocol":
                    snapshot = replace(snapshot, verified_runtime=False)
            return replace(snapshot, failure=_failure(error))

    def prepare(
        self,
        model: str,
        *,
        timeout: float = 120.0,
        cancellation: CancellationToken | None = None,
    ) -> PreparedModel:
        """Explicitly warm one installed model with a single no-prompt request.

        Version, inventory and warm-up share one deadline and cancellation
        token. Known remote aliases are rejected before warming. There is no
        download, process launch, retry, alternate endpoint or readiness cache.
        The legacy keep_alive='30m' policy is preserved explicitly.
        """
        selected = _model(model)
        deadline = time.monotonic() + _timeout(timeout)
        token = _cancellation(cancellation)
        try:
            snapshot = self._inspect(selected, deadline, token)
            if snapshot.failure is not None:
                raise RuntimeOperationError(
                    snapshot.failure.message,
                    code=snapshot.failure.code,
                    status_code=snapshot.failure.status_code,
                )
            installed = snapshot.installed_model
            if installed is None or snapshot.version is None:
                raise RuntimeOperationError(
                    "Model inventory is unverified", code="unverified"
                )
            if installed.remote_model is not None or installed.remote_host is not None:
                raise RuntimeOperationError(
                    "Remote model preparation is unsupported", code="remote_model"
                )
            native = self._request_object(
                "/api/generate",
                deadline,
                token,
                payload={"model": selected, "keep_alive": "30m", "stream": False},
                limit=_MAX_INSPECTION_BYTES,
            )
            _verify_warmup(native, selected)
            _remaining(deadline, token)
            return PreparedModel(
                self.provider,
                self.endpoint,
                self.application_id,
                selected,
                installed,
                snapshot.version,
            )
        except Exception as exc:
            error = _map_error(exc)
            if isinstance(error, RuntimeCancelledError):
                raise error from None
            failure = _failure(error)
            raise RuntimeOperationError(
                f"{failure.message} {failure.action}",
                code=failure.code,
                status_code=failure.status_code,
            ) from None

    def inspect_cloud_policy(
        self,
        *,
        timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
    ) -> RuntimeCloudPolicy:
        """Read one effective /api/status report; no fallback or mutation.

        Missing/invalid evidence raises a runtime protocol/HTTP error rather
        than implying cloud inference is disabled. The source is reported
        text, not an authority grant. This explicit observation uses a direct
        endpoint request without environment proxies or redirects.
        """
        deadline = time.monotonic() + _timeout(timeout)
        token = _cancellation(cancellation)
        try:
            data = self._request_object(
                "/api/status", deadline, token, limit=_MAX_INSPECTION_BYTES,
                use_proxies=False,
            )
            cloud = data.get("cloud")
            if not isinstance(cloud, dict) or type(cloud.get("disabled")) is not bool:
                raise _protocol("Ollama cloud policy evidence is missing or invalid")
            source = _optional_string(cloud, "source")
            if source is not None and len(source) > 64:
                raise _protocol("Ollama cloud policy source exceeds the size limit")
            _remaining(deadline, token)
            return RuntimeCloudPolicy(
                self.provider, self.endpoint, self.application_id,
                cloud["disabled"], source,
            )
        except Exception as exc:
            raise _map_error(exc) from None

    def inspect_model_origin(
        self,
        model: str,
        *,
        timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
    ) -> RuntimeModelOrigin:
        """Read model-origin metadata once; never warm, pull or generate.

        Inspect both top-level and details remote markers. Missing markers are
        unknown observations, not proof that the server is local-only or that
        its model store is immutable. The selected endpoint is contacted
        directly, without proxies, redirects or model fallback.
        """
        selected = _model(model)
        deadline = time.monotonic() + _timeout(timeout)
        token = _cancellation(cancellation)
        try:
            data = self._request_object(
                "/api/show", deadline, token, limit=_MAX_INSPECTION_BYTES,
                payload={"model": selected}, use_proxies=False,
            )
            details = data.get("details")
            if not isinstance(details, dict):
                raise _protocol("Ollama model details are missing or invalid")
            evidence = RuntimeModelOrigin(
                self.provider, self.endpoint, self.application_id, selected,
                _optional_string(data, "remote_model"), _remote_host(data),
                _optional_string(details, "remote_model"), _remote_host(details),
            )
            _remaining(deadline, token)
            return evidence
        except Exception as exc:
            raise _map_error(exc) from None

    def list_models(
        self,
        *,
        timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
        use_proxies: bool = True,
    ) -> tuple[InstalledModel, ...]:
        """Read inventory once; use_proxies=False selects direct transport."""
        if type(use_proxies) is not bool:
            raise ValueError("use_proxies must be a boolean")
        deadline = time.monotonic() + _timeout(timeout)
        try:
            return self._list_models(
                deadline, cancellation or CancellationToken(), use_proxies=use_proxies
            )
        except Exception as exc:
            error = _map_error(exc)
            raise error from None

    def _list_models(
        self, deadline: float, cancellation: CancellationToken, *, use_proxies: bool = True
    ) -> tuple[InstalledModel, ...]:
        data = self._request_object(
            "/api/tags", deadline, cancellation, limit=_MAX_INVENTORY_BYTES,
            use_proxies=use_proxies,
        )
        result = tuple(model for _, model in _inventory_entries(data))
        _remaining(deadline, cancellation)
        return result

    def list_running_models(
        self,
        *,
        timeout: float = 5.0,
        cancellation: CancellationToken | None = None,
        use_proxies: bool = True,
    ) -> tuple[RunningModel, ...]:
        """Read /api/ps once at the selected endpoint; never load or unload.

        A snapshot of loaded models is not an inference-readiness guarantee.
        Missing counters remain None; expiry is preserved as provider text.
        Invalid input fails before I/O, and no fallback or retry is used.
        Set use_proxies=False for a direct observation.
        """
        if type(use_proxies) is not bool:
            raise ValueError("use_proxies must be a boolean")
        deadline = time.monotonic() + _timeout(timeout)
        token = _cancellation(cancellation)
        try:
            return self._list_running_models(deadline, token, use_proxies=use_proxies)
        except Exception as exc:
            raise _map_error(exc) from None

    def _list_running_models(
        self, deadline: float, token: CancellationToken, *, use_proxies: bool = True
    ) -> tuple[RunningModel, ...]:
        data = self._request_object(
            "/api/ps", deadline, token, limit=_MAX_INVENTORY_BYTES,
            use_proxies=use_proxies,
        )
        result = tuple(
            RunningModel(
                model.name,
                model.digest,
                model.size_bytes,
                _optional_bytes(entry, "size_vram"),
                _optional_bytes(entry, "context_length"),
                _optional_string(entry, "expires_at"),
                model.remote_model,
                model.remote_host,
            )
            for entry, model in _inventory_entries(data)
        )
        _remaining(deadline, token)
        return result

    def unload(
        self,
        model: str,
        *,
        expected_digest: str,
        confirm_shared: bool,
        timeout: float = 30.0,
        cancellation: CancellationToken | None = None,
    ) -> UnloadedModel:
        """Explicitly unload one confirmed installed model, then observe absence.

        The caller must warn about shared runtime use and explicitly confirm the
        endpoint, name and previously observed installed digest. Fresh evidence
        guards stale selections but Ollama has no atomic compare-and-unload API.
        Neither a receipt nor an inventory snapshot proves exclusive use.
        This does not delete model files, stop the service, or retry.
        """
        selected = _model(model)
        if not isinstance(expected_digest, str) or not expected_digest.strip():
            raise ValueError("expected_digest must be a previously observed model digest")
        if confirm_shared is not True:
            raise ValueError("Unloading requires explicit confirmation of shared runtime effects")
        deadline = time.monotonic() + _timeout(timeout)
        token = _cancellation(cancellation)

        def relevant(entries: tuple[RunningModel, ...]) -> tuple[RunningModel, ...]:
            return tuple(
                entry for entry in entries
                if _canonical_model(entry.name) == _canonical_model(selected)
                or entry.digest == expected_digest
            )

        try:
            snapshot = self._inspect(selected, deadline, token)
            if snapshot.failure is not None:
                raise RuntimeOperationError(
                    snapshot.failure.message, code=snapshot.failure.code,
                    status_code=snapshot.failure.status_code,
                )
            installed = snapshot.installed_model
            if installed is None or installed.digest != expected_digest:
                raise RuntimeOperationError(
                    "Confirmed model digest is no longer verified", code="target_changed"
                )
            if installed.remote_model is not None or installed.remote_host is not None:
                raise RuntimeOperationError("Remote model unload is unsupported", code="remote_model")
            running = relevant(self._list_running_models(deadline, token))
            if not running:
                _remaining(deadline, token)
                return UnloadedModel(
                    self.provider, self.endpoint, self.application_id,
                    selected, expected_digest, "already_absent",
                )
            if (
                len(running) != 1
                or _canonical_model(running[0].name) != _canonical_model(selected)
                or running[0].digest != expected_digest
            ):
                raise RuntimeOperationError(
                    "Running model identity is changed or ambiguous", code="target_changed"
                )
            if running[0].remote_model is not None or running[0].remote_host is not None:
                raise RuntimeOperationError("Remote model unload is unsupported", code="remote_model")
            native = self._request_object(
                "/api/generate", deadline, token,
                payload={"model": selected, "prompt": "", "keep_alive": 0, "stream": False},
                limit=_MAX_INSPECTION_BYTES,
            )
            actual = _optional_string(native, "model")
            if (
                actual is None
                or _canonical_model(actual) != _canonical_model(selected)
                or native.get("done") is not True
                or native.get("done_reason") != "unload"
                or native.get("response") != ""
                or native.get("thinking", "") != ""
                or any(key in native for key in ("message", "tool_calls", "images", "choices", "candidates"))
            ):
                raise RuntimeOperationError(
                    "Ollama unload acknowledgement is unverified", code="unverified"
                )
            if relevant(self._list_running_models(deadline, token)):
                raise RuntimeOperationError(
                    "Target absence in running inventory is unverified", code="unverified"
                )
            _remaining(deadline, token)
            return UnloadedModel(
                self.provider, self.endpoint, self.application_id,
                selected, expected_digest, "unloaded",
            )
        except Exception as exc:
            # An error after request delivery is ambiguous. Never retry or
            # substitute another target, and never claim server cancellation.
            raise _map_error(exc) from None

    def delete(
        self,
        model: str,
        *,
        expected_digest: str,
        confirm_shared: bool,
        timeout: float = 30.0,
        cancellation: CancellationToken | None = None,
    ) -> DeletedModel:
        """Delete one confirmed installed tag, then verify its observed absence.

        Refuse a running target or a running alias with the same digest. Never
        unload automatically. A fresh digest check reduces stale-target risk,
        but the server offers no atomic compare-and-delete or exclusive lease.
        The result does not establish reclaimed disk space or future absence.
        """
        selected = _model(model)
        if not isinstance(expected_digest, str) or not expected_digest.strip():
            raise ValueError("expected_digest must be a previously observed model digest")
        if confirm_shared is not True:
            raise ValueError("Deletion requires explicit confirmation of shared storage effects")
        deadline = time.monotonic() + _timeout(timeout)
        token = _cancellation(cancellation)

        try:
            snapshot = self._inspect(selected, deadline, token)
            if snapshot.failure is not None:
                raise RuntimeOperationError(
                    snapshot.failure.message, code=snapshot.failure.code,
                    status_code=snapshot.failure.status_code,
                )
            installed = snapshot.installed_model
            if installed is None or installed.digest != expected_digest:
                raise RuntimeOperationError(
                    "Confirmed model digest is no longer verified", code="target_changed"
                )
            if installed.remote_model is not None or installed.remote_host is not None:
                raise RuntimeOperationError("Remote model deletion is unsupported", code="remote_model")
            running = self._list_running_models(deadline, token)
            if any(
                _canonical_model(entry.name) == _canonical_model(selected)
                or entry.digest == expected_digest for entry in running
            ):
                raise RuntimeOperationError(
                    "A matching model is running; explicitly resolve shared use first",
                    code="model_running",
                )
            # The extra inventory observation narrows the stale-target window
            # after checking running models, without claiming atomicity.
            matching = [
                entry for entry in self._list_models(deadline, token)
                if _canonical_model(entry.name) == _canonical_model(selected)
            ]
            if len(matching) != 1 or matching[0] != installed:
                raise RuntimeOperationError(
                    "Confirmed installed target changed", code="target_changed"
                )
            acknowledgement = self._request_object(
                "/api/delete", deadline, token, payload={"model": installed.name},
                limit=_MAX_INSPECTION_BYTES, method="DELETE", allow_empty=True,
            )
            if acknowledgement:
                raise RuntimeOperationError(
                    "Ollama deletion acknowledgement is unverified", code="unverified"
                )
            if any(
                _canonical_model(entry.name) == _canonical_model(selected)
                for entry in self._list_models(deadline, token)
            ):
                raise RuntimeOperationError(
                    "Target absence in installed inventory is unverified", code="unverified"
                )
            _remaining(deadline, token)
            return DeletedModel(
                self.provider, self.endpoint, self.application_id, selected, expected_digest
            )
        except Exception as exc:
            # A delivered deletion can have taken effect even on a lost reply.
            # Do not retry, infer cancellation, or mutate another model.
            raise _map_error(exc) from None

    def _request_object(
        self,
        path: str,
        deadline: float,
        cancellation: CancellationToken,
        *,
        limit: int,
        payload: dict[str, Any] | None = None,
        method: Literal["DELETE"] | None = None,
        allow_empty: bool = False,
        use_proxies: bool = True,
        on_response: Callable[[], None] | None = None,
        resolved_addresses: _ResolvedAddresses | None = None,
        on_connection: Callable[[tuple[Any, ...]], None] | None = None,
    ) -> dict[str, Any]:
        """One bounded native JSON request using the existing shared transport."""
        headers = {"Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            self.endpoint + path,
            data=(
                json.dumps(payload, allow_nan=False).encode("utf-8")
                if payload is not None
                else None
            ),
            headers=headers,
            method=method or ("GET" if payload is None else "POST"),
        )
        direct = (
            {"use_proxies": False, "resolved_addresses": resolved_addresses,
             "on_connection": on_connection}
            if resolved_addresses is not None
            else ({} if use_proxies else {"use_proxies": False})
        )
        with urlopen(
            request,
            timeout=_remaining(deadline, cancellation),
            cancellation=cancellation,
            follow_redirects=False,
            **direct,
        ) as response:
            if on_response is not None:
                on_response()
            if response.status != 200:
                raise _protocol("Ollama runtime response requires HTTP 200")
            declared_length = response.getheader("Content-Length")
            expected_length = None
            if declared_length is not None:
                try:
                    if not re.fullmatch(r"[0-9]+", declared_length.strip()):
                        raise ValueError
                    expected_length = int(declared_length)
                except ValueError:
                    raise _protocol(
                        "Ollama returned an invalid response length"
                    ) from None
                if expected_length > limit:
                    raise _protocol("Ollama runtime response exceeds the size limit")
            body = response.read(limit + 1)
            _remaining(deadline, cancellation)
            if expected_length is not None and len(body) != expected_length:
                raise _protocol("Ollama runtime response body is incomplete")
        if len(body) > limit:
            raise _protocol("Ollama runtime response exceeds the size limit")
        result = {} if allow_empty and not body else _decode_object(body)
        _remaining(deadline, cancellation)
        return result
