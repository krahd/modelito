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


def test_client_probe_isolated_from_ambient_server_and_credentials(manager, candidate, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "https://remote.example")
    monkeypatch.setenv("HTTP_PROXY", "http://remote.example")
    monkeypatch.setenv("OPENAI_API_KEY", "private")
    calls = []

    def run(args, **kw):
        calls.append(args)
        assert args == [candidate, "--version"]
        assert kw["stdin"] == subprocess.DEVNULL and kw["timeout"] == 2
        assert kw["env"]["NO_PROXY"] == "*"
        assert "HTTP_PROXY" not in kw["env"] and "OPENAI_API_KEY" not in kw["env"]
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
    def run(*args, **kw):
        raise error
    monkeypatch.setattr(installation.subprocess, "run", run)
    result = manager.verify_installation(expected_executable=candidate)
    assert result.status == "unknown" and result.failure.code == code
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


def test_legacy_discovery_keeps_existing_which_first(tmp_path, monkeypatch):
    legacy = tmp_path / "ollama"
    monkeypatch.setattr(ollama_service.shutil, "which", lambda name: str(legacy))
    assert ollama_service.ollama_binary_candidates()[0] == legacy
