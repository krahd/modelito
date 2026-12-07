"""Public lifecycle inspection cannot substitute a proxy or mutate local state."""

from dataclasses import FrozenInstanceError
import threading
import time

import pytest

from modelito import _http_deadline as transport
from modelito import _runtime_lifecycle as lifecycle
from modelito.runtime import CancellationToken, RuntimeCancelledError, RuntimeManager
from test_runtime_lifecycle import manager, posix, server
from test_runtime_lifecycle import synthetic as synthetic


@posix
def test_direct_lifecycle_inspection_bypasses_hostile_ambient_proxy(synthetic, tmp_path, monkeypatch):
    with server() as absent, server(active=True) as proxy:
        monkeypatch.setattr(transport, "_PROXIES", {"http": proxy.endpoint})
        monkeypatch.setattr("urllib.request.proxy_bypass", lambda host: False)
        runtime = manager(absent, tmp_path)
        # General HTTP inspection deliberately retains its existing proxy policy.
        assert runtime.inspect(timeout=1).verified_runtime is True
        assert len(proxy.requests) == 1
        proxy.requests.clear()
        result = runtime.inspect_lifecycle(timeout=1)
        assert result.inspection.verified_runtime is None
        assert result.inspection.reachable is False
        assert result.inspection.failure.code == "connection_refused"
        assert result.ownership.receipt_status == "absent"
        assert result.ownership.failure is None
        assert proxy.requests == [] and absent.requests == []
        assert synthetic.lookups == 0 and synthetic.launches == []
        assert not runtime.state_dir.exists()


@pytest.mark.skipif(lifecycle.os.name == "nt", reason="POSIX unavailable-mode simulation; Windows has native private ACL checks")
def test_available_direct_runtime_is_distinct_from_private_state_capability(synthetic, tmp_path, monkeypatch):
    with server(active=True) as peer:
        runtime = manager(peer, tmp_path)
        monkeypatch.setattr(lifecycle, "_supports_private_state", lambda: False)
        result = runtime.inspect_lifecycle(timeout=1)
        assert result.inspection.verified_runtime is True and result.inspection.failure is None
        assert result.ownership.receipt_status == "unknown"
        assert result.ownership.failure.code == "unsupported_permissions"
        assert result.ownership.shutdown_authority == "unknown"
        assert not runtime.state_dir.exists() and synthetic.lookups == 0
        assert peer.requests == [("GET", "/api/version", f"127.0.0.1:{peer.port}")]
        with pytest.raises(FrozenInstanceError):
            result.inspection = None


@posix
def test_snapshot_keeps_protocol_and_receipt_failures_separate(synthetic, tmp_path):
    with server(active=True, version={}) as peer:
        runtime = manager(peer, tmp_path)
        runtime.state_dir.mkdir(mode=0o700)
        path = runtime.state_dir / (lifecycle._key(runtime) + ".json")
        path.write_text("untrusted private data")
        path.chmod(0o600)
        before = {item.name: item.read_bytes() for item in runtime.state_dir.iterdir()}
        result = runtime.inspect_lifecycle(timeout=1)
        assert result.inspection.failure.code == "protocol"
        assert result.ownership.failure.code == "receipt_invalid"
        assert result.ownership.receipt_status == "invalid"
        assert {item.name: item.read_bytes() for item in runtime.state_dir.iterdir()} == before
        assert "untrusted private data" not in repr(result)


@pytest.mark.parametrize("endpoint", [
    "https://127.0.0.1:11434", "http://example.invalid:11434",
    "http://127.0.0.1:11434/proxy", "http://0.0.0.0:11434",
])
def test_unsupported_snapshot_target_has_unknown_observations_without_side_effects(synthetic, tmp_path, monkeypatch, endpoint):
    runtime = RuntimeManager(endpoint=endpoint, application_id="test", state_dir=tmp_path / "absent")
    monkeypatch.setattr(lifecycle, "_resolve_addresses", lambda *a: pytest.fail("Unexpected DNS"))
    result = runtime.inspect_lifecycle(timeout=1)
    assert result.inspection.reachable is None and result.inspection.verified_runtime is None
    assert result.inspection.failure.code == "unsupported_endpoint"
    assert result.ownership.receipt_status == "unknown"
    assert result.ownership.failure.code == "unsupported_endpoint"
    assert synthetic.lookups == 0 and synthetic.launches == [] and not runtime.state_dir.exists()


@pytest.mark.parametrize("cancel", [False, True])
def test_snapshot_stall_has_one_budget_and_no_late_file_inspection(synthetic, tmp_path, monkeypatch, cancel):
    def stalled(handler, peer):
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.write(b"{")
        handler.wfile.flush()
        peer.release.wait(2)

    with server(active=True, version=stalled) as peer:
        runtime = manager(peer, tmp_path)
        monkeypatch.setattr(lifecycle, "_observe", lambda *a, **kw: pytest.fail("Inspection after deadline/cancellation"))
        token, results = CancellationToken(), []

        def inspect():
            try:
                results.append(runtime.inspect_lifecycle(timeout=0.12, cancellation=token))
            except RuntimeCancelledError as exc:
                results.append(exc)

        worker = threading.Thread(target=inspect)
        worker.start()
        assert peer.seen.wait(1)
        if cancel:
            token.cancel()
        worker.join(0.5)
        assert not worker.is_alive()
        if cancel:
            assert isinstance(results[0], RuntimeCancelledError)
        else:
            assert results[0].inspection.failure.code == "timeout"
            assert results[0].ownership.failure.code == "timeout"
        assert not runtime.state_dir.exists() and synthetic.lookups == 0
        assert len(peer.requests) == 1


def test_new_read_only_method_keeps_no_http_ownership_contract(synthetic, tmp_path):
    with server(active=True) as peer:
        runtime = manager(peer, tmp_path)
        runtime.inspect_ownership(timeout=1)
        assert peer.requests == []
        runtime.inspect_lifecycle(timeout=1)
        assert len(peer.requests) == 1
        assert not runtime.state_dir.exists()


@pytest.mark.skipif(lifecycle.os.name == "nt", reason="POSIX unavailable-mode simulation; Windows cancellation has dedicated native coverage")
@pytest.mark.parametrize("phase", ["target", "ownership"])
def test_cancellation_during_failure_collection_prevents_snapshot_publication(synthetic, tmp_path, monkeypatch, phase):
    with server(active=True) as peer:
        runtime, token = manager(peer, tmp_path), CancellationToken()
        if phase == "target":
            def unsupported(*args):
                token.cancel()
                lifecycle._raise("unsupported_endpoint")
            monkeypatch.setattr(lifecycle, "_target", unsupported)
        else:
            def unavailable():
                token.cancel()
                return False
            monkeypatch.setattr(lifecycle, "_supports_private_state", unavailable)
        with pytest.raises(RuntimeCancelledError):
            runtime.inspect_lifecycle(timeout=1, cancellation=token)
        assert not runtime.state_dir.exists()
        assert len(peer.requests) == (0 if phase == "target" else 1)


@pytest.mark.skipif(lifecycle.os.name == "nt", reason="POSIX unavailable-mode simulation; Windows has dedicated native timeouts")
def test_deadline_during_private_state_failure_preserves_protocol_and_timeout_evidence(synthetic, tmp_path, monkeypatch):
    with server(active=True) as peer:
        runtime = manager(peer, tmp_path)
        clock, elapsed = time.monotonic, [0.0]
        monkeypatch.setattr(lifecycle.time, "monotonic", lambda: clock() + elapsed[0])
        def unavailable():
            elapsed[0] = 2.0
            return False
        monkeypatch.setattr(lifecycle, "_supports_private_state", unavailable)
        result = runtime.inspect_lifecycle(timeout=1)
        assert result.inspection.verified_runtime is True
        assert result.inspection.failure is None
        assert result.ownership.failure.code == "timeout"
        assert not runtime.state_dir.exists()

