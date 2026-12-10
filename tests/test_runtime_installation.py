"""Installation planning and verification without real installer side effects."""
import os
from pathlib import Path
import socket
import subprocess

import pytest

from modelito import _runtime_installation as installation
from modelito import ollama_service
from modelito.runtime import RuntimeManager


@pytest.fixture
def manager():
    return RuntimeManager(endpoint="http://127.0.0.1:11434", application_id="test")


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    name = "ollama.exe" if os.name == "nt" else "ollama"
    cli = tmp_path / name
    cli.write_bytes(b"synthetic executable, never run")
    cli.chmod(0o700)
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: [cli])
    return str(cli.resolve())


@pytest.mark.parametrize("platform,guide,privilege", [
    ("darwin", "macos", True), ("win32", "windows", False), ("linux", "linux", True),
])
@pytest.mark.parametrize("action", ["install", "update"])
def test_official_plan_is_pure(manager, monkeypatch, platform, guide, privilege, action):
    monkeypatch.setattr(installation, "_platform", lambda: platform)
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: pytest.fail("discovery"))
    monkeypatch.setattr(installation.subprocess, "run", lambda *a, **k: pytest.fail("execution"))
    plan = manager.plan_installation(action=action)
    assert plan.status == "awaiting_user"
    assert plan.instructions_url == f"https://docs.ollama.com/{guide}"
    assert plan.download_url.startswith("https://ollama.com/download/")
    assert plan.may_require_privilege is privilege
    assert plan.endpoint == manager.endpoint and plan.action == action


@pytest.mark.parametrize("endpoint", [
    "http://remote.example:11434", "https://localhost:11434",
    "http://127.0.0.1:11434/proxy", "http://0.0.0.0:11434",
])
def test_remote_or_non_direct_target_does_not_inspect_or_execute(monkeypatch, endpoint):
    manager = RuntimeManager(endpoint=endpoint, application_id="test")
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: pytest.fail("discovery"))
    monkeypatch.setattr(installation.subprocess, "run", lambda *a, **k: pytest.fail("execution"))
    assert manager.inspect_installation().status == "unsupported"
    assert manager.plan_installation().status == "unsupported"
    assert manager.verify_installation(expected_executable="ollama").status == "unsupported"


def test_unsupported_platform(manager, monkeypatch):
    monkeypatch.setattr(installation, "_platform", lambda: "freebsd")
    assert manager.plan_installation().status == "unsupported"
    assert manager.inspect_installation().status == "unsupported"


def test_discovery_is_not_verification(manager, candidate, monkeypatch):
    monkeypatch.setattr(installation.subprocess, "run", lambda *a, **k: pytest.fail("execution"))
    result = manager.inspect_installation()
    assert result.status == "candidate_found"
    assert result.executable == candidate and result.client_version is None


def test_candidate_filter(manager, tmp_path, monkeypatch):
    name = "ollama.exe" if os.name == "nt" else "ollama"
    directory = tmp_path / name
    directory.mkdir()
    gui = tmp_path / "OllamaGUI.exe"
    gui.write_bytes(b"x")
    gui.chmod(0o700)
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates",
                        lambda: [Path(name), directory, gui, tmp_path / "missing" / name])
    assert manager.inspect_installation().status == "not_found"


def test_current_directory_candidate_not_selected(manager, candidate, monkeypatch):
    monkeypatch.chdir(Path(candidate).parent)
    assert manager.inspect_installation().status == "not_found"


def test_changed_candidate_never_executes(manager, candidate, monkeypatch):
    monkeypatch.setattr(installation.subprocess, "run", lambda *a, **k: pytest.fail("execution"))
    result = manager.verify_installation(expected_executable=candidate + ".old")
    assert result.failure.code == "installation_candidate_changed"


def test_client_probe_isolated_from_ambient_server_and_credentials(manager, candidate, monkeypatch, tmp_path):
    monkeypatch.setenv("OLLAMA_HOST", "https://remote.example")
    monkeypatch.setenv("HTTP_PROXY", "http://remote.example")
    monkeypatch.setenv("OPENAI_API_KEY", "private")
    monkeypatch.setenv("OLLAMA_MODELS", "foreign-model-store")
    foreign_home = tmp_path / "foreign-home"
    foreign_home.mkdir()
    for key in ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
        monkeypatch.setenv(key, str(foreign_home))
    calls = []
    homes = []

    def run(args, **kw):
        calls.append(args)
        assert args == [candidate, "--version"]
        assert kw["stdin"] == subprocess.DEVNULL and kw["timeout"] == 2
        assert kw["env"]["NO_PROXY"] == "*"
        assert not {"HTTP_PROXY", "OPENAI_API_KEY", "OLLAMA_MODELS", "HOMEDRIVE", "HOMEPATH"} & kw["env"].keys()
        home = Path(kw["env"]["HOME"])
        homes.append(home)
        assert home.is_absolute() and home.is_dir() and not list(home.iterdir())
        assert home != foreign_home
        assert all(kw["env"][key] == str(home) for key in ("USERPROFILE", "TMPDIR", "TMP", "TEMP"))
        if os.name == "posix":
            assert home.stat().st_mode & 0o077 == 0
        (home / "cli-created-state").write_text("disposable", encoding="utf-8")
        port = int(kw["env"]["OLLAMA_HOST"].rsplit(":", 1)[1])
        assert kw["env"]["OLLAMA_HOST"] == f"http://127.0.0.1:{port}"
        with socket.socket() as probe:
            probe.settimeout(0.2)
            assert probe.connect_ex(("127.0.0.1", port)) != 0
        return subprocess.CompletedProcess(args, 0,
            "Warning: could not connect to a running Ollama instance\nWarning: client version is 0.12.6\n", "")

    monkeypatch.setattr(installation.subprocess, "run", run)
    result = manager.verify_installation(expected_executable=candidate, timeout=2)
    assert result.status == "verified" and result.client_version == "0.12.6"
    assert len(calls) == 1
    assert len(homes) == 1 and not homes[0].exists()
    assert not list(foreign_home.iterdir())


@pytest.mark.parametrize("code,output", [
    (0, "ollama version is 0.12.6"),
    (0, "Warning: client version is 0.12.6\nWarning: client version is 0.13.0"),
    (0, "Warning: client version is arbitrary secret"),
    (1, "Warning: client version is 0.12.6"),
])
def test_invalid_version_not_success(manager, candidate, monkeypatch, code, output):
    monkeypatch.setattr(installation.subprocess, "run",
                        lambda args, **kw: subprocess.CompletedProcess(args, code, output, "secret"))
    result = manager.verify_installation(expected_executable=candidate)
    assert result.status == "unknown" and result.client_version is None
    assert result.failure.code == "installation_version_unverified"
    assert "secret" not in repr(result)


@pytest.mark.parametrize("error,code", [
    (subprocess.TimeoutExpired("private", 1), "installation_probe_timeout"),
    (PermissionError("private"), "installation_probe_failed"),
])
def test_probe_failure_is_sanitised(manager, candidate, monkeypatch, error, code):
    homes = []

    def run(*args, **kw):
        home = Path(kw["env"]["HOME"])
        homes.append(home)
        assert home.is_dir()
        (home / "partial-state").write_text("disposable", encoding="utf-8")
        raise error

    monkeypatch.setattr(installation.subprocess, "run", run)
    result = manager.verify_installation(expected_executable=candidate)
    assert result.status == "unknown" and result.failure.code == code
    assert "private" not in repr(result.failure)
    assert len(homes) == 1 and not homes[0].exists()


def test_probe_home_creation_failure_never_executes(manager, candidate, monkeypatch):
    def unavailable(**kwargs):
        raise PermissionError("private")
    monkeypatch.setattr(installation.tempfile, "TemporaryDirectory", unavailable)
    monkeypatch.setattr(installation.subprocess, "run", lambda *a, **kw: pytest.fail("execution"))
    result = manager.verify_installation(expected_executable=candidate)
    assert result.status == "unknown" and result.failure.code == "installation_probe_failed"
    assert "private" not in repr(result.failure)


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), True])
def test_invalid_timeout_fails_before_execution(manager, candidate, monkeypatch, timeout):
    monkeypatch.setattr(installation.subprocess, "run", lambda *a, **k: pytest.fail("execution"))
    with pytest.raises(ValueError):
        manager.verify_installation(expected_executable=candidate, timeout=timeout)

def test_macos_gui_launcher_is_never_a_cli_candidate(manager, tmp_path, monkeypatch):
    monkeypatch.setattr(installation, "_platform", lambda: "darwin")
    gui = tmp_path / "Ollama.app" / "Contents" / "MacOS" / "Ollama"
    gui.parent.mkdir(parents=True)
    gui.write_bytes(b"synthetic")
    gui.chmod(0o700)
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: [gui])
    assert manager.inspect_installation().status == "not_found"


def test_macos_bundle_cli_is_discovered(manager, tmp_path, monkeypatch):
    monkeypatch.setattr(installation, "_platform", lambda: "darwin")
    cli = tmp_path / "Ollama.app" / "Contents" / "Resources" / "ollama"
    cli.parent.mkdir(parents=True)
    cli.write_bytes(b"synthetic")
    cli.chmod(0o700)
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: [cli])
    assert manager.inspect_installation().executable == str(cli.resolve())


@pytest.mark.skipif(os.name != "posix", reason="POSIX symbolic-link and executable fixtures")
def test_macos_symlink_to_gui_is_rejected(manager, tmp_path, monkeypatch):
    monkeypatch.setattr(installation, "_platform", lambda: "darwin")
    gui = tmp_path / "Ollama.app" / "Contents" / "MacOS" / "Ollama"
    gui.parent.mkdir(parents=True)
    gui.write_bytes(b"synthetic")
    gui.chmod(0o700)
    alias = tmp_path / "ollama"
    alias.symlink_to(gui)
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: [alias])
    assert manager.inspect_installation().status == "not_found"


@pytest.mark.skipif(os.name != "posix", reason="POSIX executable fixture, not a real Ollama installation")
def test_explicit_cli_probe_runs_real_synthetic_process(manager, tmp_path, monkeypatch):
    cli = tmp_path / "ollama"
    cli.write_text(
        '#!/bin/sh\n'
        '[ "$1" = "--version" ] || exit 2\n'
        '[ -z "$OPENAI_API_KEY" ] || exit 3\n'
        '[ "$NO_PROXY" = "*" ] || exit 4\n'
        'case "$OLLAMA_HOST" in http://127.0.0.1:*) ;; *) exit 5 ;; esac\n'
        '[ -n "$HOME" ] && [ -d "$HOME" ] || exit 6\n'
        '[ "$USERPROFILE" = "$HOME" ] && [ "$TMPDIR" = "$HOME" ] || exit 7\n'
        'printf "probe" > "$HOME/cli-created-state" || exit 8\n'
        'printf "Warning: client version is 0.12.6\\n"\n',
        encoding="utf-8",
    )
    cli.chmod(0o700)
    monkeypatch.setenv("OPENAI_API_KEY", "private")
    monkeypatch.setattr(ollama_service, "_strict_ollama_binary_candidates", lambda: [cli])
    result = manager.verify_installation(expected_executable=str(cli.resolve()), timeout=3)
    assert result.status == "verified" and result.client_version == "0.12.6"


def test_strict_discovery_continues_past_current_directory_and_relative_path(
    manager, tmp_path, monkeypatch,
):
    """Exercise real PATH enumeration, not a mocked candidate list."""
    name = "ollama.exe" if os.name == "nt" else "ollama"
    cwd = tmp_path / "cwd"
    relative = cwd / "relative"
    trusted = tmp_path / "other"
    for directory in (cwd, relative, trusted):
        directory.mkdir()
        binary = directory / name
        binary.write_bytes(b"synthetic")
        binary.chmod(0o700)
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("PATH", os.pathsep.join(("", str(cwd), "relative", str(trusted))))
    monkeypatch.setattr(ollama_service.shutil, "which", lambda *a: pytest.fail("legacy lookup"))
    assert manager.inspect_installation().executable == str((trusted / name).resolve())


def test_strict_discovery_keeps_absolute_path_order(manager, tmp_path, monkeypatch):
    name = "ollama.exe" if os.name == "nt" else "ollama"
    first, second = tmp_path / "first", tmp_path / "second"
    for directory in (first, second):
        directory.mkdir()
        binary = directory / name
        binary.write_bytes(b"synthetic")
        binary.chmod(0o700)
    monkeypatch.setenv("PATH", os.pathsep.join((str(first), str(second), str(first))))
    candidates = ollama_service._strict_ollama_binary_candidates()
    assert candidates[:2] == [first / name, second / name]
    assert candidates.count(first / name) == 1
    assert manager.inspect_installation().executable == str((first / name).resolve())



@pytest.mark.skipif(os.name != "nt", reason="Native Windows filesystem and profile discovery")
@pytest.mark.parametrize("scenario", [
    "localappdata", "profile", "missing", "directory", "relative", "path", "none",
])
def test_windows_discovery_without_path_refresh(manager, tmp_path, monkeypatch, scenario):
    """Exercise the public read-only inspection using real Windows paths."""
    cwd = tmp_path / "cwd"
    profile = tmp_path / "profile"
    local = tmp_path / "local"
    path_dir = tmp_path / "path"
    for directory in (cwd, profile, local, path_dir):
        directory.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("PATH", str(path_dir))
    assert Path.home() == profile
    monkeypatch.setattr(ollama_service.shutil, "which", lambda *a: pytest.fail("legacy lookup"))
    monkeypatch.setattr(installation.subprocess, "run", lambda *a, **kw: pytest.fail("execution"))
    monkeypatch.setattr(installation.subprocess, "Popen", lambda *a, **kw: pytest.fail("execution"))

    def synthetic_cli(root):
        cli = root / "Programs" / "Ollama" / "ollama.exe"
        cli.parent.mkdir(parents=True)
        cli.write_bytes(b"synthetic, never execute")
        return cli

    profile_cli = None
    if scenario != "none":
        profile_cli = synthetic_cli(profile / "AppData" / "Local")
    expected = profile_cli
    if scenario in ("localappdata", "path"):
        expected = synthetic_cli(local)
    if scenario == "profile":
        monkeypatch.delenv("LOCALAPPDATA")
    elif scenario == "directory":
        (local / "Programs" / "Ollama" / "ollama.exe").mkdir(parents=True)
    elif scenario == "relative":
        synthetic_cli(cwd / "relative")
        monkeypatch.setenv("LOCALAPPDATA", "relative")
    elif scenario == "path":
        expected = path_dir / "ollama.exe"
        expected.write_bytes(b"synthetic, never execute")

    result = manager.inspect_installation()
    assert result.client_version is None
    assert result.failure is None
    if expected is None:
        assert result.status == "not_found" and result.executable is None
    else:
        assert result.status == "candidate_found"
        assert result.executable == str(expected.resolve())


def test_legacy_discovery_keeps_existing_which_first(tmp_path, monkeypatch):
    legacy = tmp_path / "ollama"
    monkeypatch.setattr(ollama_service.shutil, "which", lambda name: str(legacy))
    assert ollama_service.ollama_binary_candidates()[0] == legacy


@pytest.fixture
def official_release(tmp_path, monkeypatch):
    import hashlib
    import io
    import json
    from contextlib import contextmanager

    monkeypatch.setattr(installation, "_platform", lambda: "linux")
    monkeypatch.setattr(installation.platform, "machine", lambda: "x86_64")
    asset = tmp_path.resolve() / "ollama-linux-amd64.tar.zst"
    asset.write_bytes(b"synthetic distribution, never execute")
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    metadata = {
        "tag_name": "v0.40.18", "draft": False, "prerelease": False,
        "assets": [{
            "name": asset.name, "state": "uploaded", "size": asset.stat().st_size,
            "digest": "sha256:" + digest,
            "browser_download_url": "https://github.com/ollama/ollama/releases/download/v0.40.18/" + asset.name,
        }],
    }
    requests = []

    class Response(io.BytesIO):
        status = 200
        headers = {}
        length = 0

    @contextmanager
    def peer(request, **kwargs):
        assert request.full_url == "https://api.github.com/repos/ollama/ollama/releases/tags/v0.40.18"
        assert kwargs["follow_redirects"] is False and kwargs["use_proxies"] is False
        assert kwargs["strict_ndjson"] is True
        assert request.get_header("Accept-encoding") == "identity"
        requests.append(request)
        with Response(json.dumps(metadata).encode()) as response:
            yield response

    monkeypatch.setattr(installation, "urlopen", peer)
    return asset, digest, metadata, requests


def test_official_distribution_hashes_staged_bytes(manager, official_release):
    asset, digest, _, requests = official_release
    plan = manager.plan_installation(action="update")
    assert manager.validate_installation_distribution(plan, artifact=asset, release_version="0.40.18") == digest
    assert len(requests) == 1


@pytest.mark.parametrize("change,code", [
    ("wrong_tag", "release_metadata"), ("draft", "release_metadata"),
    ("prerelease", "release_metadata"), ("duplicate", "release_asset"),
    ("wrong_url", "release_asset"), ("missing_digest", "release_asset"),
    ("wrong_size", "distribution_size"), ("wrong_digest", "distribution_digest"),
    ("changed_file", "distribution_digest"),
])
def test_distribution_rejects_unverified_evidence(manager, official_release, change, code):
    from modelito.runtime import RuntimeOperationError

    asset, _, metadata, _ = official_release
    entry = metadata["assets"][0]
    if change == "wrong_tag":
        metadata["tag_name"] = "v0.40.17"
    elif change in ("draft", "prerelease"):
        metadata[change] = True
    elif change == "duplicate":
        metadata["assets"].append(dict(entry))
    elif change == "wrong_url":
        entry["browser_download_url"] = "https://example.invalid/" + asset.name
    elif change == "missing_digest":
        entry.pop("digest")
    elif change == "wrong_size":
        entry["size"] += 1
    elif change == "wrong_digest":
        entry["digest"] = "sha256:" + "0" * 64
    elif change == "changed_file":
        asset.write_bytes(b"x" * entry["size"])
    with pytest.raises(RuntimeOperationError) as error:
        manager.validate_installation_distribution(
            manager.plan_installation(), artifact=asset, release_version="0.40.18",
        )
    # A recently rewritten file can also expose a changed identity/timestamp
    # during the held-file checks on Windows. Both outcomes are safe refusal;
    # the independent wrong_digest case still requires the exact digest error.
    if change == "changed_file":
        assert error.value.code in {"distribution_changed", "distribution_digest"}
    else:
        assert error.value.code == code


@pytest.mark.parametrize("framing,valid", [
    ("length", True), ("chunked", True), ("close", True),
    ("short_length", False), ("missing_trailer", False),
    ("bad_chunk_delimiter", False), ("duplicate_length", False),
    ("ambiguous", False), ("encoded", False),
])
def test_official_metadata_requires_complete_http_framing(
    manager, official_release, monkeypatch, framing, valid,
):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from modelito._http_deadline import urlopen
    from modelito.runtime import RuntimeOperationError

    asset, digest, metadata, _ = official_release
    body = json.dumps(metadata).encode()
    length = b"Content-Length: " + str(len(body)).encode() + b"\r\n"
    chunk_header = b"Transfer-Encoding: chunked\r\n"
    chunk = format(len(body), "x").encode() + b"\r\n" + body
    headers, payload = {
        "length": (length, body),
        "close": (b"", body),
        "short_length": (b"Content-Length: " + str(len(body) + 10).encode() + b"\r\n", body),
        "chunked": (chunk_header, chunk + b"\r\n0\r\n\r\n"),
        "missing_trailer": (chunk_header, chunk + b"\r\n0\r\n"),
        "bad_chunk_delimiter": (chunk_header, chunk + b"xx0\r\n\r\n"),
        "duplicate_length": (length + length, body),
        "ambiguous": (length + chunk_header, chunk + b"\r\n0\r\n\r\n"),
        "encoded": (length + b"Content-Encoding: gzip\r\n", body),
    }[framing]
    requests = []

    class Peer(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.close_connection = True
            self.connection.sendall(
                b"HTTP/1.1 200 OK\r\nConnection: close\r\n" + headers + b"\r\n" + payload
            )

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Peer) as server:
        server.timeout = 3
        thread = threading.Thread(target=server.handle_request, daemon=True)
        monkeypatch.setattr(installation, "urlopen", urlopen)
        monkeypatch.setattr(installation, "_RELEASE_API", f"http://127.0.0.1:{server.server_port}/")
        thread.start()
        try:
            kwargs = dict(artifact=asset, release_version="0.40.18", timeout=3)
            if valid:
                assert manager.validate_installation_distribution(manager.plan_installation(), **kwargs) == digest
            else:
                with pytest.raises(RuntimeOperationError) as error:
                    manager.validate_installation_distribution(manager.plan_installation(), **kwargs)
                assert error.value.code == "release_metadata"
        finally:
            thread.join(4)
        assert not thread.is_alive()
    assert requests == ["/0.40.18"]


@pytest.mark.skipif(os.name != "nt", reason="Windows path/descriptor timestamp representation")
def test_distribution_windows_distinct_stable_descriptor_timestamps(manager, official_release, monkeypatch):
    asset, digest, _, _ = official_release
    real_fstat = os.fstat

    class ShiftedStat:
        def __init__(self, actual):
            self.actual = actual
            self.st_mtime_ns = actual.st_mtime_ns + 100

        def __getattr__(self, name):
            return getattr(self.actual, name)

    monkeypatch.setattr(installation.os, "fstat", lambda fd: ShiftedStat(real_fstat(fd)))
    assert manager.validate_installation_distribution(
        manager.plan_installation(), artifact=asset, release_version="0.40.18",
    ) == digest


def test_distribution_refuses_descriptor_change_after_open(manager, official_release, monkeypatch):
    from modelito.runtime import RuntimeOperationError

    asset, _, _, _ = official_release
    real_fstat = os.fstat
    count = 0

    class ChangedStat:
        def __init__(self, actual):
            self.actual = actual
            self.st_mtime_ns = actual.st_mtime_ns + 100

        def __getattr__(self, name):
            return getattr(self.actual, name)

    def changed(fd):
        nonlocal count
        result = real_fstat(fd)
        count += 1
        return ChangedStat(result) if count > 1 else result

    monkeypatch.setattr(installation.os, "fstat", changed)
    with pytest.raises(RuntimeOperationError) as error:
        manager.validate_installation_distribution(
            manager.plan_installation(), artifact=asset, release_version="0.40.18",
        )
    assert error.value.code == "distribution_changed"
    assert count >= 2


def test_distribution_refuses_replacement_during_metadata_lookup(manager, official_release, monkeypatch):
    from modelito.runtime import RuntimeOperationError

    asset, digest, _, _ = official_release
    size = asset.stat().st_size
    # Keep the old inode alive so replacing it cannot reuse that identity.
    def official_asset(*args):
        asset.rename(asset.with_name("previous"))
        asset.write_bytes(b"x" * size)
        return size, digest

    monkeypatch.setattr(installation, "_official_asset", official_asset)
    with pytest.raises(RuntimeOperationError) as error:
        manager.validate_installation_distribution(
            manager.plan_installation(), artifact=asset, release_version="0.40.18",
        )
    assert error.value.code == "distribution_changed"


def test_distribution_cancelled_before_metadata_lookup(manager, official_release):
    from modelito.runtime import CancellationToken, RuntimeCancelledError

    asset, _, _, requests = official_release
    token = CancellationToken()
    token.cancel()
    with pytest.raises(RuntimeCancelledError):
        manager.validate_installation_distribution(
            manager.plan_installation(), artifact=asset, release_version="0.40.18",
            cancellation=token,
        )
    assert not requests


def test_distribution_rejects_wrong_scope_before_network(manager, official_release):
    from dataclasses import replace

    asset, _, _, requests = official_release
    plan = manager.plan_installation()
    for changed in (replace(plan, endpoint="http://remote.invalid"), replace(plan, download_url="https://example.invalid")):
        with pytest.raises(ValueError):
            manager.validate_installation_distribution(changed, artifact=asset, release_version="0.40.18")
    for version in ("latest", "../0.40.18", "v0.40.18"):
        with pytest.raises(ValueError):
            manager.validate_installation_distribution(plan, artifact=asset, release_version=version)
    with pytest.raises(ValueError):
        manager.validate_installation_distribution(plan, artifact=asset.with_name("install.sh"), release_version="0.40.18")
    assert not requests


@pytest.mark.skipif(os.name != "posix", reason="POSIX FIFO and symlink fixtures")
def test_distribution_rejects_symlink_and_fifo_before_network(manager, official_release):
    from modelito.runtime import RuntimeOperationError

    asset, _, _, requests = official_release
    target = asset.with_name("target")
    asset.rename(target)
    asset.symlink_to(target)
    with pytest.raises(RuntimeOperationError):
        manager.validate_installation_distribution(manager.plan_installation(), artifact=asset, release_version="0.40.18")
    asset.unlink()
    os.mkfifo(asset)
    with pytest.raises(RuntimeOperationError):
        manager.validate_installation_distribution(manager.plan_installation(), artifact=asset, release_version="0.40.18")
    assert not requests


@pytest.mark.parametrize("system,machine,name", [
    ("darwin", "arm64", "Ollama.dmg"), ("darwin", "x86_64", "Ollama.dmg"),
    ("win32", "AMD64", "OllamaSetup.exe"), ("win32", "ARM64", "OllamaSetup.exe"),
    ("linux", "aarch64", "ollama-linux-arm64.tar.zst"),
    ("linux", "x86_64", "ollama-linux-amd64.tar.zst"),
])
def test_distribution_asset_is_platform_bound(monkeypatch, system, machine, name):
    monkeypatch.setattr(installation, "_platform", lambda: system)
    monkeypatch.setattr(installation.platform, "machine", lambda: machine)
    assert installation._distribution_asset() == name


def test_resume_checks_scope_consent_and_exact_version(manager, candidate, monkeypatch):
    from dataclasses import replace

    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "Warning: client version is 0.40.18\n", "")

    monkeypatch.setattr(installation.subprocess, "run", run)
    plan = manager.plan_installation(action="update")
    for changed, confirmed in ((replace(plan, application_id="other"), True), (plan, False)):
        with pytest.raises(ValueError):
            manager.resume_installation(
                changed, expected_executable=candidate, release_version="0.40.18",
                user_step_completed=confirmed,
            )
    assert not calls
    wrong = manager.resume_installation(
        plan, expected_executable=candidate, release_version="0.40.19", user_step_completed=True,
    )
    assert wrong.status == "unknown" and wrong.failure.code == "installation_version_changed"
    assert wrong.client_version is None
    right = manager.resume_installation(
        plan, expected_executable=candidate, release_version="0.40.18", user_step_completed=True,
    )
    assert right.status == "verified" and right.client_version == "0.40.18"
    assert len(calls) == 2
