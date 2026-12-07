"""Offline regressions for the separately gated Windows distribution check."""
import hashlib
import importlib.util
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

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


@pytest.mark.parametrize("code,output", [(0, "signature_valid"), (1, ""), (0, "UnknownError")])
def test_signature_only_accepts_positive_os_result(monkeypatch, tmp_path, code, output):
    monkeypatch.setenv("SystemRoot", str(tmp_path.resolve()))
    monkeypatch.setenv("SECRET_FIXTURE", "not forwarded")
    run = Mock(return_value=subprocess.CompletedProcess([], code, output, ""))
    monkeypatch.setattr(hosted.subprocess, "run", run)
    artifact = tmp_path / hosted.ASSET
    if code == 0 and output == "signature_valid":
        hosted.verify_authenticode(artifact)
    else:
        with pytest.raises(hosted.AcceptanceFailure):
            hosted.verify_authenticode(artifact)
    args, kwargs = run.call_args
    assert args[0][0].endswith("powershell.exe")
    assert str(artifact) not in args[0]
    assert "Get-AuthenticodeSignature -LiteralPath" in args[0][-1]
    assert kwargs["env"]["MODELITO_ACCEPTANCE_ARTIFACT"] == str(artifact)
    assert "SECRET_FIXTURE" not in kwargs["env"]


@pytest.mark.parametrize("case", ["valid", "wrong_digest", "changed_after_signature"])
def test_signature_follows_digest_and_rechecks_bytes(monkeypatch, tmp_path, case):
    artifact = tmp_path / hosted.ASSET
    artifact.write_bytes(b"fixture")
    digest = hashlib.sha256(b"fixture").hexdigest()
    monkeypatch.setattr(hosted, "SHA256", digest)
    manager = Mock()
    manager.validate_installation_distribution.return_value = (
        "0" * 64 if case == "wrong_digest" else digest
    )
    signature = Mock()
    if case == "changed_after_signature":
        signature.side_effect = lambda path: path.write_bytes(b"changed")
    monkeypatch.setattr(hosted, "verify_authenticode", signature)
    report = {}
    if case == "valid":
        hosted.verify_staged(artifact, manager, report)
        assert report["windows_authenticode_valid"] is True
    else:
        with pytest.raises(hosted.AcceptanceFailure):
            hosted.verify_staged(artifact, manager, report)
        assert "windows_authenticode_valid" not in report
    if case == "wrong_digest":
        signature.assert_not_called()
    else:
        signature.assert_called_once_with(artifact)
    manager.validate_installation_distribution.assert_called_once_with(
        manager.plan_installation.return_value, artifact=artifact,
        release_version=hosted.RELEASE, timeout=300,
    )
