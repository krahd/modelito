"""Synthetic child identities and real loopback HTTP; no Ollama/native claims."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import stat
import threading
import time
from types import SimpleNamespace

import pytest

from modelito import _http_deadline as transport
from modelito import _runtime_lifecycle as lifecycle
from modelito import ollama_service
from modelito.runtime import CancellationToken, RuntimeCancelledError, RuntimeInstallation, RuntimeManager

posix = pytest.mark.skipif(os.name != "posix", reason="Private POSIX state capability; Windows ACL work remains explicit")


class MissingProcess(Exception):
    pass


class FakeChild:
    def __init__(self, pid, peer, command):
        self.pid, self.peer, self.command = pid, peer, command
        self.returncode = None
        self.created = 123456.5
        self.executable = command
        self.arguments = [command, "serve"]
        self.signals = []
        self.ignore_terminate = False
        self.deny_signals = False
        self.listens = True
        self.after_terminate = None

    def poll(self):
        return self.returncode

    def is_running(self):
        return self.returncode is None

    def create_time(self):
        return self.created

    def exe(self):
        return self.executable

    def cmdline(self):
        return self.arguments.copy()

    def net_connections(self, **kwargs):
        assert kwargs == {"kind": "tcp"}
        return [SimpleNamespace(laddr=self.peer.address, status="LISTEN")] if self.listens and self.peer.active else []

    def terminate(self):
        self.signals.append("terminate")
        if self.deny_signals:
            raise PermissionError("private process details")
        if not self.ignore_terminate:
            self.returncode = -15
            self.peer.stop()
        if self.after_terminate:
            self.after_terminate()

    def kill(self):
        self.signals.append("kill")
        self.returncode = -9
        self.peer.stop()


class Peer:
    def __init__(self, host="127.0.0.1", version=None):
        self.requests = []
        self.active = False
        self.version = {"version": "0.12.6"} if version is None else version
        self.seen = threading.Event()
        self.release = threading.Event()
        self.thread = None
        peer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                peer.requests.append((self.command, self.path, self.headers["Host"]))
                peer.seen.set()
                if callable(peer.version):
                    peer.version(self, peer)
                    return
                body = json.dumps(peer.version).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        class IPv6Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        server_class = IPv6Server if ":" in host else ThreadingHTTPServer
        self.server_class = server_class
        self.handler_class = Handler
        # macOS can leave a connection to a bound, non-listening port pending.
        # The absent fixture must model a genuinely unbound endpoint.
        with socket.socket(server_class.address_family, socket.SOCK_STREAM) as reservation:
            reservation.bind((host, 0))
            self.address = reservation.getsockname()
        self.port = self.address[1]
        label = f"[{host}]" if ":" in host else host
        self.endpoint = f"http://{label}:{self.port}"

    def start(self):
        if not self.active:
            self.server = self.server_class(self.address[:2], self.handler_class)
            self.thread = threading.Thread(
                target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True
            )
            self.active = True
            self.thread.start()

    def stop(self):
        self.release.set()
        if self.active:
            self.server.shutdown()
            self.thread.join(timeout=2)
            assert not self.thread.is_alive()
            self.active = False
            self.server.server_close()


@contextmanager
def server(*, active=False, host="127.0.0.1", version=None):
    peer = Peer(host=host, version=version)
    if active:
        peer.start()
    try:
        yield peer
    finally:
        peer.stop()


@pytest.fixture
def synthetic(monkeypatch):
    state = SimpleNamespace(children=[], launches=[], processes={}, on_launch=None, lookups=0)

    def lookup(runtime):
        state.lookups += 1
        return RuntimeInstallation(runtime.provider, runtime.endpoint, runtime.application_id,
                                   "candidate_found", executable=str(Path("/synthetic/ollama").resolve()))

    def process(pid):
        if pid not in state.processes or state.processes[pid].poll() is not None:
            raise MissingProcess
        return state.processes[pid]

    monkeypatch.setattr(lifecycle, "_psutil", lambda: SimpleNamespace(Process=process, NoSuchProcess=MissingProcess))
    monkeypatch.setattr(RuntimeManager, "inspect_installation", lookup)
    monkeypatch.setattr(ollama_service, "resolve_ollama_command", lambda: pytest.fail("Legacy executable resolver"))
    monkeypatch.setattr(transport, "_PROXIES", {})

    def bind(peer, *, activate=True):
        def launch(command, host, *args, **kwargs):
            state.launches.append((command, host, args, kwargs))
            child = FakeChild(10000 + len(state.children), peer, command)
            state.children.append(child)
            state.processes[child.pid] = child
            if activate:
                peer.start()
            if state.on_launch:
                state.on_launch(child)
            return child
        monkeypatch.setattr(ollama_service, "_spawn_ollama_serve", launch)
    state.bind = bind
    monkeypatch.setattr(ollama_service, "_spawn_ollama_serve", lambda *a, **kw: pytest.fail("Unexpected child launch"))
    for name in ("start_service", "preload_model", "download_model", "save_last_served_model", "_record_owned_server", "find_ollama_listener_pids"):
        monkeypatch.setattr(ollama_service, name, lambda *a, **kw: pytest.fail("Implicit legacy process/model/configuration work"))
    return state


def manager(peer, tmp_path, *, app="test-app", directory=None, endpoint=None):
    return RuntimeManager(
        endpoint=endpoint or peer.endpoint, application_id=app,
        state_dir=directory or tmp_path / "private-runtime",
    )


def receipt_path(runtime):
    return runtime.state_dir / (lifecycle._key(runtime) + ".json")


@posix
def test_start_verifies_one_child_and_writes_private_complete_provenance(synthetic, tmp_path):
    with server() as peer:
        runtime = manager(peer, tmp_path)
        synthetic.bind(peer)
        result = runtime.start(timeout=1)
        assert result.disposition == "started" and result.failure is None
        assert result.cleanup == "not_needed"
        assert result.inspection.verified_runtime is True
        assert result.ownership.receipt_status == "matched"
        assert result.ownership.listener_matches is True
        assert result.ownership.shutdown_authority == "unknown"
        data = json.loads(receipt_path(runtime).read_text())
        assert data == {
            "schema_version": 1, "provider": "ollama", "endpoint": peer.endpoint,
            "application_id": "test-app", "operation_id": result.operation_id,
            "pid": 10000, "created_at": 123456.5,
            "executable": str(Path("/synthetic/ollama").resolve()),
            "command": [str(Path("/synthetic/ollama").resolve()), "serve"],
        }
        assert stat.S_IMODE(receipt_path(runtime).stat().st_mode) == 0o600
        assert stat.S_IMODE(runtime.state_dir.stat().st_mode) == 0o700
        assert len(synthetic.launches) == 1
        assert synthetic.launches[0][1] == peer.endpoint
        assert peer.requests == [("GET", "/api/version", f"127.0.0.1:{peer.port}")]
        assert not list(runtime.state_dir.glob("*.tmp"))
        with pytest.raises(FrozenInstanceError):
            result.ownership.shutdown_authority = "exclusive"


@posix
def test_existing_service_attaches_without_lookup_launch_or_receipt_claim(synthetic, tmp_path):
    with server(active=True) as peer:
        runtime = manager(peer, tmp_path)
        result = runtime.start(timeout=1)
        assert result.disposition == "attached"
        assert result.ownership.receipt_status == "absent"
        assert not receipt_path(runtime).exists()
        assert synthetic.lookups == 0 and synthetic.launches == []
        stopped = runtime.stop(timeout=1)
        assert stopped.disposition == "external_left_running"
        assert peer.active and synthetic.launches == []


@posix
@pytest.mark.parametrize("body", [{}, {"version": ""}, {"error": "private-provider-data"}])
def test_wrong_listener_never_authorises_start(synthetic, tmp_path, body):
    with server(active=True, version=body) as peer:
        result = manager(peer, tmp_path).start(timeout=1)
        assert result.disposition == "failed"
        assert result.cleanup == "not_needed"
        assert synthetic.lookups == 0 and synthetic.launches == []
        assert "private-provider-data" not in repr(result)


@posix
def test_matching_receipt_never_authorises_established_shutdown(synthetic, tmp_path):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path)
        assert runtime.start(timeout=1).disposition == "started"
        observation = runtime.inspect_ownership()
        assert observation.receipt_status == "matched" and observation.process_running is True
        result = runtime.stop(timeout=1)
        assert result.disposition == "ownership_unknown"
        assert result.failure.code == "shutdown_authority_unknown"
        assert synthetic.children[0].signals == [] and peer.active
        assert receipt_path(runtime).exists()


@posix
def test_two_applications_share_provenance_without_transferring_authority(synthetic, tmp_path):
    with server() as peer:
        synthetic.bind(peer)
        first, second = manager(peer, tmp_path), manager(peer, tmp_path, app="second-app")
        started = first.start(timeout=1)
        before = receipt_path(first).read_bytes()
        attached = second.start(timeout=1)
        assert started.disposition == "started" and attached.disposition == "attached"
        assert attached.ownership.receipt_status == "foreign"
        assert attached.ownership.receipt.application_id == "test-app"
        assert second.stop(timeout=1).disposition == "external_left_running"
        assert receipt_path(first).read_bytes() == before
        assert synthetic.children[0].signals == [] and len(synthetic.launches) == 1


@posix
def test_two_endpoints_have_distinct_receipts_and_no_process_transfer(synthetic, tmp_path):
    with server() as one, server() as two:
        first, second = manager(one, tmp_path), manager(two, tmp_path)
        synthetic.bind(one)
        assert first.start(timeout=1).disposition == "started"
        synthetic.bind(two)
        assert second.start(timeout=1).disposition == "started"
        assert receipt_path(first) != receipt_path(second)
        assert len(list(first.state_dir.glob("*.json"))) == 2
        assert first.stop(timeout=1).disposition == second.stop(timeout=1).disposition == "ownership_unknown"
        assert all(child.signals == [] for child in synthetic.children)


@posix
@pytest.mark.parametrize("mismatch", ["birth", "exe", "argv", "gone"])
def test_stale_receipts_and_pid_reuse_never_signal(synthetic, tmp_path, mismatch):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path)
        assert runtime.start(timeout=1).disposition == "started"
        child = synthetic.children[0]
        if mismatch == "birth":
            child.created += 1
        elif mismatch == "exe":
            child.executable = "/some/other/process"
        elif mismatch == "argv":
            child.arguments = [child.command, "runner"]
        else:
            child.returncode = 0
            peer.stop()
        result = runtime.inspect_ownership()
        assert result.receipt_status == "stale"
        assert result.process_running is (mismatch != "gone")
        stopped = runtime.stop(timeout=1)
        assert stopped.disposition == ("already_stopped" if mismatch == "gone" else "ownership_unknown")
        assert child.signals == []


@posix
@pytest.mark.parametrize("change", ["provider", "endpoint", "schema", "pid", "birth", "extra", "duplicate", "corrupt"])
def test_invalid_receipt_is_content_free_and_never_signals(synthetic, tmp_path, change):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path)
        runtime.start(timeout=1)
        path = receipt_path(runtime)
        data = json.loads(path.read_text())
        if change == "provider":
            data["provider"] = "other"
        elif change == "endpoint":
            data["endpoint"] = "http://other.example:11434"
        elif change == "schema":
            data["schema_version"] = True
        elif change == "pid":
            data["pid"] = True
        elif change == "birth":
            data["created_at"] = float("nan")
        elif change == "extra":
            data["private"] = "private-receipt-data"
        if change == "duplicate":
            body = json.dumps(data)[:-1] + ',"pid":999}'
        elif change == "corrupt":
            body = "private-receipt-data"
        else:
            body = json.dumps(data)
        path.write_text(body)
        result = runtime.inspect_ownership()
        assert result.receipt_status == "invalid" and result.receipt is None
        assert "private-receipt-data" not in repr(result)
        assert runtime.stop(timeout=1).disposition == "ownership_unknown"
        assert synthetic.children[0].signals == []


@posix
@pytest.mark.parametrize("which", ["replace", "fsync"])
def test_receipt_write_failure_cleans_only_the_created_child(synthetic, tmp_path, monkeypatch, which):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path)

        def fail(*a, **kw):
            raise OSError("private filesystem details")

        monkeypatch.setattr(lifecycle.os, which, fail)
        result = runtime.start(timeout=1, cleanup_timeout=0.2)
        assert result.disposition == "failed" and result.failure.code == "receipt_write"
        assert result.cleanup == "stopped"
        assert synthetic.children[0].signals == ["terminate"]
        assert not receipt_path(runtime).exists()
        assert "private filesystem details" not in repr(result)



@posix
@pytest.mark.parametrize("kind", ["file", "symlink"])
def test_receipt_temporary_collision_preserves_existing_object(synthetic, tmp_path, monkeypatch, kind):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path)
        runtime.state_dir.mkdir(mode=0o700)
        operation = "a" * 32
        monkeypatch.setattr(lifecycle, "uuid4", lambda: SimpleNamespace(hex=operation))
        temporary = runtime.state_dir / f"{lifecycle._key(runtime)}.{operation}.tmp"
        unrelated = tmp_path / "unrelated"
        unrelated.write_bytes(b"preserve")
        if kind == "symlink":
            temporary.symlink_to(unrelated)
        else:
            temporary.write_bytes(b"existing")
            temporary.chmod(0o600)
        result = runtime.start(timeout=1, cleanup_timeout=0.2)
        assert result.failure.code == "receipt_write" and result.cleanup == "stopped"
        assert not receipt_path(runtime).exists()
        assert unrelated.read_bytes() == b"preserve"
        if kind == "symlink":
            assert temporary.is_symlink() and temporary.readlink() == unrelated
        else:
            assert temporary.read_bytes() == b"existing"


@posix
def test_receipt_failed_replace_preserves_substituted_temporary(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path)
        operation = "b" * 32
        monkeypatch.setattr(lifecycle, "uuid4", lambda: SimpleNamespace(hex=operation))
        temporary = runtime.state_dir / f"{lifecycle._key(runtime)}.{operation}.tmp"

        def substitute(*args, **kwargs):
            temporary.unlink()
            temporary.write_bytes(b"replacement")
            temporary.chmod(0o600)
            raise OSError("publication interrupted")

        monkeypatch.setattr(lifecycle.os, "replace", substitute)
        result = runtime.start(timeout=1, cleanup_timeout=0.2)
        assert result.failure.code == "receipt_write" and result.cleanup == "stopped"
        assert temporary.read_bytes() == b"replacement"
        assert not receipt_path(runtime).exists()


@posix
@pytest.mark.parametrize("case", ["timeout", "cancel", "exit", "listener", "identity", "cancel_after_receipt"])
def test_start_failure_has_bounded_exact_child_cleanup(synthetic, tmp_path, monkeypatch, case):
    with server() as peer:
        token = CancellationToken()
        synthetic.bind(peer, activate=case not in {"timeout", "cancel", "exit"})
        runtime = manager(peer, tmp_path)

        def launched(child):
            if case == "cancel":
                token.cancel()
            if case == "exit":
                child.returncode = 2
            if case == "listener":
                child.listens = False
            if case == "identity":
                child.arguments = [child.command, "other"]

        synthetic.on_launch = launched
        if case == "cancel_after_receipt":
            original = lifecycle._write_receipt

            def write(*args):
                original(*args)
                token.cancel()

            monkeypatch.setattr(lifecycle, "_write_receipt", write)
        before = time.monotonic()
        result = runtime.start(timeout=0.12, cancellation=token, cleanup_timeout=0.2)
        assert result.disposition == ("cancelled" if case.startswith("cancel") else "failed")
        assert result.cleanup == "stopped"
        assert time.monotonic() - before < 1
        assert len(synthetic.children) == 1
        assert synthetic.children[0].signals == ([] if case == "exit" else ["terminate"])
        assert not receipt_path(runtime).exists()


@posix
@pytest.mark.parametrize("case", ["escalate", "identity_changes", "denied"])
def test_cleanup_budget_and_uncertainty_remain_explicit(synthetic, tmp_path, case):
    with server() as peer:
        synthetic.bind(peer, activate=False)
        token = CancellationToken()

        def launched(child):
            child.ignore_terminate = True
            if case == "identity_changes":
                child.after_terminate = lambda: setattr(child, "created", child.created + 1)
            if case == "denied":
                child.deny_signals = True
            token.cancel()

        synthetic.on_launch = launched
        before = time.monotonic()
        result = manager(peer, tmp_path).start(timeout=1, cancellation=token, cleanup_timeout=0.08)
        assert time.monotonic() - before < 0.7
        assert result.disposition == "cancelled"
        assert result.cleanup == ("stopped" if case == "escalate" else "unknown")
        assert synthetic.children[0].signals == (["terminate", "kill"] if case == "escalate" else ["terminate"])
        assert result.ownership.receipt.pid == 10000
        assert "private process details" not in repr(result)


@posix
def test_missing_psutil_refuses_creation_but_does_not_require_binary_for_attachment(synthetic, tmp_path, monkeypatch):
    monkeypatch.setattr(lifecycle, "_psutil", lambda: lifecycle._raise("process_inspection_unavailable"))
    with server() as peer:
        runtime = manager(peer, tmp_path)
        result = runtime.start(timeout=1)
        assert result.failure.code == "process_inspection_unavailable"
        assert synthetic.lookups == 0 and synthetic.launches == []
        peer.start()
        assert runtime.start(timeout=1).disposition == "attached"


@posix
def test_inspect_ownership_is_read_only_and_never_probes_http(synthetic, tmp_path):
    with server(active=True) as peer:
        runtime = manager(peer, tmp_path)
        result = runtime.inspect_ownership()
        assert result.receipt_status == "absent"
        assert not runtime.state_dir.exists() and peer.requests == []
        assert synthetic.lookups == 0


@pytest.mark.parametrize("endpoint", [
    "https://127.0.0.1:11434", "http://remote.example:11434", "http://192.0.2.1:11434",
    "http://0.0.0.0:11434", "http://[::]:11434", "http://127.0.0.1:11434/proxy",
    "http://localhost.localdomain:11434", "http://127.0.0.1.example:11434",
])
def test_unsupported_process_target_fails_before_local_work(synthetic, tmp_path, monkeypatch, endpoint):
    runtime = RuntimeManager(endpoint=endpoint, application_id="test", state_dir=tmp_path / "absent")
    monkeypatch.setattr(lifecycle, "_resolve_addresses", lambda *a: pytest.fail("DNS before endpoint preflight"))
    result = runtime.start()
    assert result.disposition == "failed" and result.failure.code == "unsupported_endpoint"
    assert not runtime.state_dir.exists() and synthetic.launches == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode-capability simulation; native Windows uses verified ACL handles")
def test_private_state_capability_does_not_claim_windows_chmod_is_acl(synthetic, tmp_path, monkeypatch):
    monkeypatch.setattr(lifecycle, "_supports_private_state", lambda: False)
    with server() as peer:
        runtime = manager(peer, tmp_path)
        result = runtime.start()
        assert result.failure.code == "unsupported_permissions"
        assert not runtime.state_dir.exists() and synthetic.launches == []
        assert runtime.inspect_ownership().failure.code == "unsupported_permissions"


@posix
@pytest.mark.parametrize("case", ["directory_permissions", "directory_symlink", "receipt_symlink", "receipt_permissions", "lock_symlink"])
def test_private_state_rejects_unsafe_files_without_overwriting_them(synthetic, tmp_path, case):
    with server() as peer:
        runtime = manager(peer, tmp_path)
        runtime.state_dir.mkdir(mode=0o700)
        unrelated = tmp_path / "unrelated"
        unrelated.write_text("untouched")
        if case == "directory_permissions":
            runtime.state_dir.chmod(0o755)
        elif case == "directory_symlink":
            runtime.state_dir.rmdir()
            runtime.state_dir.symlink_to(tmp_path, target_is_directory=True)
        elif case == "receipt_symlink":
            receipt_path(runtime).symlink_to(unrelated)
        elif case == "lock_symlink":
            (runtime.state_dir / (lifecycle._key(runtime) + ".lock")).symlink_to(unrelated)
        else:
            receipt_path(runtime).write_text("invalid")
            receipt_path(runtime).chmod(0o644)
        result = runtime.start(timeout=1)
        assert result.disposition == "failed" and synthetic.launches == []
        assert unrelated.read_text() == "untouched"


@posix
def test_concurrent_app_starts_share_endpoint_lock_and_launch_once(synthetic, tmp_path):
    with server() as peer:
        synthetic.bind(peer)
        entered, release = threading.Event(), threading.Event()
        synthetic.on_launch = lambda child: (entered.set(), release.wait(2))
        first, second = manager(peer, tmp_path), manager(peer, tmp_path, app="second")
        results = []
        one = threading.Thread(target=lambda: results.append(first.start(timeout=1)))
        two = threading.Thread(target=lambda: results.append(second.start(timeout=1)))
        one.start()
        assert entered.wait(1)
        two.start()
        time.sleep(0.03)
        assert len(synthetic.launches) == 1
        release.set()
        one.join(2)
        two.join(2)
        assert not one.is_alive() and not two.is_alive()
        assert sorted(result.disposition for result in results) == ["attached", "started"]
        assert len(synthetic.launches) == 1
        assert next(result for result in results if result.disposition == "attached").ownership.receipt_status == "foreign"


@posix
def test_cancelled_lock_wait_cannot_launch_another_child(synthetic, tmp_path):
    with server() as peer:
        synthetic.bind(peer)
        entered, release = threading.Event(), threading.Event()
        synthetic.on_launch = lambda child: (entered.set(), release.wait(2))
        first, second = manager(peer, tmp_path), manager(peer, tmp_path, app="second")
        one_results, two_results = [], []
        one = threading.Thread(target=lambda: one_results.append(first.start(timeout=1)))
        token = CancellationToken()
        two = threading.Thread(target=lambda: two_results.append(second.start(timeout=1, cancellation=token)))
        one.start()
        assert entered.wait(1)
        two.start()
        time.sleep(0.03)
        token.cancel()
        two.join(1)
        assert not two.is_alive() and two_results[0].disposition == "cancelled"
        assert two_results[0].cleanup == "not_needed"
        release.set()
        one.join(2)
        assert one_results[0].disposition == "started" and len(synthetic.launches) == 1


@pytest.mark.parametrize("value", [True, "1", 0, -1, float("nan"), float("inf")])
def test_lifecycle_deadlines_are_strict_before_work(tmp_path, value):
    runtime = RuntimeManager(endpoint="http://127.0.0.1:11434", application_id="test", state_dir=tmp_path)
    for call in (runtime.start, runtime.stop, runtime.inspect_ownership):
        with pytest.raises(ValueError, match="finite and positive"):
            call(timeout=value)
    with pytest.raises(ValueError, match="finite and positive"):
        runtime.start(cleanup_timeout=value)


@pytest.mark.parametrize("state_dir", [None, "relative/path"])
def test_lifecycle_requires_explicit_absolute_state_dir(state_dir):
    runtime = RuntimeManager(endpoint="http://127.0.0.1:11434", application_id="test", state_dir=state_dir)
    for call in (runtime.start, runtime.stop, runtime.inspect_ownership):
        with pytest.raises(ValueError, match="absolute state_dir"):
            call()


def test_precancelled_read_only_ownership_uses_existing_exception_contract(tmp_path):
    runtime = RuntimeManager(endpoint="http://127.0.0.1:11434", application_id="test", state_dir=tmp_path)
    token = CancellationToken()
    token.cancel()
    with pytest.raises(RuntimeCancelledError):
        runtime.inspect_ownership(cancellation=token)
    assert runtime.start(cancellation=token).disposition == "cancelled"
    assert runtime.stop(cancellation=token).disposition == "cancelled"


@pytest.mark.parametrize("application_id", ["app\0id", "a" * (64 * 1024), "\ud800"])
def test_lifecycle_identifiers_must_be_readable_before_any_side_effect(tmp_path, monkeypatch, application_id):
    runtime = RuntimeManager(
        endpoint="http://127.0.0.1:11434", application_id=application_id,
        state_dir=tmp_path / "absent",
    )
    monkeypatch.setattr(lifecycle, "_resolve_addresses", lambda *a: pytest.fail("DNS before identifier validation"))
    for call in (runtime.start, runtime.stop, runtime.inspect_ownership):
        with pytest.raises(ValueError, match="application_id"):
            call()
    assert not runtime.state_dir.exists()


@posix
def test_valid_identifier_boundary_produces_immediately_readable_receipt(synthetic, tmp_path):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path, app="a" * 1024)
        result = runtime.start(timeout=1)
        assert result.disposition == "started"
        assert runtime.inspect_ownership().receipt == result.ownership.receipt


@posix
def test_oversized_complete_receipt_cannot_be_published(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path)
        monkeypatch.setattr(lifecycle, "_MAX_RECEIPT_BYTES", 200)
        result = runtime.start(timeout=1, cleanup_timeout=0.2)
        assert result.disposition == "failed" and result.failure.code == "receipt_write"
        assert result.cleanup == "stopped"
        assert not receipt_path(runtime).exists()
        assert not list(runtime.state_dir.glob("*.tmp"))


@posix
def test_unexpected_child_arguments_are_not_exposed_in_failure_evidence(synthetic, tmp_path):
    with server() as peer:
        synthetic.bind(peer)
        synthetic.on_launch = lambda child: setattr(child, "arguments", [child.command, "private-argument-data"])
        result = manager(peer, tmp_path).start(timeout=1)
        assert result.failure.code == "process_identity" and result.cleanup == "stopped"
        assert "private-argument-data" not in repr(result)


@posix
@pytest.mark.parametrize("which", ["lock", "directory"])
@pytest.mark.parametrize("primary", ["success", "protocol", "cancelled"])
def test_context_release_failures_cannot_skip_or_repeat_new_child_cleanup(synthetic, tmp_path, monkeypatch, which, primary):
    with server(version={} if primary == "protocol" else None) as peer:
        synthetic.bind(peer)
        token = CancellationToken()
        if primary == "cancelled":
            synthetic.on_launch = lambda child: token.cancel()
        runtime = manager(peer, tmp_path)
        lock_descriptor = None
        open_private, close, cleanup = lifecycle._open_private, lifecycle.os.close, lifecycle._cleanup
        cleanup_calls = []

        def opened(name, *args, **kwargs):
            nonlocal lock_descriptor
            descriptor = open_private(name, *args, **kwargs)
            if name.endswith(".lock"):
                lock_descriptor = descriptor
            return descriptor

        def closed(descriptor):
            selected = descriptor == lock_descriptor if which == "lock" else stat.S_ISDIR(os.fstat(descriptor).st_mode)
            close(descriptor)
            if selected:
                raise OSError("private close details")

        def cleaned(*args):
            cleanup_calls.append(args[0])
            return cleanup(*args)

        monkeypatch.setattr(lifecycle, "_open_private", opened)
        monkeypatch.setattr(lifecycle.os, "close", closed)
        monkeypatch.setattr(lifecycle, "_cleanup", cleaned)
        result = runtime.start(timeout=1, cancellation=token, cleanup_timeout=0.2)
        assert result.disposition == ("cancelled" if primary == "cancelled" else "failed")
        assert result.failure.code == ("operation_failed" if primary == "success" else primary)
        assert result.cleanup == "stopped"
        assert cleanup_calls == synthetic.children
        assert synthetic.children[0].signals == ["terminate"]
        assert "private close details" not in repr(result)

# These are real NTFS/ACL/lock/receipt operations with synthetic children.
# These native NTFS/ACL/lock/receipt tests also protect the explicit Windows
# RuntimeManager lifecycle path; established-service signalling remains prohibited.
windows_candidate = pytest.mark.skipif(os.name != "nt", reason="native Windows state composition")


def _candidate_start(runtime, *, timeout=3, cancellation=None):
    return lifecycle._start(
        runtime, timeout=timeout, cancellation=cancellation, cleanup_timeout=0.5,
        directory_context=lifecycle._windows_start_directory,
    )


def _candidate_refusal(monkeypatch, peer):
    original = RuntimeManager._inspect

    def inspect(runtime, *args, **kwargs):
        if runtime.endpoint == peer.endpoint and not peer.active:
            # A synthetic checked refusal, not a Windows socket timing claim.
            return lifecycle.RuntimeInspection(
                runtime.provider, runtime.endpoint, runtime.application_id,
                reachable=False,
                failure=lifecycle._failure(lifecycle.RuntimeOperationError(
                    "fixture refusal", code="connection_refused",
                )),
            )
        return original(runtime, *args, **kwargs)

    monkeypatch.setattr(RuntimeManager, "_inspect", inspect)


@windows_candidate
def test_windows_public_start_and_private_composition(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        runtime = manager(peer, tmp_path)
        assert runtime.inspect_ownership(timeout=2).receipt_status == "absent"
        assert not runtime.state_dir.exists()
        _candidate_refusal(monkeypatch, peer)
        synthetic.bind(peer)
        result = runtime.start(timeout=3, cleanup_timeout=0.5)
        assert result.disposition == "started" and result.failure is None
        assert result.ownership.listener_matches is True
        assert result.ownership.shutdown_authority == "unknown"
        assert json.loads(receipt_path(runtime).read_bytes())["operation_id"] == result.operation_id
        before = receipt_path(runtime).read_bytes()
        attached = _candidate_start(manager(peer, tmp_path, app="other"))
        assert attached.disposition == "attached"
        assert attached.ownership.receipt_status == "foreign"
        assert receipt_path(runtime).read_bytes() == before
        assert len(synthetic.launches) == 1 and synthetic.children[0].signals == []
        assert peer.requests == [("GET", "/api/version", f"127.0.0.1:{peer.port}")] * 2


@windows_candidate
def test_windows_candidate_preserves_foreign_stale_receipt_without_new_launch(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        runtime = manager(peer, tmp_path)
        _candidate_refusal(monkeypatch, peer)
        synthetic.bind(peer)
        result = _candidate_start(runtime)
        assert result.disposition == "started"
        before = receipt_path(runtime).read_bytes()
        synthetic.children[0].returncode = 0
        peer.stop()
        result = _candidate_start(manager(peer, tmp_path, app="other"))
        assert result.failure.code == "existing_process"
        assert result.ownership.receipt_status == "stale"
        assert result.cleanup == "not_needed"
        assert receipt_path(runtime).read_bytes() == before
        assert len(synthetic.launches) == 1 and synthetic.children[0].signals == []


def _seed_windows_stale_receipt(runtime):
    executable = str(Path("/synthetic/ollama").resolve())
    receipt = lifecycle.RuntimeReceipt(
        runtime.provider, runtime.endpoint, runtime.application_id,
        "a" * 32, 9999, 123456.5, executable, (executable, "serve"),
    )
    with lifecycle._windows_start_directory(runtime, create=True) as directory:
        with lifecycle._windows_lock(runtime, directory, time.monotonic() + 3, CancellationToken()):
            lifecycle._write_receipt(runtime, directory, receipt)
    return receipt_path(runtime).read_bytes()


@windows_candidate
@pytest.mark.parametrize("case", ["dead", "changed", "deferred", "reused", "cancelled"])
def test_windows_candidate_guarded_stale_retirement(synthetic, tmp_path, monkeypatch, case):
    with server() as peer:
        runtime = manager(peer, tmp_path)
        _candidate_refusal(monkeypatch, peer)
        synthetic.bind(peer)
        before = _seed_windows_stale_receipt(runtime)
        token = CancellationToken()
        original = lifecycle.retire_windows_private_receipt
        attempts = []

        def retire(*args, **kwargs):
            attempts.append(kwargs)
            assert kwargs["expected_body"] == before
            if case == "changed":
                receipt_path(runtime).write_bytes(before + b" ")
            if case == "deferred":
                return
            original(*args, **kwargs)
            if case == "cancelled":
                token.cancel()

        monkeypatch.setattr(lifecycle, "retire_windows_private_receipt", retire)
        if case == "reused":
            lookup = RuntimeManager.inspect_installation

            def reused(manager):
                synthetic.processes[9999] = FakeChild(9999, peer, "unrelated")
                return lookup(manager)

            monkeypatch.setattr(RuntimeManager, "inspect_installation", reused)
        result = _candidate_start(runtime, cancellation=token)
        if case == "dead":
            assert result.disposition == "started", result
            assert len(synthetic.launches) == 1 and len(attempts) == 1
            assert receipt_path(runtime).read_bytes() != before
            assert json.loads(receipt_path(runtime).read_bytes())["operation_id"] == result.operation_id
        else:
            assert result.failure.code == {
                "changed": "private_state", "deferred": "private_state",
                "reused": "existing_process", "cancelled": "cancelled",
            }[case]
            assert result.cleanup == "not_needed" and synthetic.launches == []
            if case == "cancelled":
                assert not receipt_path(runtime).exists()
            elif case == "changed":
                assert receipt_path(runtime).read_bytes() == before + b" "
            else:
                assert receipt_path(runtime).read_bytes() == before
            if case == "reused":
                assert attempts == [] and synthetic.processes[9999].signals == []
            else:
                assert len(attempts) == 1


@windows_candidate
@pytest.mark.parametrize("uncertain", [False, True])
def test_windows_candidate_cleanup_only_retires_acknowledged_publication(synthetic, tmp_path, monkeypatch, uncertain):
    with server() as peer:
        runtime = manager(peer, tmp_path)
        _candidate_refusal(monkeypatch, peer)
        synthetic.bind(peer)
        token = CancellationToken()
        original = lifecycle.publish_windows_private_receipt

        def publish(*args, **kwargs):
            evidence = original(*args, **kwargs)
            if uncertain:
                raise lifecycle.WindowsPrivateStateError("fixture_post_publication_failure")
            token.cancel()
            return evidence

        monkeypatch.setattr(lifecycle, "publish_windows_private_receipt", publish)
        result = _candidate_start(runtime, cancellation=token)
        assert result.failure.code == ("receipt_write" if uncertain else "cancelled")
        assert result.cleanup == "stopped"
        assert synthetic.children[0].signals == ["terminate"]
        assert receipt_path(runtime).exists() is uncertain


@windows_candidate
def test_windows_candidate_contended_lock_expires_without_launch(synthetic, tmp_path):
    with server(active=True) as peer:
        runtime = manager(peer, tmp_path)
        with lifecycle.open_windows_private_root(str(runtime.state_dir), initialize=True) as (parent, _):
            with lifecycle.try_windows_private_lock(parent, lifecycle._key(runtime) + ".lock", initialize=True):
                result = _candidate_start(runtime, timeout=0.25)
                assert result.failure.code == "timeout"
                assert result.cleanup == "not_needed"
                assert peer.requests == [] and synthetic.launches == []
                assert not receipt_path(runtime).exists()
        attached = _candidate_start(runtime)
        assert attached.disposition == "attached"
        assert attached.ownership.receipt_status == "absent"
        assert synthetic.launches == []


@windows_candidate
def test_windows_candidate_missing_ancestor_is_not_created(synthetic, tmp_path):
    with server(active=True) as peer:
        runtime = manager(peer, tmp_path, directory=tmp_path / "missing" / "private")
        result = _candidate_start(runtime)
        assert result.failure.code == "private_state"
        assert not runtime.state_dir.parent.exists()
        assert peer.requests == [] and synthetic.launches == []

def _candidate_observe(name, runtime, *, cancellation=None):
    return getattr(lifecycle, "_" + name)(
        runtime, timeout=3, cancellation=cancellation,
        directory_context=lifecycle._windows_observation_directory,
    )


@windows_candidate
@pytest.mark.parametrize("nested", [False, True])
def test_windows_candidate_observes_absence_without_creating_state(synthetic, tmp_path, nested):
    with server(active=True) as peer:
        path = tmp_path / "missing" / "private" if nested else tmp_path / "private"
        runtime = manager(peer, tmp_path, directory=path)
        ownership = runtime.inspect_ownership(timeout=3)
        assert ownership.receipt_status == "absent" and ownership.failure is None
        assert peer.requests == []
        observation = runtime.inspect_lifecycle(timeout=3)
        assert observation.inspection.verified_runtime is True
        assert observation.ownership.receipt_status == "absent"
        result = runtime.stop(timeout=3)
        assert result.disposition == "external_left_running"
        assert peer.active and not path.exists()
        assert not (tmp_path / "missing").exists()
        assert synthetic.lookups == 0 and synthetic.launches == []


@windows_candidate
def test_windows_candidate_observes_receipt_without_lock_or_mutation(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        runtime = manager(peer, tmp_path)
        _candidate_refusal(monkeypatch, peer)
        synthetic.bind(peer)
        assert _candidate_start(runtime).disposition == "started"
        before = receipt_path(runtime).read_bytes()
        lock_path = runtime.state_dir / (lifecycle._key(runtime) + ".lock")
        lock_path.unlink()
        count = len(peer.requests)
        ownership = runtime.inspect_ownership(timeout=3)
        assert ownership.receipt_status == "matched" and ownership.listener_matches is True
        assert len(peer.requests) == count
        observation = runtime.inspect_lifecycle(timeout=3)
        assert observation.inspection.verified_runtime is True
        assert observation.ownership.receipt_status == "matched"
        result = runtime.stop(timeout=3)
        assert result.disposition == "ownership_unknown"
        foreign = _candidate_observe("stop", manager(peer, tmp_path, app="other"))
        assert foreign.disposition == "external_left_running"
        assert peer.active
        assert receipt_path(runtime).read_bytes() == before and not lock_path.exists()
        assert synthetic.children[0].signals == [] and len(synthetic.launches) == 1
        synthetic.children[0].returncode = 0
        peer.stop()
        stale = _candidate_observe("stop", runtime)
        assert stale.disposition == "already_stopped"
        assert receipt_path(runtime).read_bytes() == before and not lock_path.exists()


@windows_candidate
def test_windows_candidate_unsafe_root_never_becomes_absence(synthetic, tmp_path):
    with server(active=True) as peer:
        root = tmp_path / "not-a-directory"
        root.write_bytes(b"preserve")
        runtime = manager(peer, tmp_path, directory=root)
        ownership = runtime.inspect_ownership(timeout=3)
        assert ownership.receipt_status == "unknown"
        assert ownership.failure.code == "private_state"
        observation = runtime.inspect_lifecycle(timeout=3)
        assert observation.inspection.verified_runtime is True
        assert observation.ownership.failure.code == "private_state"
        result = runtime.stop(timeout=3)
        assert result.disposition == "failed" and result.failure.code == "private_state"
        assert root.read_bytes() == b"preserve" and peer.active
        assert synthetic.launches == []


@windows_candidate
def test_windows_candidate_read_only_open_never_creates_or_initializes(tmp_path):
    path = tmp_path / "private"
    for options in ({"create": True}, {"initialize": True}):
        with pytest.raises(ValueError, match="read_only"):
            with lifecycle.open_windows_private_root(str(path), read_only=True, **options):
                pytest.fail("unexpected root")
    assert not path.exists()


@windows_candidate
def test_windows_candidate_observation_cancellation_does_not_create_state(tmp_path):
    runtime = RuntimeManager(endpoint="http://127.0.0.1:11434", application_id="test",
                             state_dir=tmp_path / "absent")
    token = CancellationToken()
    token.cancel()
    for name in ("inspect_ownership", "inspect_lifecycle"):
        with pytest.raises(RuntimeCancelledError):
            getattr(runtime, name)(timeout=3, cancellation=token)
    assert runtime.stop(timeout=3, cancellation=token).disposition == "cancelled"
    assert not runtime.state_dir.exists()


@windows_candidate
def test_windows_candidate_real_child_identity_and_conservative_stop(tmp_path, monkeypatch):
    """Native child, listener and ACL evidence; the executable is Python, not Ollama."""
    psutil = pytest.importorskip("psutil")
    # Use the executable of the actual interpreter, not a possible venv launcher.
    command = psutil.Process(os.getpid()).exe()
    (tmp_path / "serve").write_text(
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "import os\n"
        "from urllib.parse import urlsplit\n"
        "class Handler(BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        if self.path != '/api/version':\n"
        "            self.send_error(404)\n"
        "            return\n"
        "        body = b'{\"version\":\"0.12.6\"}'\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Length', str(len(body)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(body)\n"
        "target = urlsplit(os.environ['OLLAMA_HOST'])\n"
        "HTTPServer((target.hostname, target.port), Handler).serve_forever()\n",
        encoding="utf-8",
    )
    # Reserve only a loopback port. A competing bind must not be accepted as
    # this child's listener and must never be signalled by the test.
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    runtime = RuntimeManager(
        endpoint=f"http://127.0.0.1:{port}", application_id="native-process-fixture",
        state_dir=tmp_path / "private",
    )
    monkeypatch.setattr(ollama_service, "ROOT", tmp_path)
    monkeypatch.setattr(
        RuntimeManager, "inspect_installation",
        lambda manager: RuntimeInstallation(
            manager.provider, manager.endpoint, manager.application_id,
            "candidate_found", executable=command,
        ),
    )
    # Retain the exact Popen object for exception-safe test teardown even if
    # production startup fails before collecting process identity.
    original_spawn = ollama_service._spawn_ollama_serve
    children = []

    def spawn(*args, **kwargs):
        child = original_spawn(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(ollama_service, "_spawn_ollama_serve", spawn)
    try:
        result = runtime.start(timeout=15, cleanup_timeout=3)
        assert result.disposition == "started", result
        assert len(children) == 1
        child = children[0]
        receipt = result.ownership.receipt
        assert receipt.pid == child.pid
        assert receipt.command == (command, "serve")
        process = psutil.Process(child.pid)
        assert lifecycle._same(process, receipt)
        before = receipt_path(runtime).read_bytes()
        observed = runtime.inspect_lifecycle(timeout=3)
        assert observed.inspection.verified_runtime is True
        assert observed.ownership.receipt_status == "matched"
        assert observed.ownership.listener_matches is True
        stopped = runtime.stop(timeout=3)
        assert stopped.disposition == "ownership_unknown"
        assert child.poll() is None
        assert receipt_path(runtime).read_bytes() == before

        # Failure cleanup refuses a mismatched identity even for a known PID.
        wrong = replace(receipt, created_at=receipt.created_at + 1)
        assert lifecycle._cleanup(child, process, wrong, 1) == "unknown"
        assert child.poll() is None
        # Only the test's actual direct child is eligible for this cleanup.
        assert lifecycle._cleanup(child, process, receipt, 3) == "stopped"
        assert child.poll() is not None
        assert receipt_path(runtime).read_bytes() == before

        # A real exited process must produce stale provenance, not authority
        # to terminate another process or erase a foreign application's record.
        stale = runtime.inspect_ownership(timeout=3)
        assert stale.receipt_status == "stale" and stale.process_running is False
        assert runtime.stop(timeout=3).disposition == "already_stopped"
        foreign = RuntimeManager(
            endpoint=runtime.endpoint, application_id="other-native-process-fixture",
            state_dir=runtime.state_dir,
        )
        denied = lifecycle._start(
            foreign, timeout=5, cancellation=None, cleanup_timeout=3,
            directory_context=lifecycle._windows_start_directory,
        )
        assert denied.failure.code == "existing_process", denied
        assert len(children) == 1 and receipt_path(runtime).read_bytes() == before

        # Two simultaneous explicit starts must coordinate through the held
        # native root and sentinel. Both see the same application identity;
        # exactly one may retire the stale receipt and launch a new child.
        barrier = threading.Barrier(2)

        def restart():
            barrier.wait(timeout=5)
            return lifecycle._start(
                runtime, timeout=20, cancellation=None, cleanup_timeout=3,
                directory_context=lifecycle._windows_start_directory,
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = executor.submit(restart), executor.submit(restart)
            results = [first.result(timeout=30), second.result(timeout=30)]
        assert sorted(item.disposition for item in results) == ["attached", "started"], results
        restarted = next(item for item in results if item.disposition == "started")
        attached = next(item for item in results if item.disposition == "attached")
        assert len(children) == 2
        replacement = restarted.ownership.receipt
        assert replacement.operation_id != receipt.operation_id
        assert replacement.pid == children[1].pid
        assert lifecycle._same(psutil.Process(replacement.pid), replacement)
        assert receipt_path(runtime).read_bytes() != before
        assert attached.ownership.receipt == replacement
        assert attached.ownership.receipt_status == "matched"
        assert runtime.inspect_ownership(timeout=3).receipt == replacement
        new_body = receipt_path(runtime).read_bytes()

        def forbidden_lookup(_manager):
            pytest.fail("attachment must not inspect local installation")

        monkeypatch.setattr(RuntimeManager, "inspect_installation", forbidden_lookup)
        foreign_attached = lifecycle._start(
            foreign, timeout=5, cancellation=None, cleanup_timeout=3,
            directory_context=lifecycle._windows_start_directory,
        )
        assert foreign_attached.disposition == "attached", foreign_attached
        assert foreign_attached.ownership.receipt == replacement
        assert foreign_attached.ownership.receipt_status == "foreign"
        assert len(children) == 2 and receipt_path(runtime).read_bytes() == new_body
        assert foreign.stop(timeout=3).disposition == "external_left_running"
        assert runtime.stop(timeout=3).disposition == "ownership_unknown"
        assert children[1].poll() is None
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)


@pytest.mark.skipif(os.name not in {"posix", "nt"}, reason="private lifecycle state")
def test_attachment_checks_the_actual_responding_peer(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        peer.endpoint = f"http://localhost:{peer.port}"
        runtime = manager(peer, tmp_path)
        addresses = (
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", peer.port)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.2", peer.port)),
        )
        monkeypatch.setattr(
            lifecycle, "_resolve_addresses",
            lambda host, port, *_args: transport._ResolvedAddresses(host, port, addresses),
        )
        _candidate_refusal(monkeypatch, peer)
        synthetic.bind(peer)
        start = _candidate_start if os.name == "nt" else lambda runtime: runtime.start(timeout=3)
        first = start(runtime)
        assert first.disposition == "started", first
        before = receipt_path(runtime).read_bytes()
        # The recorded process is still alive but now reports a listener on
        # only the other checked address. The protocol peer has not changed.
        monkeypatch.setattr(
            synthetic.children[0], "net_connections",
            lambda **_kwargs: [
                SimpleNamespace(laddr=("127.0.0.2", peer.port), status="LISTEN")
            ],
        )
        attached = start(runtime)
        assert attached.disposition == "attached", attached
        assert attached.inspection.verified_runtime is True
        assert attached.ownership.receipt_status == "matched"
        assert attached.ownership.listener_matches is False
        assert attached.ownership.shutdown_authority == "unknown"
        assert receipt_path(runtime).read_bytes() == before
        assert len(synthetic.launches) == 1 and synthetic.lookups == 1
        assert synthetic.children[0].signals == []

        def observe(name):
            if os.name == "nt":
                return _candidate_observe(name, runtime)
            return getattr(runtime, name)(timeout=3)

        snapshot = observe("inspect_lifecycle")
        assert snapshot.inspection.verified_runtime is True
        assert snapshot.ownership.listener_matches is False
        assert observe("stop").disposition == "external_left_running"
        # Standalone receipt inspection still checks all resolved addresses.
        assert observe("inspect_ownership").listener_matches is True

        # A successful protocol observation without a unique peer is not
        # evidence that the recorded process answered, even though a listener
        # matches one checked address.
        original_inspect = RuntimeManager._inspect

        def inspect_without_peer(runtime, *args, **kwargs):
            kwargs.pop("on_connection", None)
            return original_inspect(runtime, *args, **kwargs)

        monkeypatch.setattr(RuntimeManager, "_inspect", inspect_without_peer)
        unknown = start(runtime)
        assert unknown.disposition == "attached", unknown
        assert unknown.ownership.receipt_status == "matched"
        assert unknown.ownership.listener_matches is None
        snapshot = observe("inspect_lifecycle")
        assert snapshot.inspection.verified_runtime is True
        assert snapshot.ownership.receipt_status == "matched"
        assert snapshot.ownership.listener_matches is None
        stopped = observe("stop")
        assert stopped.disposition == "ownership_unknown"
        assert stopped.ownership.listener_matches is None
        assert observe("inspect_ownership").listener_matches is True

        # Missing peer evidence also must not trigger a listener query that
        # could turn a valid receipt/process observation into an error.
        def forbidden_listener_query(**_kwargs):
            pytest.fail("Listener query without a unique responding peer")

        monkeypatch.setattr(synthetic.children[0], "net_connections", forbidden_listener_query)
        assert start(runtime).ownership.receipt_status == "matched"
        assert observe("inspect_lifecycle").ownership.listener_matches is None
        assert observe("stop").disposition == "ownership_unknown"
        assert receipt_path(runtime).read_bytes() == before
        assert len(synthetic.launches) == 1 and synthetic.lookups == 1
        assert synthetic.children[0].signals == []
