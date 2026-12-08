"""Offline regressions for the separately gated Windows distribution check."""
from contextlib import contextmanager
import hashlib
import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest

from modelito._windows_private_state import WindowsDistributionGuard, WindowsPrivateStateError

spec = importlib.util.spec_from_file_location(
    "hosted_windows_distribution",
    Path(__file__).parents[1] / "scripts/check_hosted_windows_distribution.py",
)
hosted = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosted)


@pytest.fixture
def gate():
    return {"GITHUB_ACTIONS": "true", "MODELITO_ACCEPTANCE_RUNNER": "github-hosted",
            "GITHUB_REPOSITORY": "krahd/modelito"}


def test_windows_scope(gate):
    hosted.check_scope(True, "win32", "AMD64", gate)


@pytest.mark.parametrize("key,value", [
    ("GITHUB_ACTIONS", "false"),
    ("MODELITO_ACCEPTANCE_RUNNER", "self-hosted"),
    ("GITHUB_REPOSITORY", "other/modelito"),
])
def test_scope_refuses_wrong_context(gate, key, value):
    gate[key] = value
    with pytest.raises(hosted.AcceptanceFailure):
        hosted.check_scope(True, "win32", "AMD64", gate)


@pytest.mark.parametrize("allowed,system,machine", [
    (False, "win32", "AMD64"), (True, "linux", "AMD64"), (True, "win32", "ARM64"),
])
def test_scope_requires_consent_and_native_x64(gate, allowed, system, machine):
    with pytest.raises(hosted.AcceptanceFailure):
        hosted.check_scope(allowed, system, machine, gate)


def test_only_expected_staged_path(tmp_path):
    stage = tmp_path.resolve() / "modelito-native-release"
    stage.mkdir()
    artifact = stage / hosted.ASSET
    artifact.write_bytes(b"fixture")
    hosted.check_path(artifact, tmp_path)
    elsewhere = tmp_path / hosted.ASSET
    elsewhere.write_bytes(b"fixture")
    with pytest.raises(hosted.AcceptanceFailure):
        hosted.check_path(elsewhere, tmp_path)


@pytest.mark.parametrize("case", ["valid", "wrong_digest", "changed_after_signature", "guard_refused"])
def test_signature_follows_guard_and_digest(monkeypatch, tmp_path, case):
    artifact = tmp_path / hosted.ASSET
    artifact.write_bytes(b"fixture")
    digest = hashlib.sha256(b"fixture").hexdigest()
    monkeypatch.setattr(hosted, "SHA256", digest)
    manager = Mock()
    manager.validate_installation_distribution.return_value = (
        "0" * 64 if case == "wrong_digest" else digest
    )
    signature = Mock()
    pinned = False

    @contextmanager
    def guard(path):
        nonlocal pinned
        if case == "guard_refused":
            raise hosted.AcceptanceFailure("guard_refused")
        assert path == str(artifact)
        pinned = True
        try:
            yield WindowsDistributionGuard(path, path, path)
        finally:
            pinned = False

    def checked_signature(path, _deadline, _token):
        assert pinned and path == artifact
        signature(path)
        if case == "changed_after_signature":
            path.write_bytes(b"changed")

    monkeypatch.setattr(hosted, "guard_windows_distribution", guard)
    monkeypatch.setattr(hosted, "_verify_windows_installer_signature", checked_signature)
    report = {}
    if case == "valid":
        hosted.verify_staged(artifact, manager, report)
        assert report["windows_authenticode_valid"] is True
        assert report["guarded_official_asset_verified"] is True
    else:
        with pytest.raises((hosted.AcceptanceFailure, hosted.RuntimeOperationError)):
            hosted.verify_staged(artifact, manager, report)
        assert "windows_authenticode_valid" not in report
    if case in {"wrong_digest", "guard_refused"}:
        signature.assert_not_called()
    else:
        signature.assert_called_once_with(artifact)
    manager.validate_installation_distribution.assert_called_once_with(
        manager.plan_installation.return_value, artifact=artifact,
        release_version=hosted.RELEASE, timeout=300,
    )


@pytest.mark.parametrize("returncode", [0, 1])
def test_benign_image_probe_uses_fixed_command_without_installer(monkeypatch, tmp_path, returncode):
    system_root = tmp_path / "Windows"
    cmd = system_root / "System32" / "cmd.exe"
    cmd.parent.mkdir(parents=True)
    cmd.write_bytes(b"harmless synthetic fixture")
    stage = tmp_path / "stage"
    stage.mkdir()
    asset = stage / hosted.ASSET
    asset.write_bytes(b"must not be launched")
    monkeypatch.setattr(hosted, "_native_windows_powershell", lambda: (cmd, system_root))
    monkeypatch.setenv("OPENAI_API_KEY", "secret-fixture")
    observed = []
    pinned = False

    @contextmanager
    def guard(path):
        nonlocal pinned
        assert Path(path).name == "modelito-native-image-probe.exe"
        pinned = True
        try:
            yield WindowsDistributionGuard(path, path, path)
        finally:
            pinned = False

    def launch(guard, **kwargs):
        assert pinned
        observed.append((guard, kwargs))
        assert Path(guard.application_path).read_bytes() == cmd.read_bytes()
        kwargs["before_resume"]()
        if guard.native_image_path.endswith(".wrong"):
            raise WindowsPrivateStateError("guarded_image_identity_mismatch")
        kwargs["before_resume"]()
        return returncode

    monkeypatch.setattr(hosted, "guard_windows_distribution", guard)
    monkeypatch.setattr(hosted, "launch_guarded_windows_image", launch)
    report = {}
    if returncode:
        with pytest.raises(hosted.AcceptanceFailure, match="native_guarded_image_creation_failed"):
            hosted.check_native_image_creation(stage, report)
    else:
        hosted.check_native_image_creation(stage, report)
        assert report["guarded_benign_image_creation"] is True
        assert not (stage / "modelito-native-image-probe.exe").exists()
    assert len(observed) == 3
    guard, kwargs = observed[2]
    assert report["cancelled_suspended_image_cleaned"] is True
    assert kwargs["arguments"] == ("/d", "/c", "exit", "/b", "0")
    assert kwargs["wait_for_exit"] is True
    assert "OPENAI_API_KEY" not in kwargs["environment"]
    assert observed[0][0].native_image_path == guard.native_image_path + ".wrong"
    assert asset.read_bytes() == b"must not be launched"


def test_probe_only_preserves_phase_and_never_verifies_installer(monkeypatch, tmp_path):
    from argparse import Namespace

    monkeypatch.setattr(hosted, "check_scope", lambda *args: None)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    verify = Mock(side_effect=AssertionError("installer verification not requested"))
    monkeypatch.setattr(hosted, "verify_staged", verify)
    def probe(stage, report):
        assert stage.is_dir() and not list(stage.iterdir())
        report["native_probe_phase"] = "complete"
    monkeypatch.setattr(hosted, "check_native_image_creation", probe)
    report = {}
    hosted.run(Namespace(allow_native=True, probe_only=True, artifact=None), report)
    assert report["result"] == "passed"
    assert report["native_probe_phase"] == "complete"
    verify.assert_not_called()


def test_acquire_mode_uses_fixed_stage_and_never_executes_installer(monkeypatch, tmp_path):
    from argparse import Namespace

    monkeypatch.setattr(hosted, "check_scope", lambda *args: None)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    manager = Mock()
    manager.plan_installation.return_value.status = "awaiting_user"
    monkeypatch.setattr(hosted, "RuntimeManager", lambda **kwargs: manager)
    asset = tmp_path.resolve() / "modelito-native-release" / hosted.ASSET

    def acquire(runtime, plan, target, release, size, digest, report, **kwargs):
        assert runtime is manager and plan is manager.plan_installation.return_value
        assert target == asset and release == hosted.RELEASE
        assert size == hosted.SIZE and digest == hosted.SHA256
        assert kwargs == {"exercise_refusals": True}
        target.parent.mkdir()
        target.write_bytes(b"fixture")
        report["acquisition"] = "public_download_and_revalidation"

    monkeypatch.setattr(hosted, "acquire_fresh", acquire)
    verify = Mock()
    monkeypatch.setattr(hosted, "verify_staged", verify)
    report = {}
    hosted.run(Namespace(allow_native=True, probe_only=False, acquire=True, artifact=None), report)
    verify.assert_called_once_with(asset, manager, report)
    assert report["result"] == "passed"
    manager.handoff_installation_distribution.assert_not_called()
    manager.resume_installation.assert_not_called()
    manager.start.assert_not_called()
