"""Lifecycle direct HTTP identity and bounded DNS, using synthetic process state."""

import errno
from pathlib import Path
import socket
import threading
import time
from types import SimpleNamespace
from urllib.error import URLError

import pytest

from modelito import _http_deadline as transport
from modelito import _runtime_lifecycle as lifecycle
from modelito import ollama_service
from modelito.runtime import CancellationToken, RuntimeInstallation, RuntimeManager
from test_runtime_lifecycle import Peer, manager, posix, server
from test_runtime_lifecycle import synthetic as synthetic


@posix
def test_localhost_resolution_is_frozen_and_original_http_host_preserved(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        calls = []

        def resolve(host, port, *args):
            calls.append((host, port))
            assert len(calls) == 1, "Checked DNS must not be re-resolved before connection"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

        monkeypatch.setattr(transport.socket, "getaddrinfo", resolve)
        synthetic.bind(peer)
        endpoint = f"http://localhost:{peer.port}"
        result = manager(peer, tmp_path, endpoint=endpoint).start(timeout=1)
        assert result.disposition == "started"
        assert result.endpoint == endpoint and result.ownership.receipt.endpoint == endpoint
        assert synthetic.launches[0][1] == endpoint
        assert peer.requests == [("GET", "/api/version", f"localhost:{peer.port}")]
        assert calls == [("localhost", peer.port)]


@pytest.mark.parametrize("addresses", [
    [], [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.4", 11434))],
    [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434)),
     (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 11434, 0, 0))],
])
def test_localhost_nonloopback_or_empty_resolution_never_launches(synthetic, tmp_path, monkeypatch, addresses):
    monkeypatch.setattr(transport.socket, "getaddrinfo", lambda *a: addresses)
    runtime = RuntimeManager(endpoint="http://localhost:11434", application_id="test", state_dir=tmp_path / "absent")
    result = runtime.start()
    assert result.failure.code == "resolution" and not runtime.state_dir.exists()
    assert synthetic.launches == []


@pytest.mark.parametrize("cancel", [False, True])
def test_dns_wait_is_bounded_and_cannot_launch_after_return(synthetic, tmp_path, monkeypatch, cancel):
    entered, release = threading.Event(), threading.Event()

    def resolve(*args):
        entered.set()
        release.wait(2)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434))]

    monkeypatch.setattr(transport.socket, "getaddrinfo", resolve)
    runtime = RuntimeManager(endpoint="http://localhost:11434", application_id="test", state_dir=tmp_path / "absent")
    token = CancellationToken()
    results = []
    worker = threading.Thread(target=lambda: results.append(runtime.start(timeout=0.08, cancellation=token)))
    worker.start()
    assert entered.wait(1)
    if cancel:
        token.cancel()
    worker.join(0.5)
    assert not worker.is_alive()
    assert results[0].failure.code == ("cancelled" if cancel else "timeout")
    assert not runtime.state_dir.exists() and synthetic.launches == []
    release.set()


@posix
def test_ambient_proxy_cannot_produce_local_attach_or_start_success(synthetic, tmp_path, monkeypatch):
    with server() as target, server(active=True) as proxy:
        monkeypatch.setattr(transport, "_PROXIES", {"http": proxy.endpoint})
        monkeypatch.setattr("urllib.request.proxy_bypass", lambda host: False)
        synthetic.bind(target)
        result = manager(target, tmp_path).start(timeout=1)
        assert result.disposition == "started"
        assert target.requests and proxy.requests == []


@posix
@pytest.mark.parametrize("errors,launch", [
    ([errno.ECONNREFUSED, errno.ECONNREFUSED], True),
    ([errno.EACCES, errno.ECONNREFUSED], False),
    ([errno.ECONNREFUSED, errno.ENETUNREACH], False),
    ([errno.ECONNRESET, errno.ECONNREFUSED], False),
])
def test_localhost_all_address_refusal_is_distinct_from_mixed_errors(synthetic, tmp_path, monkeypatch, errors, launch):
    addresses = [
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 11434, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434)),
    ]
    monkeypatch.setattr(transport.socket, "getaddrinfo", lambda *a: addresses)
    sockets = []

    class RefusedSocket:
        def __init__(self, *args):
            self.error = errors[len(sockets)]
            self.closed = False
            sockets.append(self)

        def setblocking(self, value):
            pass

        def connect_ex(self, target):
            return self.error

        def close(self):
            self.closed = True

        def shutdown(self, how):
            pass

    monkeypatch.setattr(transport.socket, "socket", RefusedSocket)
    launches = []

    def attempted(*args):
        launches.append(args)
        raise OSError("synthetic launch refused")

    monkeypatch.setattr(ollama_service, "_spawn_ollama_serve", attempted)
    runtime = RuntimeManager(endpoint="http://localhost:11434", application_id="test", state_dir=tmp_path / "private")
    result = runtime.start(timeout=1)
    assert bool(launches) is launch
    assert result.failure.code == ("launch" if launch else "connection")
    assert len(sockets) == 2 and all(item.closed for item in sockets)


@posix
def test_child_on_another_resolved_loopback_cannot_claim_the_protocol_response(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        monkeypatch.setattr(transport.socket, "getaddrinfo", lambda host, port, *a: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0)),
        ])
        synthetic.bind(peer)

        def launched(child):
            child.net_connections = lambda **kw: [
                SimpleNamespace(laddr=("::1", peer.port), status="LISTEN")
            ]

        synthetic.on_launch = launched
        result = manager(peer, tmp_path, endpoint=f"http://localhost:{peer.port}").start(timeout=1)
        assert result.disposition == "failed" and result.failure.code == "listener_identity"
        assert result.cleanup == "stopped" and synthetic.children[0].signals == ["terminate"]


@pytest.mark.parametrize("endpoint,expected", [
    ("http://localhost", "http://localhost:80"),
    ("http://localhost:80", "http://localhost:80"),
    ("http://localhost:11434", "http://localhost:11434"),
    ("http://[::1]", "http://[::1]:80"),
    ("http://[::1]:11434", "http://[::1]:11434"),
])
def test_bind_target_keeps_exact_http_port_and_ipv6_brackets(tmp_path, monkeypatch, endpoint, expected):
    monkeypatch.setattr(transport.socket, "getaddrinfo", lambda host, port, *args: [
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (host, port, 0, 0)) if ":" in host else
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
    ])
    runtime = RuntimeManager(endpoint=endpoint, application_id="test", state_dir=tmp_path)
    resolved, bind = lifecycle._target(runtime, time.monotonic() + 1, CancellationToken())
    assert bind == expected
    assert resolved.port == (11434 if "11434" in endpoint else 80)


@posix
def test_ipv6_loopback_start_uses_checked_numeric_address_and_brackets(synthetic, tmp_path):
    try:
        peer = Peer(host="::1")
    except OSError:
        pytest.skip("IPv6 loopback unavailable")
    try:
        synthetic.bind(peer)
        result = manager(peer, tmp_path).start(timeout=1)
        assert result.disposition == "started"
        assert synthetic.launches[0][1] == f"http://[::1]:{peer.port}"
        assert peer.requests[0][2] == f"[::1]:{peer.port}"
    finally:
        peer.stop()


def test_frozen_transport_addresses_cannot_retarget_another_origin():
    addresses = transport._ResolvedAddresses("localhost", 11434, (
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434)),
    ))
    with pytest.raises((ValueError, URLError), match="match.*origin"):
        with transport.urlopen(
            "http://127.0.0.1:11434/api/version", timeout=0.1, use_proxies=False,
            follow_redirects=False, resolved_addresses=addresses, cancellation=CancellationToken(),
        ):
            pytest.fail("Mismatched origin connected")


@posix
def test_missing_installed_binary_never_launches_or_selects_another_endpoint(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        monkeypatch.setattr(RuntimeManager, "inspect_installation", lambda self: RuntimeInstallation(
            self.provider, self.endpoint, self.application_id, "not_found"))
        result = manager(peer, tmp_path).start(timeout=1)
        assert result.failure.code == "not_installed" and synthetic.launches == []
        assert "secret path" not in repr(result)


@posix
def test_shared_spawn_mechanism_retains_legacy_environment_and_no_candidate_global_receipt(monkeypatch):
    calls = []

    def launch(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(pid=1, poll=lambda: 0)

    # The existing public launch is covered separately. Exercise the extracted
    # mechanism directly: provenance belongs to its candidate caller.
    monkeypatch.setattr(ollama_service.subprocess, "Popen", launch)
    monkeypatch.setattr(ollama_service, "_record_owned_server", lambda *a: pytest.fail("Global receipt"))
    ollama_service._spawn_ollama_serve(str(Path("/synthetic/ollama")), "http://localhost:80")
    command, kwargs = calls[0]
    assert command == ["/synthetic/ollama", "serve"]
    assert kwargs["env"]["OLLAMA_HOST"] == "http://localhost:80"
    assert kwargs["start_new_session"] is True
    assert kwargs["stdin"] == kwargs["stdout"] == kwargs["stderr"] == ollama_service.subprocess.DEVNULL


@posix
@pytest.mark.parametrize("cancel", [False, True])
def test_stalled_version_after_launch_cleans_child_within_one_start_budget(synthetic, tmp_path, cancel):
    def stalled(handler, peer):
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.write(b"{")
        handler.wfile.flush()
        peer.release.wait(2)

    with server(version=stalled) as peer:
        synthetic.bind(peer)
        token, results = CancellationToken(), []
        runtime = manager(peer, tmp_path)
        before = time.monotonic()
        worker = threading.Thread(target=lambda: results.append(runtime.start(
            timeout=0.15, cancellation=token, cleanup_timeout=0.2,
        )))
        worker.start()
        assert peer.seen.wait(1)
        if cancel:
            token.cancel()
        worker.join(0.7)
        assert not worker.is_alive() and time.monotonic() - before < 0.8
        assert results[0].failure.code == ("cancelled" if cancel else "timeout")
        assert results[0].cleanup == "stopped"
        assert len(peer.requests) == len(synthetic.launches) == 1
        assert synthetic.children[0].signals == ["terminate"]


@posix
def test_directory_replacement_during_receipt_commit_cannot_publish_started(synthetic, tmp_path, monkeypatch):
    with server() as peer:
        synthetic.bind(peer)
        runtime = manager(peer, tmp_path)
        original = lifecycle.os.replace
        moved = tmp_path / "retired-directory"

        def replace_then_move(*args, **kwargs):
            original(*args, **kwargs)
            runtime.state_dir.rename(moved)
            runtime.state_dir.mkdir(mode=0o700)

        monkeypatch.setattr(lifecycle.os, "replace", replace_then_move)
        result = runtime.start(timeout=1, cleanup_timeout=0.2)
        assert result.disposition == "failed" and result.failure.code == "receipt_write"
        assert result.cleanup == "stopped"
        assert not list(runtime.state_dir.glob("*.json"))
        assert not list(moved.glob("*.json"))


@posix
def test_cancellation_after_binary_lookup_prevents_launch(synthetic, tmp_path, monkeypatch):
    token = CancellationToken()

    def resolved(self):
        token.cancel()
        return RuntimeInstallation(self.provider, self.endpoint, self.application_id,
                                   "candidate_found", executable="/synthetic/ollama")

    monkeypatch.setattr(RuntimeManager, "inspect_installation", resolved)
    with server() as peer:
        result = manager(peer, tmp_path).start(cancellation=token)
        assert result.disposition == "cancelled" and result.cleanup == "not_needed"
        assert synthetic.launches == []



@posix
@pytest.mark.parametrize("status", ["unknown", "unsupported"])
def test_uncertain_discovery_never_launches(synthetic, tmp_path, monkeypatch, status):
    monkeypatch.setattr(RuntimeManager, "inspect_installation", lambda self: RuntimeInstallation(
        self.provider, self.endpoint, self.application_id, status))
    with server() as peer:
        result = manager(peer, tmp_path).start(timeout=1)
        assert result.failure.code == "installation_unknown"
        assert not synthetic.launches


@posix
def test_start_uses_installation_discovery_without_implicit_version_probe(synthetic, tmp_path, monkeypatch):
    from modelito._runtime_installation import inspect_installation

    executable = tmp_path / "bin" / "ollama"
    executable.parent.mkdir()
    executable.write_text("synthetic; must not execute", encoding="utf-8")
    executable.chmod(0o700)
    monkeypatch.setattr(RuntimeManager, "inspect_installation", inspect_installation)
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: [executable])
    monkeypatch.setattr(RuntimeManager, "verify_installation", lambda *a, **kw: pytest.fail("Implicit version probe"))
    with server() as peer:
        synthetic.bind(peer)
        result = manager(peer, tmp_path).start(timeout=1)
        assert result.disposition == "started"
        assert synthetic.launches[0][0] == str(executable.resolve())
        assert result.ownership.receipt.executable == str(executable.resolve())


@posix
def test_start_rejects_non_executable_discovery_candidate(synthetic, tmp_path, monkeypatch):
    from modelito._runtime_installation import inspect_installation

    executable = tmp_path / "ollama"
    executable.write_text("not executable", encoding="utf-8")
    executable.chmod(0o600)
    monkeypatch.setattr(RuntimeManager, "inspect_installation", inspect_installation)
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: [executable])
    with server() as peer:
        result = manager(peer, tmp_path).start(timeout=1)
        assert result.failure.code == "not_installed"
        assert not synthetic.launches
