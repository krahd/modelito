"""Bounded Ollama process provenance; no established-service shutdown authority.

HTTP and detached process mechanics are shared with existing implementations.
Only this invocation's unpublished child may be cleaned up on startup failure.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, replace
import errno
import hashlib
import importlib
import ipaddress
import json
import math
import os
from pathlib import Path
import socket
import stat
import threading
import time
from typing import Any, NoReturn
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from ._http_deadline import HTTPCallCancelled, _resolve_addresses
from ._strict_json import loads
from ._windows_private_state import (
    WindowsPrivateHandleEvidence,
    WindowsPrivateObjectAbsent,
    WindowsPrivateStateError,
    open_windows_private_root,
    publish_windows_private_receipt,
    read_windows_private_receipt,
    retire_windows_private_receipt,
    try_windows_private_lock,
)
from .runtime import (
    RuntimeCancelledError,
    RuntimeFailure,
    RuntimeInspection,
    RuntimeLifecycleInspection,
    RuntimeManager,
    RuntimeOperationError,
    RuntimeOwnership,
    RuntimeReceipt,
    RuntimeStartResult,
    RuntimeStopResult,
    _cancellation,
    _failure,
    _remaining,
    _timeout,
)

_MAX_RECEIPT_BYTES = 64 * 1024
_MESSAGES = {
    "unsupported_endpoint": (
        "Local process operations require an HTTP loopback origin.",
        "Use a numeric loopback address or literal localhost without a URL path; manage other servers externally.",
    ),
    "resolution": (
        "The selected local endpoint could not be resolved unambiguously to loopback addresses.",
        "Check the local resolver or select an explicit numeric loopback endpoint.",
    ),
    "unsupported_permissions": (
        "Private lifecycle state cannot be verified on this platform.",
        "Manage the service externally if private native state cannot be established.",
    ),
    "private_state": (
        "The lifecycle state directory or file is not private and usable.",
        "Choose a private directory owned by the current user; do not reuse symlinks or shared files.",
    ),
    "receipt_invalid": (
        "The lifecycle receipt is invalid or does not identify this endpoint.",
        "Inspect the state directory before starting another service; no recorded PID was signalled.",
    ),
    "receipt_write": (
        "The new runtime's private receipt could not be committed.",
        "Check the state directory and the reported child cleanup result before retrying.",
    ),
    "process_inspection_unavailable": (
        "Required local process identity inspection is unavailable.",
        "Provide the optional psutil capability and permission to inspect the child, or manage the service externally.",
    ),
    "not_installed": (
        "No usable installed Ollama executable was found.",
        "Install Ollama explicitly or use an already running endpoint; this operation does not install software.",
    ),
    "installation_unknown": (
        "The installed Ollama executable could not be established.",
        "Inspect the local CLI locations and permissions before retrying; no alternative launch was attempted.",
    ),
    "existing_process": (
        "A recorded process is still running or its identity is uncertain.",
        "Inspect that process before starting another service; the existing process was preserved.",
    ),
    "launch": (
        "The selected local Ollama executable could not be started.",
        "Check executable and bind permissions at the exact configured endpoint; no alternate port was tried.",
    ),
    "child_exited": (
        "The new Ollama child exited before readiness was verified.",
        "Inspect local service diagnostics before explicitly trying another start.",
    ),
    "process_identity": (
        "The new child no longer has the expected process identity.",
        "Inspect the child and the reported cleanup outcome; no unrelated process was signalled.",
    ),
    "listener_identity": (
        "The protocol response could not be attributed to the new child's listening socket.",
        "Inspect the configured endpoint and the reported cleanup outcome before retrying.",
    ),
    "shutdown_authority_unknown": (
        "Exclusive shutdown authority is unknown; the service was preserved.",
        "Manage established service shutdown externally after coordinating with its users.",
    ),
    "cancelled": (
        "The lifecycle operation was cancelled.",
        "Inspect the reported cleanup outcome and endpoint before starting another operation.",
    ),
    "operation_failed": (
        "The local lifecycle operation failed.",
        "Inspect the configured endpoint, local permissions and cleanup outcome before retrying.",
    ),
}


def _problem(code: str) -> RuntimeFailure:
    message, action = _MESSAGES[code]
    return RuntimeFailure(code, message, action)


class _LifecycleFailure(Exception):
    def __init__(self, failure: RuntimeFailure):
        super().__init__(failure.message)
        self.failure = failure


def _raise(code: str) -> NoReturn:
    raise _LifecycleFailure(_problem(code))


def _as_failure(error: Exception) -> RuntimeFailure:
    if isinstance(error, _LifecycleFailure):
        return error.failure
    if isinstance(error, WindowsPrivateStateError):
        return _problem("private_state")
    if isinstance(error, (RuntimeCancelledError, HTTPCallCancelled)):
        return _problem("cancelled")
    if isinstance(error, RuntimeOperationError):
        return _failure(error)
    if isinstance(error, TimeoutError):
        return _failure(RuntimeOperationError("Lifecycle deadline exceeded", code="timeout"))
    return _problem("operation_failed")


def _arguments(manager, timeout, cancellation):
    duration = _timeout(timeout)
    token = _cancellation(cancellation)
    if manager.state_dir is None or not manager.state_dir.is_absolute():
        raise ValueError("Local lifecycle operations require an explicit absolute state_dir")
    try:
        identifier = manager.application_id.encode("utf-8")
    except UnicodeError:
        raise ValueError("Lifecycle application_id must be valid UTF-8 without NUL, up to 1024 bytes") from None
    if b"\0" in identifier or len(identifier) > 1024:
        raise ValueError("Lifecycle application_id must be valid UTF-8 without NUL, up to 1024 bytes")
    return time.monotonic() + duration, token


def _target(manager, deadline, token):
    parsed = urlsplit(manager.endpoint)
    if parsed.scheme != "http" or parsed.path or not parsed.hostname:
        _raise("unsupported_endpoint")
    host, port = parsed.hostname, parsed.port or 80
    if host != "localhost":
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            _raise("unsupported_endpoint")
        if not address.is_loopback or "%" in host:
            _raise("unsupported_endpoint")
    try:
        resolved = _resolve_addresses(
            host, port, lambda: _remaining(deadline, token), token
        )
    except (RuntimeCancelledError, HTTPCallCancelled, TimeoutError, RuntimeOperationError):
        raise
    except Exception:
        _raise("resolution")
    if not resolved.addresses:
        _raise("resolution")
    for family, kind, _proto, _name, target in resolved.addresses:
        try:
            local = ipaddress.ip_address(target[0])
            valid = (
                family in {socket.AF_INET, socket.AF_INET6}
                and kind == socket.SOCK_STREAM and local.is_loopback
                and target[1] == port and "%" not in target[0]
                and (len(target) == 2 or (len(target) == 4 and target[3] == 0))
            )
        except (ValueError, TypeError, IndexError):
            valid = False
        if not valid:
            _raise("resolution")
    bind_host = f"[{host}]" if ":" in host else host
    # OLLAMA_HOST has a different absent-port default from HTTP. Make the same
    # canonical HTTP origin explicit, including port 80, without substituting it.
    return resolved, f"http://{bind_host}:{port}"


def _pause(deadline, token, interval=0.05):
    event = threading.Event()
    unregister = token._register(event.set)
    try:
        event.wait(min(interval, _remaining(deadline, token)))
    finally:
        unregister()
    _remaining(deadline, token)


def _key(manager):
    return hashlib.sha256(f"{manager.provider}\0{manager.endpoint}".encode()).hexdigest()


def _private(info, *, directory=False):
    kind_ok = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if (
        not kind_ok or info.st_uid != os.geteuid() or info.st_mode & 0o077
        or (not directory and info.st_nlink != 1)
    ):
        _raise("private_state")


@contextmanager
def _directory(manager, *, create=False):
    # chmod does not establish a private Windows DACL. Do not claim portability
    # until a bounded ACL implementation and native validation exist.
    if not _supports_private_state():
        _raise("unsupported_permissions")
    path = manager.state_dir
    assert path is not None
    try:
        if create:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        before = path.lstat()
    except FileNotFoundError:
        if create:
            _raise("private_state")
        yield None
        return
    except OSError:
        _raise("private_state")
    _private(before, directory=True)
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        _raise("private_state")
    try:
        actual = os.fstat(descriptor)
        _private(actual, directory=True)
        if (actual.st_dev, actual.st_ino) != (before.st_dev, before.st_ino):
            _raise("private_state")
        yield descriptor
    finally:
        os.close(descriptor)


def _supports_private_state():
    return os.name == "posix"


@dataclass
class _WindowsLifecycleState:
    # This is a held native directory, never a POSIX descriptor or path.
    # Publication evidence belongs only to this invocation under its lock.
    handle: int
    publication: tuple[str, bytes, WindowsPrivateHandleEvidence] | None = None
    observation: tuple[bytes, WindowsPrivateHandleEvidence] | None = None


@contextmanager
def _windows_start_directory(manager, *, create=False):
    """Create a verified private Windows root for an explicit start."""
    if os.name != "nt" or create is not True:
        _raise("unsupported_permissions")
    with open_windows_private_root(str(manager.state_dir), initialize=True) as (handle, _):
        yield _WindowsLifecycleState(handle)


@contextmanager
def _windows_observation_directory(manager, *, create=False):
    """Observe a private Windows root; absence differs from unsafe state."""
    if os.name != "nt" or create is not False:
        _raise("unsupported_permissions")
    with ExitStack() as stack:
        try:
            handle, _ = stack.enter_context(open_windows_private_root(
                str(manager.state_dir), read_only=True,
            ))
        except WindowsPrivateObjectAbsent:
            yield None
        else:
            yield _WindowsLifecycleState(handle)


@contextmanager
def _windows_lock(manager, directory, deadline, token):
    # Retry only observed native lock contention, using the existing lifecycle
    # budget. Never retry an initialization collision, ACL or release failure.
    with ExitStack() as stack:
        while True:
            _remaining(deadline, token)
            try:
                stack.enter_context(try_windows_private_lock(
                    directory.handle, _key(manager) + ".lock", initialize=True,
                ))
            except WindowsPrivateStateError as exc:
                if exc.code != "lock_busy":
                    raise
                _pause(deadline, token)
            else:
                break
        _remaining(deadline, token)
        yield


def _open_private(name, directory, *, create=False):
    flags = os.O_RDWR | os.O_CREAT if create else os.O_RDONLY
    descriptor = os.open(
        name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory
    )
    try:
        _private(os.fstat(descriptor))
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@contextmanager
def _lock(manager, directory, deadline, token):
    if isinstance(directory, _WindowsLifecycleState):
        with _windows_lock(manager, directory, deadline, token):
            yield
        return
    import fcntl

    try:
        descriptor = _open_private(_key(manager) + ".lock", directory, create=True)
    except OSError:
        _raise("private_state")
    try:
        while True:
            _remaining(deadline, token)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in {errno.EAGAIN, errno.EACCES}:
                    _raise("private_state")
                _pause(deadline, token)
        yield
    finally:
        # Retain the lock inode. Unlinking it could let another caller acquire
        # a different inode while a participant still holds the original lock.
        os.close(descriptor)


def _receipt(data, manager):
    expected = {
        "provider", "endpoint", "application_id", "operation_id", "pid",
        "created_at", "executable", "command", "schema_version",
    }
    if not isinstance(data, dict) or set(data) != expected:
        raise ValueError
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError
    if data["provider"] != manager.provider or data["endpoint"] != manager.endpoint:
        raise ValueError
    for key in ("application_id", "operation_id", "executable"):
        if not isinstance(data[key], str) or not data[key].strip() or "\0" in data[key]:
            raise ValueError
    if UUID(data["operation_id"]).hex != data["operation_id"]:
        raise ValueError
    if type(data["pid"]) is not int or data["pid"] <= 0:
        raise ValueError
    created = data["created_at"]
    if isinstance(created, bool) or not isinstance(created, (int, float)) or not math.isfinite(created) or created <= 0:
        raise ValueError
    command = data["command"]
    if (
        not isinstance(command, list) or len(command) != 2
        or not all(isinstance(item, str) and item and "\0" not in item for item in command)
        or command[1] != "serve" or not Path(data["executable"]).is_absolute()
        or not Path(command[0]).is_absolute()
    ):
        raise ValueError
    return RuntimeReceipt(
        data["provider"], data["endpoint"], data["application_id"],
        data["operation_id"], data["pid"], float(created), data["executable"], tuple(command),
    )


def _read_receipt(manager, directory):
    if directory is None:
        return None
    if isinstance(directory, _WindowsLifecycleState):
        directory.observation = None
        try:
            body, evidence = read_windows_private_receipt(directory.handle, _key(manager) + ".json")
        except WindowsPrivateObjectAbsent:
            return None
        except WindowsPrivateStateError:
            _raise("private_state")
        receipt = _receipt(loads(body), manager)
        directory.observation = (body, evidence)
        return receipt
    descriptor = _open_private(_key(manager) + ".json", directory)
    with os.fdopen(descriptor, "rb") as source:
        body = source.read(_MAX_RECEIPT_BYTES + 1)
    if len(body) > _MAX_RECEIPT_BYTES:
        raise ValueError
    return _receipt(loads(body), manager)


def _psutil():
    try:
        module = importlib.import_module("psutil")
        if not callable(module.Process):
            raise ImportError
        return module
    except (ImportError, AttributeError):
        _raise("process_inspection_unavailable")


def _fields(process):
    created, executable, command = process.create_time(), process.exe(), process.cmdline()
    if (
        isinstance(created, bool) or not isinstance(created, (int, float))
        or not math.isfinite(created) or created <= 0
        or not isinstance(executable, str) or not Path(executable).is_absolute()
        or not isinstance(command, list) or not command
        or not all(isinstance(part, str) for part in command)
    ):
        _raise("process_identity")
    return float(created), executable, tuple(command)


def _same(process, receipt):
    return process.is_running() and _fields(process) == (
        receipt.created_at, receipt.executable, receipt.command
    ) and process.is_running()


def _listening(process, resolved, actual_peer=None):
    targets = (
        {(ipaddress.ip_address(actual_peer[0]), actual_peer[1])}
        if actual_peer is not None else
        {(ipaddress.ip_address(item[4][0]), item[4][1]) for item in resolved.addresses}
    )
    for connection in process.net_connections(kind="tcp"):
        local = connection.laddr
        if connection.status == "LISTEN" and local:
            if (ipaddress.ip_address(local[0]), local[1]) in targets:
                return True
    return False


def _observe(manager, directory, resolved, deadline, token, *, actual_peer=None, require_peer=False):
    result = RuntimeOwnership(manager.provider, manager.endpoint, manager.application_id)
    _remaining(deadline, token)
    try:
        receipt = _read_receipt(manager, directory)
    except FileNotFoundError:
        receipt = None
    except _LifecycleFailure as exc:
        return replace(result, receipt_status="invalid", failure=exc.failure)
    except Exception:
        return replace(result, receipt_status="invalid", failure=_problem("receipt_invalid"))
    if receipt is None:
        return replace(result, receipt_status="absent")
    result = replace(result, receipt=receipt)
    try:
        module = _psutil()
        try:
            process = module.Process(receipt.pid)
            running = process.is_running()
        except module.NoSuchProcess:
            running = False
        if not running:
            return replace(result, receipt_status="stale", process_running=False)
        if not _same(process, receipt):
            return replace(result, receipt_status="stale", process_running=True)
        # A protocol observation without a unique peer cannot establish which
        # process answered. Standalone ownership inspection has no such claim.
        listener = None if require_peer and actual_peer is None else _listening(process, resolved, actual_peer)
        _remaining(deadline, token)
        return replace(
            result, receipt_status=("matched" if receipt.application_id == manager.application_id else "foreign"),
            process_running=True, listener_matches=listener,
        )
    except (RuntimeCancelledError, RuntimeOperationError):
        raise
    except Exception:
        return replace(result, failure=_problem("process_inspection_unavailable"))


def inspect_ownership(manager: RuntimeManager, *, timeout, cancellation):
    return _inspect_ownership(manager, timeout=timeout, cancellation=cancellation,
                             directory_context=_windows_observation_directory if os.name == "nt" else _directory)


def _inspect_ownership(manager: RuntimeManager, *, timeout, cancellation, directory_context):
    deadline, token = _arguments(manager, timeout, cancellation)
    try:
        resolved, _ = _target(manager, deadline, token)
        with directory_context(manager) as directory:
            result = _observe(manager, directory, resolved, deadline, token)
        _remaining(deadline, token)
        return result
    except (RuntimeCancelledError, HTTPCallCancelled):
        raise RuntimeCancelledError() from None
    except Exception as exc:
        return RuntimeOwnership(
            manager.provider, manager.endpoint, manager.application_id, failure=_as_failure(exc)
        )


def inspect_lifecycle(manager: RuntimeManager, *, timeout, cancellation):
    return _inspect_lifecycle(manager, timeout=timeout, cancellation=cancellation,
                             directory_context=_windows_observation_directory if os.name == "nt" else _directory)


def _inspect_lifecycle(manager: RuntimeManager, *, timeout, cancellation, directory_context):
    deadline, token = _arguments(manager, timeout, cancellation)
    identity = manager.provider, manager.endpoint, manager.application_id
    inspection = RuntimeInspection(*identity)
    ownership = RuntimeOwnership(*identity)

    def publish(protocol, provenance):
        try:
            _remaining(deadline, token)
        except RuntimeCancelledError:
            raise
        except RuntimeOperationError as exc:
            provenance = replace(provenance, failure=_as_failure(exc))
        return RuntimeLifecycleInspection(*identity, protocol, provenance)

    try:
        resolved, _ = _target(manager, deadline, token)
    except (RuntimeCancelledError, HTTPCallCancelled):
        raise RuntimeCancelledError() from None
    except Exception as exc:
        failure = _as_failure(exc)
        return publish(
            replace(inspection, failure=failure), replace(ownership, failure=failure)
        )
    # Read the actual local origin, never a proxy-selected service. A successful
    # protocol response remains useful even when private-state capability is
    # unavailable; it never implies process ownership or permission to stop.
    peers: list[tuple[Any, ...]] = []
    inspection = manager._inspect(
        None, deadline, token, resolved_addresses=resolved, on_connection=peers.append
    )
    try:
        _remaining(deadline, token)
        with directory_context(manager) as directory:
            ownership = _observe(
                manager, directory, resolved, deadline, token,
                actual_peer=peers[0] if len(peers) == 1 else None,
                require_peer=inspection.verified_runtime is True,
            )
        _remaining(deadline, token)
    except (RuntimeCancelledError, HTTPCallCancelled):
        raise RuntimeCancelledError() from None
    except Exception as exc:
        ownership = replace(ownership, failure=_as_failure(exc))
    return publish(inspection, ownership)


def _write_receipt(manager, directory, receipt):
    temporary = f"{_key(manager)}.{receipt.operation_id}.tmp"
    descriptor = None
    published = False
    try:
        body = json.dumps(asdict(receipt), allow_nan=False, sort_keys=True).encode("utf-8")
        if len(body) > _MAX_RECEIPT_BYTES:
            _raise("receipt_write")
        _receipt(loads(body), manager)
        if isinstance(directory, _WindowsLifecycleState):
            evidence = publish_windows_private_receipt(
                directory.handle, _key(manager) + ".json", body,
            )
            directory.publication = (receipt.operation_id, body, evidence)
            return
        _check_directory(manager, directory)
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600, dir_fd=directory,
        )
        _private(os.fstat(descriptor))
        with os.fdopen(descriptor, "wb", closefd=False) as target:
            target.write(body)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, _key(manager) + ".json", src_dir_fd=directory, dst_dir_fd=directory)
        published = True
        os.fsync(directory)
        _check_directory(manager, directory)
    except Exception:
        _raise("receipt_write")
    finally:
        if descriptor is not None:
            try:
                # Never remove a name we failed to create, a replacement,
                # or a name reintroduced after successful publication.
                if not published:
                    opened = os.fstat(descriptor)
                    current = os.stat(temporary, dir_fd=directory, follow_symlinks=False)
                    _private(opened)
                    _private(current)
                    if (opened.st_dev, opened.st_ino) == (current.st_dev, current.st_ino):
                        os.unlink(temporary, dir_fd=directory)
            except (OSError, _LifecycleFailure):
                # Uncertain temporary objects remain private and untouched.
                pass
            finally:
                os.close(descriptor)


def _check_directory(manager, descriptor):
    current, opened = manager.state_dir.lstat(), os.fstat(descriptor)
    _private(current, directory=True)
    if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
        _raise("private_state")


def _retire_receipt(manager, directory, operation_id):
    try:
        if isinstance(directory, _WindowsLifecycleState):
            published = directory.publication
            # Never retire an old receipt or an uncertain publication, even if
            # its operation id matches. Compare the exact acknowledged object
            # and bytes on a native exclusive handle before disposition.
            if published is not None and published[0] == operation_id:
                retire_windows_private_receipt(
                    directory.handle, _key(manager) + ".json",
                    expected_body=published[1], expected_evidence=published[2],
                )
                directory.publication = None
            return
        receipt = _read_receipt(manager, directory)
        if receipt is not None and receipt.operation_id == operation_id:
            os.unlink(_key(manager) + ".json", dir_fd=directory)
            os.fsync(directory)
    except Exception:
        # A stale receipt cannot authorise signals; preserve it on uncertainty.
        pass


def _windows_retire_stale(manager, directory, ownership, module, deadline, token):
    """Under the start lock, retire only exact dead same-app provenance."""
    receipt = ownership.receipt
    observed = directory.observation
    if (
        ownership.receipt_status != "stale" or ownership.process_running is not False
        or ownership.failure is not None or receipt is None
        or receipt.application_id != manager.application_id or observed is None
    ):
        _raise("existing_process")
    _remaining(deadline, token)
    # Refuse a reused/live PID or an inspection failure; never signal it.
    try:
        if module.Process(receipt.pid).is_running():
            _raise("existing_process")
    except module.NoSuchProcess:
        pass
    _remaining(deadline, token)
    name = _key(manager) + ".json"
    retire_windows_private_receipt(
        directory.handle, name, expected_body=observed[0], expected_evidence=observed[1],
    )
    directory.observation = None
    _remaining(deadline, token)
    # Disposition/handle close alone is not proof of absence.
    try:
        read_windows_private_receipt(directory.handle, name)
    except WindowsPrivateObjectAbsent:
        return
    _raise("private_state")


def _cleanup(child, process, receipt, timeout):
    if child is None:
        return "not_needed"
    deadline = time.monotonic() + timeout
    grace_deadline = time.monotonic() + timeout / 2
    try:
        if child.poll() is not None:
            return "stopped"
        if process is None or receipt is None or not _same(process, receipt):
            return "unknown"
        process.terminate()
        while child.poll() is None and time.monotonic() < grace_deadline:
            time.sleep(min(0.02, max(0.0, grace_deadline - time.monotonic())))
        if child.poll() is not None:
            return "stopped"
        if time.monotonic() >= deadline or not _same(process, receipt):
            return "unknown"
        process.kill()
        while child.poll() is None and time.monotonic() < deadline:
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
        return "stopped" if child.poll() is not None else "unknown"
    except Exception:
        return "unknown"


def start(manager: RuntimeManager, *, timeout, cancellation, cleanup_timeout):
    return _start(manager, timeout=timeout, cancellation=cancellation,
                  cleanup_timeout=cleanup_timeout, directory_context=_windows_start_directory if os.name == "nt" else _directory)


def _start(manager: RuntimeManager, *, timeout, cancellation, cleanup_timeout, directory_context):
    deadline, token = _arguments(manager, timeout, cancellation)
    cleanup_timeout = _timeout(cleanup_timeout)
    operation_id = uuid4().hex
    result = RuntimeStartResult(
        manager.provider, manager.endpoint, manager.application_id, operation_id, "failed"
    )
    child = process = receipt = None
    cleanup_done = False

    def fail(error):
        nonlocal result, cleanup_done
        cleanup = result.cleanup if cleanup_done else _cleanup(child, process, receipt, cleanup_timeout)
        cleanup_done = True
        if child is not None and result.ownership is not None:
            result = replace(result, ownership=replace(
                result.ownership,
                process_running=False if cleanup == "stopped" else None,
                listener_matches=None,
            ))
        # A release/cleanup error must not replace the primary cancellation or
        # protocol failure. Cleanup is attempted at most once.
        failure = result.failure or _as_failure(error)
        result = replace(
            result, disposition="cancelled" if failure.code == "cancelled" else "failed",
            cleanup=cleanup, failure=failure,
        )
        return result

    def perform(directory, resolved, bind_target):
        nonlocal result, child, process, receipt
        attachment_peers: list[tuple[Any, ...]] = []
        inspection = manager._inspect(
            None, deadline, token, resolved_addresses=resolved, on_connection=attachment_peers.append
        )
        ownership = _observe(
            manager, directory, resolved, deadline, token,
            actual_peer=attachment_peers[0] if len(attachment_peers) == 1 else None,
            require_peer=inspection.verified_runtime is True,
        )
        result = replace(result, inspection=inspection, ownership=ownership)
        if inspection.verified_runtime is True and inspection.failure is None:
            _remaining(deadline, token)
            return replace(result, disposition="attached")
        if inspection.failure is None or inspection.failure.code != "connection_refused":
            raise _LifecycleFailure(inspection.failure or _problem("operation_failed"))
        if ownership.receipt_status in {"invalid", "unknown"} or ownership.process_running is True:
            _raise("existing_process")
        # Windows permits only a verified dead same-application receipt to
        # proceed towards guarded retirement. Foreign or uncertain state stays.
        windows_stale = isinstance(directory, _WindowsLifecycleState) and ownership.receipt_status != "absent"
        if windows_stale and (
            ownership.receipt is None or ownership.receipt.application_id != manager.application_id
            or ownership.process_running is not False or ownership.failure is not None
        ):
            _raise("existing_process")
        module = _psutil()
        from .ollama_service import _spawn_ollama_serve

        _remaining(deadline, token)
        installation = manager.inspect_installation()
        _remaining(deadline, token)
        if installation.status == "not_found":
            _raise("not_installed")
        if installation.status != "candidate_found" or not installation.executable:
            _raise("installation_unknown")
        command = installation.executable
        if windows_stale:
            _windows_retire_stale(manager, directory, ownership, module, deadline, token)
        _remaining(deadline, token)
        try:
            child = _spawn_ollama_serve(command, bind_target)
        except Exception:
            _raise("launch")
        # Capture the direct child's identity before observing
        # cancellation, so cleanup can remain attributable to it.
        process = module.Process(child.pid)
        created, executable, arguments = _fields(process)
        receipt = RuntimeReceipt(
            manager.provider, manager.endpoint, manager.application_id, operation_id,
            child.pid, created, executable, arguments,
        )
        if executable != command or arguments != (command, "serve"):
            _raise("process_identity")
        result = replace(result, ownership=RuntimeOwnership(
            manager.provider, manager.endpoint, manager.application_id, receipt=receipt
        ))
        while True:
            _remaining(deadline, token)
            if child.poll() is not None:
                _raise("child_exited")
            if not _same(process, receipt):
                _raise("process_identity")
            peers: list[tuple[Any, ...]] = []
            inspection = manager._inspect(
                None, deadline, token, resolved_addresses=resolved, on_connection=peers.append
            )
            result = replace(result, inspection=inspection)
            if inspection.verified_runtime is True and inspection.failure is None:
                if len(peers) != 1 or not _listening(process, resolved, peers[0]):
                    _raise("listener_identity")
                if not _same(process, receipt) or child.poll() is not None:
                    _raise("process_identity")
                _remaining(deadline, token)
                _write_receipt(manager, directory, receipt)
                _remaining(deadline, token)
                ownership = RuntimeOwnership(
                    manager.provider, manager.endpoint, manager.application_id,
                    receipt_status="matched", receipt=receipt,
                    process_running=True, listener_matches=True,
                )
                return replace(result, disposition="started", ownership=ownership)
            if inspection.failure is None or inspection.failure.code != "connection_refused":
                raise _LifecycleFailure(inspection.failure or _problem("operation_failed"))
            _pause(deadline, token)

    try:
        resolved, bind_target = _target(manager, deadline, token)
        _remaining(deadline, token)
        with directory_context(manager, create=True) as directory:
            with _lock(manager, directory, deadline, token):
                try:
                    result = perform(directory, resolved, bind_target)
                    _remaining(deadline, token)
                except Exception as exc:
                    fail(exc)
                    if result.cleanup == "stopped":
                        _retire_receipt(manager, directory, operation_id)
        if result.failure is None:
            _remaining(deadline, token)
        return result
    except Exception as exc:
        # Context release is part of completion. Even a close failure after
        # receipt publication must report cleanup of this invocation's child.
        # If the directory/lock is already unavailable, retain a stale receipt
        # rather than mutate it outside the coordination boundary.
        return fail(exc)


def stop(manager: RuntimeManager, *, timeout, cancellation):
    return _stop(manager, timeout=timeout, cancellation=cancellation,
                directory_context=_windows_observation_directory if os.name == "nt" else _directory)


def _stop(manager: RuntimeManager, *, timeout, cancellation, directory_context):
    deadline, token = _arguments(manager, timeout, cancellation)
    result = RuntimeStopResult(manager.provider, manager.endpoint, manager.application_id, "failed")
    try:
        resolved, _ = _target(manager, deadline, token)
        peers: list[tuple[Any, ...]] = []
        inspection = manager._inspect(None, deadline, token, resolved_addresses=resolved, on_connection=peers.append)
        with directory_context(manager) as directory:
            ownership = _observe(
                manager, directory, resolved, deadline, token,
                actual_peer=peers[0] if len(peers) == 1 else None,
                require_peer=inspection.verified_runtime is True,
            )
        result = replace(result, inspection=inspection, ownership=ownership)
        _remaining(deadline, token)
        if (
            ownership.receipt_status == "stale" and ownership.process_running is False
            and inspection.failure is not None and inspection.failure.code == "connection_refused"
        ):
            return replace(result, disposition="already_stopped")
        if inspection.verified_runtime is True and inspection.failure is None and (
            ownership.receipt_status in {"absent", "foreign"} or ownership.listener_matches is False
        ):
            return replace(result, disposition="external_left_running")
        return replace(result, disposition="ownership_unknown", failure=_problem("shutdown_authority_unknown"))
    except Exception as exc:
        failure = _as_failure(exc)
        return replace(
            result, disposition="cancelled" if failure.code == "cancelled" else "failed",
            failure=failure,
        )
