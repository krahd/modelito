"""Release-specific model-store evidence; no runtime or network operations."""
import hashlib
import importlib.util
import os
import subprocess
from pathlib import Path

from unittest.mock import Mock

import pytest

from modelito.runtime import InstalledModel, RuntimeOperationError


spec = importlib.util.spec_from_file_location(
    "hosted_native_acceptance", Path(__file__).parents[1] / "scripts/check_hosted_native_ollama.py",
)
hosted = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosted)


@pytest.fixture
def store_layout(tmp_path):
    store = tmp_path.resolve() / "models"
    content = b'{"schemaVersion":2,"layers":[]}'
    digest = hashlib.sha256(content).hexdigest()
    blob = store / "blobs" / ("sha256-" + digest)
    blob.parent.mkdir(parents=True)
    blob.write_bytes(content)
    named = store / "manifests-v2" / "ollama.com" / "library" / "qwen3" / "0.6b"
    named.parent.mkdir(parents=True)
    legacy = store / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "0.6b"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"different downgrade anchor")
    return store, named, blob, legacy, digest


def test_authoritative_v2_copy_ignores_legacy_anchor(store_layout):
    store, named, blob, _, digest = store_layout
    named.write_bytes(blob.read_bytes())
    hosted.verify_serving_store_manifest(store, digest)


@pytest.mark.skipif(os.name != "posix", reason="POSIX manifest link layout")
def test_authoritative_v2_symlink_to_exact_blob(store_layout):
    store, named, blob, _, digest = store_layout
    named.symlink_to(os.path.relpath(blob, named.parent))
    hosted.verify_serving_store_manifest(store, digest)


@pytest.mark.parametrize("wrong", ["named", "blob", "missing"])
def test_authoritative_v2_mismatch_or_missing_fails(store_layout, wrong):
    store, named, blob, legacy, digest = store_layout
    if wrong != "missing":
        named.write_bytes(blob.read_bytes())
    else:
        # Even a legacy file with the exact digest is not sufficient.
        legacy.write_bytes(blob.read_bytes())
    if wrong == "named":
        named.write_bytes(b"wrong")
    elif wrong == "blob":
        blob.write_bytes(b"wrong")
    with pytest.raises(hosted.AcceptanceFailure):
        hosted.verify_serving_store_manifest(store, digest)


@pytest.mark.skipif(os.name != "posix", reason="POSIX manifest link layout")
def test_authoritative_v2_rejects_redirected_identical_blob(store_layout):
    store, named, blob, _, digest = store_layout
    external = store.parent / blob.name
    external.write_bytes(blob.read_bytes())
    named.symlink_to(external)
    with pytest.raises(hosted.AcceptanceFailure, match="serving_store_path_redirected"):
        hosted.verify_serving_store_manifest(store, digest)


def test_rejects_invalid_digest_before_store_access(tmp_path):
    with pytest.raises(hosted.AcceptanceFailure, match="serving_store_digest_invalid"):
        hosted.verify_serving_store_manifest(tmp_path, "../not-a-digest")


def test_removal_refuses_nonprivate_inventory(store_layout):
    store, named, blob, _, digest = store_layout
    named.write_bytes(blob.read_bytes())
    model = InstalledModel(hosted.MODEL, digest)
    runtime = Mock()
    runtime.list_models.return_value = (model, InstalledModel("other:latest", "other"))
    with pytest.raises(hosted.AcceptanceFailure, match="removal_inventory_not_private"):
        hosted.verify_model_removal(runtime, model, store, {})
    runtime.prepare.assert_not_called()
    runtime.unload.assert_not_called()
    runtime.delete.assert_not_called()


def test_removal_stops_if_running_delete_not_refused(store_layout):
    store, named, blob, _, digest = store_layout
    named.write_bytes(blob.read_bytes())
    model = InstalledModel(hosted.MODEL, digest)
    runtime = Mock()
    runtime.list_models.return_value = (model,)
    runtime.prepare.return_value.installed_model = model
    runtime.list_running_models.return_value = (model,)
    with pytest.raises(hosted.AcceptanceFailure, match="running_delete_not_refused"):
        hosted.verify_model_removal(runtime, model, store, {})
    runtime.unload.assert_not_called()
    runtime.delete.assert_called_once_with(hosted.MODEL, expected_digest=digest,
                                           confirm_shared=True, timeout=30)


def test_removal_stops_on_wrong_running_delete_failure(store_layout):
    store, named, blob, _, digest = store_layout
    named.write_bytes(blob.read_bytes())
    model = InstalledModel(hosted.MODEL, digest)
    runtime = Mock()
    runtime.list_models.return_value = (model,)
    runtime.prepare.return_value.installed_model = model
    runtime.list_running_models.return_value = (model,)
    runtime.delete.side_effect = RuntimeOperationError("fixture", code="target_changed")
    with pytest.raises(hosted.AcceptanceFailure, match="running_delete_wrong_failure"):
        hosted.verify_model_removal(runtime, model, store, {})
    runtime.unload.assert_not_called()


@pytest.fixture
def macos_stage(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    install = root / "install"
    install.mkdir()
    artifact = root / hosted.MAC_ASSET
    artifact.touch()
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        assert kwargs["timeout"] > 0
        if command[:2] == ["/usr/bin/hdiutil", "attach"]:
            assert "-readonly" in command and "-nobrowse" in command
            (root / "mounted-dmg" / "Ollama.app").mkdir()
        elif command[0] == "/usr/bin/ditto":
            cli = install / "Ollama.app" / "Contents" / "Resources" / "ollama"
            cli.parent.mkdir(parents=True)
            cli.touch()
        if command == ["/usr/sbin/spctl", "--status"]:
            return subprocess.CompletedProcess(command, 0, stdout="assessments enabled\n")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(hosted.subprocess, "run", run)
    return root, install, artifact, commands, run


def test_macos_private_dmg_checks_signature_and_gatekeeper(macos_stage):
    root, install, artifact, commands, _ = macos_stage
    report = {}
    cli = hosted.install_macos_dmg(artifact, install, root, report)
    assert cli == install / "Ollama.app" / "Contents" / "Resources" / "ollama"
    assert report == {"macos_signature_integrity": True, "macos_gatekeeper_enabled": True,
                      "macos_gatekeeper_accepted": True}
    assert [cmd[0] for cmd in commands] == [
        "/usr/bin/hdiutil", "/usr/bin/ditto", "/usr/bin/hdiutil",
        "/usr/bin/codesign", "/usr/bin/codesign", "/usr/sbin/spctl", "/usr/sbin/spctl",
    ]
    assert commands[2] == ["/usr/bin/hdiutil", "detach", str(root / "mounted-dmg")]


def test_macos_dmg_detached_on_copy_failure(macos_stage, monkeypatch):
    root, install, artifact, commands, run = macos_stage

    def fail_copy(command, **kwargs):
        if command[0] == "/usr/bin/ditto":
            raise subprocess.CalledProcessError(1, command)
        return run(command, **kwargs)

    monkeypatch.setattr(hosted.subprocess, "run", fail_copy)
    with pytest.raises(subprocess.CalledProcessError):
        hosted.install_macos_dmg(artifact, install, root, {})
    assert commands[-1] == ["/usr/bin/hdiutil", "detach", str(root / "mounted-dmg")]
    assert not any(cmd[0] == "/usr/bin/codesign" for cmd in commands)


def test_macos_dmg_fails_closed_on_gatekeeper_rejection(macos_stage, monkeypatch):
    root, install, artifact, _, run = macos_stage

    def reject(command, **kwargs):
        if command[:2] == ["/usr/sbin/spctl", "--assess"]:
            return subprocess.CompletedProcess(command, 1)
        return run(command, **kwargs)

    monkeypatch.setattr(hosted.subprocess, "run", reject)
    report = {}
    with pytest.raises(hosted.AcceptanceFailure, match="native_gatekeeper_not_accepted"):
        hosted.install_macos_dmg(artifact, install, root, report)
    assert report == {"macos_signature_integrity": True, "macos_gatekeeper_enabled": True,
                      "macos_gatekeeper_accepted": False}


def test_macos_dmg_disabled_gatekeeper_is_not_acceptance(macos_stage, monkeypatch):
    root, install, artifact, commands, run = macos_stage

    def disabled(command, **kwargs):
        if command == ["/usr/sbin/spctl", "--status"]:
            return subprocess.CompletedProcess(command, 0, stdout="assessments disabled\n")
        return run(command, **kwargs)

    monkeypatch.setattr(hosted.subprocess, "run", disabled)
    report = {}
    with pytest.raises(hosted.AcceptanceFailure, match="native_gatekeeper_not_enabled"):
        hosted.install_macos_dmg(artifact, install, root, report)
    assert report == {"macos_signature_integrity": True, "macos_gatekeeper_enabled": False}
    assert not any(cmd[:2] == ["/usr/sbin/spctl", "--assess"] for cmd in commands)


@pytest.mark.parametrize(("mac", "budget"), [(False, 15), (True, 60)])
@pytest.mark.parametrize("timed_out", [False, True])
def test_native_cli_single_bounded_probe(tmp_path, monkeypatch, mac, budget, timed_out):
    from types import SimpleNamespace

    cli = tmp_path / "ollama"
    calls = []

    def execute(command, **kwargs):
        calls.append((command, kwargs))
        if timed_out:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return subprocess.CompletedProcess(
            command, 0, stdout="", stderr="Warning: client version is " + hosted.RELEASE,
        )

    class Preflight:
        def resume_installation(self, plan, **kwargs):
            assert plan == "same-plan"
            assert kwargs == {
                "expected_executable": str(cli), "release_version": hosted.RELEASE,
                "user_step_completed": True, "timeout": budget,
            }
            try:
                hosted.subprocess.run([str(cli), "--version"], timeout=budget)
            except subprocess.TimeoutExpired:
                return SimpleNamespace(status="unknown", client_version=None,
                                       failure=SimpleNamespace(code="installation_probe_timeout"))
            return SimpleNamespace(status="verified", client_version=hosted.RELEASE, failure=None)

    monkeypatch.setattr(hosted.subprocess, "run", execute)
    report = {}
    if timed_out:
        with pytest.raises(hosted.AcceptanceFailure, match="native_cli_unverified"):
            hosted.verify_native_cli(Preflight(), "same-plan", cli, mac, report)
        assert report["installation"]["failure"] == "installation_probe_timeout"
        assert report["cli_probe_evidence"] == {"timed_out": True, "timeout_seconds": budget}
    else:
        hosted.verify_native_cli(Preflight(), "same-plan", cli, mac, report)
        assert report["cli_probe_evidence"]["expected_client_lines"] == 1
        assert report["cli_probe_evidence"]["timeout_seconds"] == budget
    assert calls == [([str(cli), "--version"], {"timeout": budget})]


@pytest.mark.parametrize(("system", "machine", "expected", "scope"), [
    ("linux", "x86_64", None, "hosted_linux_isolated_native_ollama"),
    ("darwin", "x86_64", "x86_64", "hosted_macos_intel_isolated_native_ollama"),
    ("darwin", "arm64", "arm64", "hosted_macos_arm64_isolated_native_ollama"),
])
def test_hosted_native_scope_binds_selected_architecture(system, machine, expected, scope):
    assert hosted.hosted_native_scope(system, machine, expected) == scope


@pytest.mark.parametrize(("system", "machine", "expected"), [
    ("linux", "arm64", None),
    ("linux", "x86_64", "arm64"),
    ("darwin", "x86_64", "arm64"),
    ("darwin", "arm64", "x86_64"),
    ("darwin", "arm64", None),
    ("darwin", "x86_64", None),
    ("darwin", "unknown", "unknown"),
    ("win32", "x86_64", None),
])
def test_hosted_native_scope_rejects_unselected_or_unsupported_architecture(
    system, machine, expected,
):
    with pytest.raises(hosted.AcceptanceFailure, match="explicit_standard_hosted_architecture_mismatch"):
        hosted.hosted_native_scope(system, machine, expected)

 
@pytest.mark.parametrize("system,machine,selected,valid", [
    ("win32", "AMD64", "AMD64", True),
    ("win32", "ARM64", "AMD64", False),
    ("win32", "AMD64", None, False),
    ("linux", "x86_64", "AMD64", False),
])
def test_windows_explicit_architecture_gate(system, machine, selected, valid):
    if valid:
        assert hosted.hosted_native_scope(system, machine, None, selected) == (
            "hosted_windows_x64_isolated_native_ollama"
        )
    else:
        with pytest.raises(hosted.AcceptanceFailure):
            hosted.hosted_native_scope(system, machine, None, selected)


@pytest.mark.parametrize("machine,selected,scope", [
    ("x86_64", "x86_64", "hosted_linux_isolated_native_ollama"),
    ("aarch64", "aarch64", "hosted_linux_arm64_isolated_native_ollama"),
])
def test_linux_explicit_architecture_gate(machine, selected, scope):
    assert hosted.hosted_native_scope("linux", machine, None, None, selected) == scope


@pytest.mark.parametrize("system,machine,mac,windows,linux", [
    ("linux", "aarch64", None, None, None),
    ("linux", "aarch64", None, None, "x86_64"),
    ("linux", "x86_64", None, None, "aarch64"),
    ("linux", "arm64", None, None, "arm64"),
    ("linux", "aarch64", "arm64", None, "aarch64"),
    ("linux", "aarch64", None, "AMD64", "aarch64"),
    ("darwin", "arm64", "arm64", None, "aarch64"),
    ("win32", "AMD64", None, "AMD64", "x86_64"),
    ("linux", "x86_64", None, None, ""),
])
def test_linux_architecture_gate_rejects_mixed_or_unselected_scope(
    system, machine, mac, windows, linux,
):
    with pytest.raises(hosted.AcceptanceFailure, match="explicit_standard_hosted_architecture_mismatch"):
        hosted.hosted_native_scope(system, machine, mac, windows, linux)


@pytest.mark.parametrize("bad", ["../outside", "/absolute", "C:/outside", "a\\b",
                                  "CON", "file:stream", "a/../b", "file."])
def test_windows_zip_rejects_unsafe_names(tmp_path, bad):
    import zipfile

    archive = tmp_path / "archive.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("ollama.exe", b"fixture")
        output.writestr(bad, b"fixture")
    with zipfile.ZipFile(archive) as source, pytest.raises(hosted.AcceptanceFailure):
        hosted.windows_zip_members(source)


def test_windows_zip_rejects_case_collision_and_symlink(tmp_path):
    import stat
    import zipfile

    archive = tmp_path / "archive.zip"
    for second in ("OLLAMA.EXE", "link"):
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("ollama.exe", b"fixture")
            info = zipfile.ZipInfo(second)
            if second == "link":
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
            output.writestr(info, b"fixture")
        with zipfile.ZipFile(archive) as source, pytest.raises(hosted.AcceptanceFailure):
            hosted.windows_zip_members(source)


@pytest.mark.parametrize("valid_signature", [True, False])
def test_windows_archive_requires_bound_cli_signature(tmp_path, monkeypatch, valid_signature):
    import zipfile
    from contextlib import nullcontext
    from types import SimpleNamespace

    archive = tmp_path.resolve() / "official.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("ollama.exe", b"fixture")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    size = archive.stat().st_size
    monkeypatch.setattr(hosted, "WIN_ASSET_SHA256", digest)
    monkeypatch.setattr(hosted, "WIN_ASSET_SIZE", size)
    monkeypatch.setattr(hosted._runtime_installation, "_official_asset", lambda *args: (size, digest))
    install = tmp_path.resolve() / "private"
    bound = tmp_path.resolve() / "guarded-cli.exe"
    guard = Mock(return_value=nullcontext(SimpleNamespace(verification_path=str(bound))))
    monkeypatch.setattr(hosted, "guard_windows_distribution", guard)
    signature = Mock(side_effect=None if valid_signature else ValueError("signature"))
    monkeypatch.setattr(hosted._runtime_installation, "_verify_windows_installer_signature", signature)
    report = {}
    if valid_signature:
        assert hosted.install_windows_zip(archive, install, report) == install / "ollama.exe"
        assert report["windows_cli_authenticode_valid"]
    else:
        with pytest.raises(ValueError, match="signature"):
            hosted.install_windows_zip(archive, install, report)
        assert "windows_cli_authenticode_valid" not in report
    guard.assert_called_once_with(str(install / "ollama.exe"))
    assert signature.call_args.args[0] == bound


def test_windows_zip_valid_member_plan(tmp_path):
    import zipfile

    archive = tmp_path / "archive.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("ollama.exe", b"fixture")
        output.writestr("lib/ollama/runner.exe", b"fixture")
    with zipfile.ZipFile(archive) as source:
        assert [parts for _, parts in hosted.windows_zip_members(source)] == [
            ["ollama.exe"], ["lib", "ollama", "runner.exe"],
        ]



def test_windows_restart_reuses_endpoint_and_state(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    report = {}
    managers = []
    initial = SimpleNamespace(pid=101, operation_id="old")
    replacement = SimpleNamespace(pid=102, operation_id="new")
    state = {"receipt": initial, "alive": False}

    @contextmanager
    def server(root, label, report, *, runtime):
        managers.append(runtime)
        if len(managers) == 2:
            state["receipt"] = replacement
        state["alive"] = True
        child = SimpleNamespace(pid=state["receipt"].pid, poll=lambda: None)
        yield runtime, child
        state["alive"] = False

    def ownership(target):
        status = ("matched" if target.application_id == "hosted-native-acceptance"
                  else "foreign") if state["alive"] else "stale"
        return SimpleNamespace(receipt_status=status, receipt=state["receipt"],
                               process_running=state["alive"], listener_matches=state["alive"])

    def start(target, **kwargs):
        if state["alive"]:
            return SimpleNamespace(disposition="attached", ownership=ownership(target))
        return SimpleNamespace(disposition="failed", failure=SimpleNamespace(code="existing_process"))

    def stop(target, **kwargs):
        return SimpleNamespace(disposition="external_left_running" if state["alive"]
                               else "already_stopped")

    monkeypatch.setattr(hosted, "owned_server", server)
    monkeypatch.setattr(hosted._runtime_lifecycle, "_start", start)
    monkeypatch.setattr(hosted._runtime_lifecycle, "_stop", stop)
    monkeypatch.setattr(hosted._runtime_lifecycle, "_inspect_lifecycle",
                        lambda target, **kwargs: SimpleNamespace(ownership=ownership(target)))
    hosted.verify_windows_restart(tmp_path, report)
    assert len(managers) == 2 and managers[0] is managers[1]
    assert report["windows_restart"] == {
        "same_and_foreign_attach_without_spawn": True, "foreign_stop_preserved": True,
        "foreign_stale_receipt_preserved": True, "same_endpoint_new_receipt": True,
        "observed_already_stopped": True,
    }


@pytest.mark.parametrize("cleanup_ok", [True, False])
def test_windows_cancelled_start_requires_actual_cleanup(tmp_path, monkeypatch, cleanup_ok):
    from types import SimpleNamespace

    spawned = []
    report = {}
    child = SimpleNamespace(poll=lambda: 0 if cleanup_ok else None,
                            kill=Mock(), wait=Mock())

    def spawn(*args, **kwargs):
        spawned.append(child)
        return child

    monkeypatch.setattr(hosted.ollama_service, "_spawn_ollama_serve", spawn)
    monkeypatch.setattr(hosted._runtime_lifecycle, "_write_receipt", lambda *args: None)

    def start(manager, *, cancellation, **kwargs):
        hosted.ollama_service._spawn_ollama_serve()
        if not cancellation.cancelled:
            hosted._runtime_lifecycle._write_receipt()
        assert cancellation.cancelled
        return SimpleNamespace(disposition="cancelled", failure=SimpleNamespace(code="cancelled"),
                               cleanup="stopped" if cleanup_ok else "unknown")

    monkeypatch.setattr(hosted._runtime_lifecycle, "_start", start)
    monkeypatch.setattr(hosted._runtime_lifecycle, "_inspect_lifecycle", lambda *args, **kwargs:
                        SimpleNamespace(ownership=SimpleNamespace(receipt_status="absent", receipt=None),
                                        inspection=SimpleNamespace(failure=SimpleNamespace(code="connection_refused"))))
    if cleanup_ok:
        hosted.verify_windows_cancelled_start(tmp_path, report)
        assert set(report["windows_cancelled_start"]) == {"after_spawn", "after_receipt"}
        assert all(all(case.values()) for case in report["windows_cancelled_start"].values())
        assert len(spawned) == 2 and not child.kill.called
    else:
        with pytest.raises(hosted.AcceptanceFailure, match="windows_start_cancel_owned_child_not_stopped"):
            hosted.verify_windows_cancelled_start(tmp_path, report)
        assert "windows_cancelled_start" not in report
        child.kill.assert_called_once()
