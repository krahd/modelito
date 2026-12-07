"""The native OS handoff is explicitly consented and never installation success.

All fixtures are synthetic. No real installer or GUI program is executed.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import subprocess
import sys
import time

import pytest

from modelito._windows_private_state import WindowsDistributionGuard

from modelito import _runtime_installation as installation
from modelito.runtime import CancellationToken, RuntimeCancelledError, RuntimeManager, RuntimeOperationError

REAL_WINDOWS_POWERSHELL = installation._native_windows_powershell


@pytest.fixture(autouse=True)
def trusted_os_path(tmp_path, monkeypatch):
    # No real PowerShell or native installer is ever invoked by this suite.
    monkeypatch.setattr(
        installation, "_native_windows_powershell",
        lambda: (tmp_path / "trusted" / "powershell.exe", tmp_path / "trusted"),
    )


@pytest.fixture
def setup(tmp_path, monkeypatch):
    manager = RuntimeManager(endpoint="http://127.0.0.1:11434", application_id="handoff")
    monkeypatch.setattr(installation, "_platform", lambda: "win32")
    monkeypatch.setattr(installation.platform, "machine", lambda: "AMD64")
    asset = tmp_path / "OllamaSetup.exe"
    asset.write_bytes(b"safe unsigned synthetic test fixture")
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    calls = {"validate": [], "signature": [], "open": []}
    pinned = False

    @contextmanager
    def guard(path):
        nonlocal pinned
        assert path == str(asset) and not pinned
        pinned = True
        try:
            yield WindowsDistributionGuard(path, path, path)
        finally:
            pinned = False

    monkeypatch.setattr(installation, "guard_windows_distribution", guard)

    def validate(manager_arg, plan, path, release, timeout, cancellation):
        calls["validate"].append((path, release))
        assert manager_arg is manager and path == asset and release == "0.40.18"
        assert timeout > 0
        return digest

    def signature(path, deadline, token):
        assert pinned
        calls["signature"].append(path)

    def open_file(path, deadline, token):
        assert pinned
        calls["open"].append(installation.Path(path.verification_path))

    monkeypatch.setattr(installation, "validate_installation_distribution", validate)
    monkeypatch.setattr(installation, "_verify_windows_installer_signature", signature)
    monkeypatch.setattr(installation, "_open_windows_installer", open_file)
    return manager, asset, calls, digest


def handoff(manager, asset, **kwargs):
    return manager.handoff_installation_distribution(
        manager.plan_installation(), artifact=asset,
        release_version="0.40.18", confirmed=True, timeout=3, **kwargs,
    )


def test_signed_windows_explicit_handoff_remains_awaiting_user(setup):
    manager, asset, calls, _ = setup
    plan = handoff(manager, asset)
    assert plan.status == "awaiting_user"
    assert plan.action == "install"
    assert calls == {
        "validate": [(asset, "0.40.18")],
        "signature": [asset], "open": [asset],
    }
    assert asset.read_bytes() == b"safe unsigned synthetic test fixture"


def test_consent_refused_before_metadata_or_os_operations(setup):
    manager, asset, calls, _ = setup
    with pytest.raises(ValueError):
        manager.handoff_installation_distribution(
            manager.plan_installation(), artifact=asset, release_version="0.40.18",
            confirmed=False,
        )
    assert all(not events for events in calls.values())


def test_linux_tar_archive_is_not_executed(setup, monkeypatch):
    manager, _, calls, _ = setup
    monkeypatch.setattr(installation, "_platform", lambda: "linux")
    monkeypatch.setattr(installation.platform, "machine", lambda: "x86_64")
    with pytest.raises(RuntimeOperationError) as error:
        manager.handoff_installation_distribution(
            manager.plan_installation(), artifact="/tmp/ollama-linux-amd64.tar.zst",
            release_version="0.40.18", confirmed=True,
        )
    assert error.value.code == "interactive_install_unsupported"
    assert all(not events for events in calls.values())


def test_changed_distribution_after_signature_is_not_executed(setup, monkeypatch):
    manager, asset, calls, _ = setup

    def signed_then_mutated(path, _deadline, _token):
        calls["signature"].append(path)
        path.write_bytes(b"changed bytes after signature")

    monkeypatch.setattr(installation, "_verify_windows_installer_signature", signed_then_mutated)
    with pytest.raises(RuntimeOperationError) as error:
        handoff(manager, asset)
    assert error.value.code in {"distribution_digest", "distribution_changed"}
    assert calls["open"] == []


def test_missing_or_ambiguous_distribution_is_not_executed(setup):
    manager, asset, calls, _ = setup
    with pytest.raises(ValueError):
        handoff(manager, asset.with_name("different.exe"))
    assert all(not events for events in calls.values())


def test_cancellation_before_verification_and_launch(setup):
    manager, asset, calls, _ = setup
    cancellation = CancellationToken()
    cancellation.cancel()
    with pytest.raises(RuntimeCancelledError):
        handoff(manager, asset, cancellation=cancellation)
    assert all(not events for events in calls.values())


def test_mac_os_refuses_unbound_launchservices_handoff(setup, monkeypatch, tmp_path):
    manager, _, calls, _ = setup
    monkeypatch.setattr(installation, "_platform", lambda: "darwin")
    monkeypatch.setattr(installation.platform, "machine", lambda: "arm64")
    asset = tmp_path / "Ollama.dmg"
    asset.write_bytes(b"verified synthetic dmg data")
    monkeypatch.setattr(installation.subprocess, "run",
                        lambda *a, **kw: pytest.fail("Unbound OS launch"))
    with pytest.raises(RuntimeOperationError) as error:
        handoff(manager, asset)
    assert error.value.code == "installer_handoff_unbound"
    assert all(not events for events in calls.values())


def test_guard_failure_does_not_fall_back_to_path_launch(setup, monkeypatch):
    manager, asset, calls, _ = setup

    @contextmanager
    def refused(_path):
        raise installation.WindowsPrivateStateError("child_open_failed")
        yield  # pragma: no cover

    monkeypatch.setattr(installation, "guard_windows_distribution", refused)
    with pytest.raises(RuntimeOperationError) as error:
        handoff(manager, asset)
    assert error.value.code == "installer_handoff_unbound"
    assert not calls["signature"] and not calls["open"]


def test_changed_bytes_before_guard_are_rejected_before_signature(setup, monkeypatch):
    manager, asset, calls, _ = setup

    @contextmanager
    def changed(path):
        asset.write_bytes(b"replaced between validation and guard")
        yield WindowsDistributionGuard(path, path, path)

    monkeypatch.setattr(installation, "guard_windows_distribution", changed)
    with pytest.raises(RuntimeOperationError) as error:
        handoff(manager, asset)
    assert error.value.code in {"distribution_digest", "distribution_changed"}
    assert not calls["signature"] and not calls["open"]


def test_native_authenticode_uses_fixed_command_and_minimal_environment(tmp_path, monkeypatch):
    path = tmp_path / "OllamaSetup.exe"
    path.write_text("synthetic", encoding="utf-8")
    monkeypatch.setenv("SystemRoot", "/malicious-ambient-root")
    monkeypatch.setenv("OPENAI_API_KEY", "private-secret")
    observed = []

    def fake(command, **kwargs):
        observed.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "signature_valid\n", "")

    monkeypatch.setattr(installation.subprocess, "run", fake)
    installation._verify_windows_installer_signature(
        path, time.monotonic() + 5, CancellationToken(),
    )
    command, options = observed[0]
    assert "-NonInteractive" in command and "-NoProfile" in command
    assert str(path) not in " ".join(command)
    assert options["env"]["MODELITO_VERIFIED_INSTALLER"] == str(path)
    assert options["env"]["SystemRoot"] == str(tmp_path / "trusted")
    assert "OPENAI_API_KEY" not in options["env"]


@pytest.mark.parametrize("status,output", [(1, "signature_valid\n"), (0, "untrusted")])
def test_invalid_authenticode_refuses_handoff_without_private_diagnostics(
    tmp_path, monkeypatch, status, output,
):
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(installation.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, status, output, "private"))
    with pytest.raises(RuntimeOperationError) as result:
        installation._verify_windows_installer_signature(
            tmp_path / "OllamaSetup.exe", time.monotonic() + 5, CancellationToken(),
        )
    assert result.value.code == "distribution_signature"
    assert "private" not in str(result.value)


def test_windows_installer_handoff_has_no_ambient_provider_keys(tmp_path, monkeypatch):
    path = tmp_path / "OllamaSetup.exe"
    path.write_text("synthetic", encoding="utf-8")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "private-user-credential")
    seen = []

    def fake(guard, **kwargs):
        seen.append((guard, kwargs))

    monkeypatch.setattr(installation, "launch_guarded_windows_image", fake)
    guard = WindowsDistributionGuard(str(path), str(path), "native-test")
    installation._open_windows_installer(
        guard, time.monotonic() + 5, CancellationToken(),
    )
    observed, kwargs = seen[0]
    assert observed is guard and kwargs["arguments"] == ()
    assert kwargs["cwd"] == str(tmp_path / "trusted")
    assert kwargs["environment"]["SystemRoot"] == str(tmp_path / "trusted")
    assert "OPENAI_API_KEY" not in kwargs["environment"]
    assert "wait_for_exit" not in kwargs


def test_windows_launch_failure_does_not_retry(tmp_path, monkeypatch):
    seen = []

    def fail(*args, **kwargs):
        seen.append(args)
        raise OSError("synthetic elevation required")

    monkeypatch.setattr(installation, "launch_guarded_windows_image", fail)
    with pytest.raises(RuntimeOperationError) as error:
        installation._open_windows_installer(
            WindowsDistributionGuard("verified", "application", "native"),
            time.monotonic() + 5, CancellationToken(),
        )
    assert error.value.code == "installer_handoff_failed"
    assert len(seen) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Requires actual Win32 system directory")
def test_real_windows_system_powershell_cannot_be_ambiently_substituted(monkeypatch):
    monkeypatch.setenv("SystemRoot", "C:\\malicious-not-the-system-root")
    powershell, root = REAL_WINDOWS_POWERSHELL()
    assert root.is_absolute()
    assert powershell.is_file()
    assert powershell.parent.parent.parent in {root / "System32", root / "SysWOW64"}
