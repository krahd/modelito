"""Opt-in native acceptance in a disposable standard GitHub-hosted VM.

No production API additions, root installation, paid inference or self-hosted
runner access. Retain the content-free evidence in CI logs, not model files.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import platform
import re
import runpy
import shutil
import signal
import stat
import socket
import subprocess
import sys
import time
import zipfile

from unittest.mock import patch

from modelito import _runtime_installation, _runtime_lifecycle, ollama_service
from modelito._http_deadline import _direct_origin
from modelito.runtime import (
    CancellationToken, DownloadProgress, RuntimeCancelledError, RuntimeManager, RuntimeOperationError,
)

RELEASE = "0.40.18"
ASSET = "ollama-linux-amd64.tar.zst"
ASSET_SHA256 = "b82649006cb5b54ed1237fa2d1a26a7f939a4fd03150033759acbff7ff315adf"
MAC_ASSET = "Ollama.dmg"
MAC_ASSET_SHA256 = "78880366c6ecc18891bf32eb6dd7d132938aaf55fa8bc9007503701ad6d7d1ed"
WIN_ASSET = "ollama-windows-amd64.zip"
WIN_ASSET_SHA256 = "ca97292ac1e9acc77fcf473bb2741fa6acd12e3798f261b419680068b7cc4c16"
WIN_ASSET_SIZE = 1717307988
MODEL = "qwen3:0.6b"
MODEL_DIGEST_PREFIX = "7df6b6e09427"


class AcceptanceFailure(RuntimeError):
    """A fixed, locally defined diagnostic code."""


def require(condition, message):
    if not condition:
        raise AcceptanceFailure(message)


def verify_serving_store_manifest(store, digest):
    """Check the authoritative v0.40.18 named manifest and exact blob.

    This acceptance fixture is deliberately release-specific. The legacy
    manifests tree contains a downgrade anchor, not the serving identity.
    The v2 tag is either a link to the exact blob or a regular-file copy.
    """
    require(re.fullmatch(r"[0-9a-f]{64}", digest) is not None,
            "serving_store_digest_invalid")
    named = store / "manifests-v2" / "ollama.com" / "library" / "qwen3" / "0.6b"
    blob = store / "blobs" / ("sha256-" + digest)
    limit = 8 * 1024 * 1024

    def verify_bytes(path):
        require(path.is_file(), "serving_store_manifest_unverified")
        with path.open("rb") as source:
            content = source.read(limit + 1)
        require(len(content) <= limit and hashlib.sha256(content).hexdigest() == digest,
                "serving_store_manifest_mismatch")

    try:
        require(store.resolve(strict=True) == store
                and named.parent.resolve(strict=True) == named.parent
                and blob.resolve(strict=True) == blob,
                "serving_store_path_redirected")
        target = named.resolve(strict=True)
        require(target == (blob if named.is_symlink() else named),
                "serving_store_path_redirected")
        verify_bytes(blob)
        if target == named:
            verify_bytes(named)
        require(named.resolve(strict=True) == target and blob.resolve(strict=True) == blob,
                "serving_store_path_redirected")
    except AcceptanceFailure:
        raise
    except (OSError, RuntimeError):
        raise AcceptanceFailure("serving_store_manifest_unverified") from None


def verify_model_removal(runtime, model, store, report):
    """Mutate only the previously verified single-model disposable store.

    Called after native inference, inside the same direct-origin and owned-child
    scope. Do not reuse this as a general user-store cleanup helper.
    """
    require(model.name == MODEL and model.digest is not None
            and model.remote_model is None and model.remote_host is None,
            "removal_target_unverified")
    require(runtime.list_models(timeout=10) == (model,), "removal_inventory_not_private")
    verify_serving_store_manifest(store, model.digest.removeprefix("sha256:"))
    prepared = runtime.prepare(MODEL, timeout=120)
    require(prepared.installed_model == model, "removal_preparation_changed")
    running = runtime.list_running_models(timeout=10)
    require(len(running) == 1 and running[0].name == MODEL
            and running[0].digest == model.digest
            and running[0].remote_model is None and running[0].remote_host is None,
            "removal_running_target_unverified")

    # A real running target must be rejected, without unloading or deleting it.
    try:
        runtime.delete(MODEL, expected_digest=model.digest, confirm_shared=True, timeout=30)
    except RuntimeOperationError as exc:
        require(exc.code == "model_running", "running_delete_wrong_failure")
    else:
        raise AcceptanceFailure("running_delete_not_refused")
    require(runtime.list_models(timeout=10) == (model,)
            and runtime.list_running_models(timeout=10) == running,
            "running_delete_changed_inventory")

    # The only requested destructive operations follow explicit test consent
    # on this same isolated endpoint, exact name and observed digest.
    unloaded = runtime.unload(MODEL, expected_digest=model.digest, confirm_shared=True, timeout=30)
    require(unloaded.disposition == "unloaded" and unloaded.model == MODEL
            and unloaded.digest == model.digest and unloaded.endpoint == runtime.endpoint,
            "native_unload_unverified")
    require(not runtime.list_running_models(timeout=10)
            and runtime.list_models(timeout=10) == (model,), "unload_changed_installed_inventory")
    verify_serving_store_manifest(store, model.digest.removeprefix("sha256:"))
    try:
        runtime.delete(MODEL, expected_digest="0" * 64, confirm_shared=True, timeout=30)
    except RuntimeOperationError as exc:
        require(exc.code == "target_changed", "stale_delete_wrong_failure")
    else:
        raise AcceptanceFailure("stale_delete_not_refused")
    require(runtime.list_models(timeout=10) == (model,), "stale_delete_changed_inventory")

    deleted = runtime.delete(MODEL, expected_digest=model.digest, confirm_shared=True, timeout=30)
    require(deleted.model == MODEL and deleted.digest == model.digest
            and deleted.endpoint == runtime.endpoint, "native_delete_unverified")
    require(not runtime.list_models(timeout=10) and not runtime.list_running_models(timeout=10),
            "native_delete_inventory_not_empty")
    named = store / "manifests-v2" / "ollama.com" / "library" / "qwen3" / "0.6b"
    require(not os.path.lexists(named), "deleted_named_manifest_still_present")
    report["model_removal"] = {
        "running_delete_refused": True, "stale_digest_refused": True,
        "unload_observed": True, "installed_manifest_retained_after_unload": True,
        "delete_observed": True, "named_manifest_absent": True,
        "reclaimed_bytes": "unknown",
    }


def new_endpoint():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
        reserved.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{reserved.getsockname()[1]}"


@contextmanager
def owned_server(root, label, report, *, runtime=None):
    """Track the actual existing launch helper's owned Popen solely for cleanup."""
    if runtime is None:
        runtime = RuntimeManager(
            endpoint=new_endpoint(), application_id="hosted-native-acceptance",
            state_dir=root / label,
        )
    original_spawn = ollama_service._spawn_ollama_serve
    children = []

    def capture(*args, **kwargs):
        child = original_spawn(*args, **kwargs)
        children.append(child)
        return child

    ollama_service._spawn_ollama_serve = capture
    try:
        if os.name == "nt":
            started = _runtime_lifecycle._start(
                runtime, timeout=120, cancellation=None, cleanup_timeout=5,
                directory_context=_runtime_lifecycle._windows_start_directory,
            )
        else:
            started = runtime.start(timeout=60, cleanup_timeout=5)
        report[label + "_start"] = started.disposition
        if started.failure is not None:
            report[label + "_start_failure"] = started.failure.code
        require(started.disposition == "started" and len(children) == 1,
                "expected_new_owned_native_runtime")
        if os.name == "nt":
            owned = _runtime_lifecycle._inspect_lifecycle(
                runtime, timeout=10, cancellation=None,
                directory_context=_runtime_lifecycle._windows_observation_directory,
            )
        else:
            owned = runtime.inspect_lifecycle(timeout=10)
        require(owned.inspection.verified_runtime is True
                and owned.ownership.receipt_status == "matched"
                and owned.ownership.listener_matches is True,
                "native_ownership_unverified")
        yield runtime, children[0]
    finally:
        ollama_service._spawn_ollama_serve = original_spawn
        # Only direct children captured from this invocation. On Windows the
        # Popen handle, not a PID lookup, authorises the test-only termination.
        # No public lifecycle authority or general tree cleanup is inferred.
        for child in children:
            if os.name == "nt":
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=10)
            elif child.poll() is None:
                require(os.getpgid(child.pid) == child.pid, "unexpected_child_group")
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    require(child.poll() is None and os.getpgid(child.pid) == child.pid,
                            "owned_cleanup_uncertain")
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
            report[label + "_owned_child_exited"] = child.poll() is not None


def verify_windows_restart(root, report):
    """Real same-endpoint attachment and stale-receipt acceptance, not shutdown authority."""
    manager = RuntimeManager(
        endpoint=new_endpoint(), application_id="hosted-native-acceptance",
        state_dir=root / "windows-restart",
    )
    foreign = RuntimeManager(
        endpoint=manager.endpoint, application_id="hosted-native-other-owner",
        state_dir=manager.state_dir,
    )
    evidence = {}

    def start(target):
        return _runtime_lifecycle._start(
            target, timeout=120, cancellation=None, cleanup_timeout=5,
            directory_context=_runtime_lifecycle._windows_start_directory,
        )

    def inspect(target):
        return _runtime_lifecycle._inspect_lifecycle(
            target, timeout=10, cancellation=None,
            directory_context=_runtime_lifecycle._windows_observation_directory,
        )

    def stop(target):
        return _runtime_lifecycle._stop(
            target, timeout=10, cancellation=None,
            directory_context=_runtime_lifecycle._windows_observation_directory,
        )

    with owned_server(root, "windows_initial", report, runtime=manager) as (_, child):
        original = inspect(manager).ownership
        require(original.receipt_status == "matched" and original.receipt is not None
                and original.receipt.pid == child.pid, "windows_initial_receipt_unverified")
        # Attach must not even invoke the spawn helper. Preserve the exact receipt.
        with patch.object(ollama_service, "_spawn_ollama_serve") as spawn:
            for target, expected in ((manager, "matched"), (foreign, "foreign")):
                attached = start(target)
                require(attached.disposition == "attached" and attached.ownership is not None
                        and attached.ownership.receipt_status == expected
                        and attached.ownership.receipt == original.receipt
                        and child.poll() is None, "windows_attachment_unverified")
            require(not spawn.called, "windows_attachment_spawned")
        evidence["same_and_foreign_attach_without_spawn"] = True
        refused = stop(foreign)
        require(refused.disposition == "external_left_running" and child.poll() is None
                and inspect(manager).ownership.receipt == original.receipt,
                "windows_foreign_stop_not_preserved")
        evidence["foreign_stop_preserved"] = True

    stale = inspect(manager).ownership
    require(stale.receipt_status == "stale" and stale.process_running is False
            and stale.receipt == original.receipt, "windows_stale_receipt_unverified")
    with patch.object(ollama_service, "_spawn_ollama_serve") as spawn:
        refused = start(foreign)
        require(refused.disposition == "failed" and refused.failure is not None
                and refused.failure.code == "existing_process" and not spawn.called,
                "windows_foreign_stale_start_not_refused")
    require(inspect(manager).ownership.receipt == original.receipt,
            "windows_foreign_stale_receipt_changed")
    evidence["foreign_stale_receipt_preserved"] = True

    with owned_server(root, "windows_restarted", report, runtime=manager) as (_, child):
        current = inspect(manager).ownership
        require(current.receipt_status == "matched" and current.receipt is not None
                and current.receipt.pid == child.pid
                and current.receipt.operation_id != original.receipt.operation_id
                and current.listener_matches is True and child.poll() is None,
                "windows_restart_receipt_unverified")
        evidence["same_endpoint_new_receipt"] = True
    stopped = stop(manager)
    require(stopped.disposition == "already_stopped",
            "windows_post_exit_stop_unverified")
    evidence["observed_already_stopped"] = True
    report["windows_restart"] = evidence


def verify_windows_cancelled_start(root, report):
    """Cancel real private startup before and after receipt publication.

    The hooks only select the cancellation boundary. Spawn, receipt write,
    identity checks, cleanup and inspection use the actual native mechanisms.
    Test-only fallback kills a captured direct handle on failure, never a
    process found by PID or an unrelated listener.
    """
    evidence = {}
    for boundary in ("after_spawn", "after_receipt"):
        manager = RuntimeManager(
            endpoint=new_endpoint(), application_id="hosted-native-acceptance",
            state_dir=root / ("windows-cancel-" + boundary),
        )
        token = CancellationToken()
        children = []
        original_spawn = ollama_service._spawn_ollama_serve
        original_write = _runtime_lifecycle._write_receipt

        def capture(*args, **kwargs):
            child = original_spawn(*args, **kwargs)
            children.append(child)
            if boundary == "after_spawn":
                token.cancel()
            return child

        def publish(*args, **kwargs):
            original_write(*args, **kwargs)
            if boundary == "after_receipt":
                token.cancel()

        try:
            with patch.object(ollama_service, "_spawn_ollama_serve", capture), patch.object(
                _runtime_lifecycle, "_write_receipt", publish
            ):
                result = _runtime_lifecycle._start(
                    manager, timeout=120, cancellation=token, cleanup_timeout=5,
                    directory_context=_runtime_lifecycle._windows_start_directory,
                )
            require(token.cancelled and len(children) == 1,
                    "windows_start_cancel_boundary_not_reached")
            require(result.disposition == "cancelled" and result.failure is not None
                    and result.failure.code == "cancelled",
                    "windows_start_cancel_not_observed")
            require(result.cleanup == "stopped" and children[0].poll() is not None,
                    "windows_start_cancel_owned_child_not_stopped")
            observed = _runtime_lifecycle._inspect_lifecycle(
                manager, timeout=10, cancellation=None,
                directory_context=_runtime_lifecycle._windows_observation_directory,
            )
            require(observed.ownership.receipt_status == "absent"
                    and observed.ownership.receipt is None,
                    "windows_start_cancel_receipt_not_retired")
            require(observed.inspection.failure is not None
                    and observed.inspection.failure.code == "connection_refused",
                    "windows_start_cancel_endpoint_not_released")
            evidence[boundary] = {
                "cancelled": True, "owned_direct_child_exited": True,
                "receipt_absent": True, "endpoint_refused": True,
            }
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=10)
    report["windows_cancelled_start"] = evidence


def install_macos_dmg(artifact, install, root, report):
    """Copy only the signed official app to the disposable private directory."""
    mount = root / "mounted-dmg"
    mount.mkdir(mode=0o700)
    subprocess.run(
        ["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse",
         "-mountpoint", str(mount), str(artifact)],
        check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        source = mount / "Ollama.app"
        require(source.is_dir() and not source.is_symlink()
                and source.resolve(strict=True) == source, "native_app_not_found")
        app = install / "Ollama.app"
        subprocess.run(
            ["/usr/bin/ditto", str(source), str(app)],
            check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    finally:
        subprocess.run(
            ["/usr/bin/hdiutil", "detach", str(mount)],
            check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    cli = app / "Contents" / "Resources" / "ollama"
    require(cli.is_file() and not cli.is_symlink()
            and cli.resolve(strict=True) == cli, "installed_cli_outside_staging")
    for target in (app, cli):
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(target)],
            check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    report["macos_signature_integrity"] = True
    # Disabled assessment is not affirmative OS trust evidence.
    status = subprocess.run(
        ["/usr/sbin/spctl", "--status"], check=False, timeout=30,
        capture_output=True, text=True,
    )
    enabled = status.returncode == 0 and status.stdout.strip() == "assessments enabled"
    report["macos_gatekeeper_enabled"] = enabled
    require(enabled, "native_gatekeeper_not_enabled")
    assessment = subprocess.run(
        ["/usr/sbin/spctl", "--assess", "--type", "execute", str(app)],
        check=False, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    report["macos_gatekeeper_accepted"] = assessment.returncode == 0
    require(assessment.returncode == 0, "native_gatekeeper_not_accepted")
    return cli


def verify_native_cli(preflight, plan, cli, cold_start, report):
    """One bounded exact-version probe; allow cold signed executable startup."""
    # Observe the *same* probe, without repeating it or accepting server
    # evidence. Keep output contents private: only counts, exit status and
    # fixed pattern classifications enter the hosted log.
    actual_run = subprocess.run
    budget = 60 if cold_start else 15

    def observed_run(command, **kwargs):
        try:
            completed = actual_run(command, **kwargs)
        except subprocess.TimeoutExpired:
            if command == [str(cli), "--version"]:
                report["cli_probe_evidence"] = {
                    "timed_out": True, "timeout_seconds": budget,
                }
            raise
        if command == [str(cli), "--version"]:
            lines = ((completed.stdout or "") + "\n" + (completed.stderr or "")).splitlines()
            client_lines = [line for line in lines
                            if re.fullmatch(r"Warning: client version is [0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.+-]+)?", line.strip())]
            report["cli_probe_evidence"] = {
                "exit_code": completed.returncode,
                "timeout_seconds": budget,
                "nonempty_lines": sum(bool(line.strip()) for line in lines),
                "recognised_client_lines": len(client_lines),
                "expected_client_lines": sum(line.strip() == "Warning: client version is " + RELEASE for line in lines),
                "server_version_line": any(line.strip().startswith("ollama version is ") for line in lines),
                "home_missing": any("HOME is not defined" in line or "HOME is not set" in line for line in lines),
                "panic": any(line.startswith("panic:") for line in lines),
                "loader_error": any("error while loading shared libraries" in line for line in lines),
            }
        return completed

    with patch.object(subprocess, "run", observed_run):
        result = preflight.resume_installation(
            plan, expected_executable=str(cli), release_version=RELEASE,
            user_step_completed=True, timeout=budget,
        )
    report["installation"] = {"status": result.status, "client_version": result.client_version,
                              "failure": result.failure.code if result.failure else None}
    require(result.status == "verified", "native_cli_unverified")


def windows_zip_members(archive):
    """Validate names/types/size before writing any member of the pinned ZIP."""
    seen = set()
    total = 0
    result = []
    for info in archive.infolist():
        name = info.filename
        parts = name.rstrip("/").split("/")
        require(bool(name) and not name.startswith("/") and "\\" not in name
                and all(part not in ("", ".", "..") and not part.endswith((" ", "."))
                        and not PureWindowsPath(part).is_reserved()
                        and not any(c in part for c in '<>:"|?*')
                        for part in parts),
                "unsafe_windows_archive_path")
        key = tuple(part.casefold() for part in parts)
        require(key not in seen, "duplicate_windows_archive_path")
        seen.add(key)
        mode = stat.S_IFMT(info.external_attr >> 16)
        require(mode in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG)
                and not info.external_attr & 0x400,
                "unsafe_windows_archive_type")
        total += info.file_size
        require(total <= 8 * 1024**3, "windows_archive_too_large")
        result.append((info, parts))
    require(("ollama.exe",) in seen, "windows_archive_cli_missing")
    return result


def install_windows_zip(artifact, install, report):
    """Use the official standalone archive, not the interactive installer."""
    size, digest = _runtime_installation._official_asset(
        RELEASE, WIN_ASSET, time.monotonic() + 180, CancellationToken(),
    )
    require((size, digest) == (WIN_ASSET_SIZE, WIN_ASSET_SHA256),
            "pinned_release_metadata_changed")
    require(artifact.resolve(strict=True) == artifact
            and _runtime_installation._ordinary_file(artifact.lstat())
            and artifact.stat().st_size == size, "windows_archive_path_or_size")
    with artifact.open("rb") as source:
        observed = hashlib.file_digest(source, "sha256").hexdigest()
        require(observed == digest, "pinned_release_digest_changed")
        source.seek(0)
        with zipfile.ZipFile(source) as archive:
            members = windows_zip_members(archive)
            for info, parts in members:
                target = install.joinpath(*parts)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as contents, target.open("xb") as output:
                        shutil.copyfileobj(contents, output)
    report["official_asset_sha256"] = digest
    cli = install / "ollama.exe"
    require(cli.is_file() and cli.resolve(strict=True) == cli,
            "installed_cli_outside_staging")
    verifier = runpy.run_path(str(Path(__file__).with_name("check_hosted_windows_distribution.py")))
    verifier["verify_authenticode"](cli)
    report["windows_cli_authenticode_valid"] = True
    return cli


def hosted_native_scope(system, machine, expected_mac_arch, expected_windows_arch=None):
    """Bind the report to the explicitly selected native runner architecture."""
    if (system == "win32" and machine.upper() == "AMD64"
            and expected_windows_arch == "AMD64" and not expected_mac_arch):
        return "hosted_windows_x64_isolated_native_ollama"
    if expected_windows_arch:
        raise AcceptanceFailure("explicit_standard_hosted_architecture_mismatch")
    if system == "linux" and machine == "x86_64" and not expected_mac_arch:
        return "hosted_linux_isolated_native_ollama"
    if system == "darwin" and machine == expected_mac_arch:
        if machine == "x86_64":
            return "hosted_macos_intel_isolated_native_ollama"
        if machine == "arm64":
            return "hosted_macos_arm64_isolated_native_ollama"
    raise AcceptanceFailure("explicit_standard_hosted_architecture_mismatch")


def run(args, report):
    root = args.root
    artifact = args.artifact
    temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    mac = sys.platform == "darwin"
    windows = sys.platform == "win32"
    asset = WIN_ASSET if windows else (MAC_ASSET if mac else ASSET)
    expected_sha256 = MAC_ASSET_SHA256 if mac else ASSET_SHA256
    require(args.allow_native and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("MODELITO_ACCEPTANCE_RUNNER") == "github-hosted"
            and os.environ.get("GITHUB_REPOSITORY") == "krahd/modelito",
            "explicit_standard_hosted_only")
    machine = platform.machine()
    scope = hosted_native_scope(
        sys.platform, machine, os.environ.get("MODELITO_ACCEPTANCE_MAC_ARCH"),
        os.environ.get("MODELITO_ACCEPTANCE_WINDOWS_ARCH"),
    )
    report["scope"] = scope
    report["architecture"] = machine
    if windows:
        report["not_verified"].remove("Windows")
        report["not_verified"].extend(["Windows_public_lifecycle", "Windows_interactive_installer",
                                       "Windows_descendant_cleanup"])
    if mac:
        other_arch = "macOS_intel" if machine == "arm64" else "macOS_arm64"
        report["not_verified"].remove("macOS")
        report["not_verified"].append(other_arch)
    require(root.is_absolute() and root.parent == temp and not root.exists()
            and artifact.is_absolute() and artifact.is_relative_to(temp)
            and artifact.name == asset, "isolated_staging_required")
    root.mkdir(mode=0o700)
    install = root / "install"
    store = root / "models"
    home = root / "home"
    scratch = root / "tmp"
    for folder in (install, store, home, scratch):
        folder.mkdir(mode=0o700)

    # No ambient secrets, proxy configuration, external endpoint or user store
    # reaches the Ollama child or the native runner.
    windows_system = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "COMSPEC")
                      if windows and key in os.environ}
    os.environ.clear()
    cli_dir = install if windows else install / ("Ollama.app/Contents/Resources" if mac else "bin")
    os.environ.update({
        "HOME": str(home), "PATH": str(cli_dir) + ":/usr/bin:/bin:/usr/sbin",
        "TMPDIR": str(scratch), "LANG": "C.UTF-8", "OLLAMA_MODELS": str(store),
        "OLLAMA_NO_CLOUD": "1", "OLLAMA_CONTEXT_LENGTH": "2048",
        "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
    })
    if windows:
        require("SystemRoot" in windows_system, "windows_system_root_missing")
        os.environ.update(windows_system)
        system32 = str(Path(windows_system["SystemRoot"]) / "System32")
        os.environ.update({
            "PATH": str(cli_dir) + os.pathsep + system32,
            "USERPROFILE": str(home), "LOCALAPPDATA": str(home), "APPDATA": str(home),
            "TMP": str(scratch), "TEMP": str(scratch),
        })
    preflight = RuntimeManager(endpoint=new_endpoint(), application_id="hosted-native-acceptance")
    plan = preflight.plan_installation()
    if not windows:
        digest = preflight.validate_installation_distribution(
            plan, artifact=artifact, release_version=RELEASE, timeout=180,
        )
        require(digest == expected_sha256, "pinned_release_digest_changed")
        report["official_asset_sha256"] = digest
    # The authenticated official archive is manually installed under a fresh
    # private directory, without sudo or upstream installer scripts.
    if windows:
        cli = install_windows_zip(artifact, install, report)
    elif mac:
        cli = install_macos_dmg(artifact, install, root, report)
    else:
        subprocess.run(
            ["/usr/bin/tar", "--zstd", "--no-same-owner", "--no-same-permissions",
             "-xf", str(artifact), "-C", str(install)],
            check=True, timeout=180,
        )
        cli = (install / "bin" / "ollama").resolve(strict=True)
    require(cli.is_relative_to(install), "installed_cli_outside_staging")
    verify_native_cli(preflight, plan, cli, mac or windows, report)

    # A real cancelled pull, followed by explicit reconciliation and a new
    # owned runtime; no automatic retry or claim of server-side cancellation.
    with owned_server(root, "cancel", report) as (runtime, _):
        with _direct_origin(runtime.endpoint), runtime.download(MODEL, timeout=300) as operation:
            event = next(operation)
            require(isinstance(event, DownloadProgress), "no_provisional_pull_event")
            operation.cancel()
            try:
                next(operation)
            except RuntimeCancelledError:
                pass
            else:
                raise AcceptanceFailure("native_pull_cancellation_not_observed")
            require(operation.result is None, "cancelled_pull_published_completion")
            report["pull_cancellation"] = {
                "provisional_event": True, "result_published": False,
                "server_cancellation": "unknown",
            }
        report["inventory_after_cancel"] = len(runtime.list_models(timeout=10))
    with owned_server(root, "acceptance", report) as (runtime, child):
        with _direct_origin(runtime.endpoint):
            prior = runtime.list_models(timeout=10)
            report["inventory_before_explicit_pull"] = len(prior)
            progress_count = 0
            with runtime.download(MODEL, timeout=420) as operation:
                for event in operation:
                    if isinstance(event, DownloadProgress):
                        progress_count += 1
                completed = operation.result
                require(completed is not None and operation.state == "completed",
                        "native_download_unverified")
            model = completed.installed_model
            require(model.digest is not None and model.remote_model is None and model.remote_host is None,
                    "local_model_digest_unverified")
            manifest_digest = model.digest.removeprefix("sha256:")
            require(manifest_digest.startswith(MODEL_DIGEST_PREFIX), "selected_model_changed")
            report["download"] = {
                "progress_events": progress_count, "installed_digest": model.digest,
                "serving_store_manifest_verified": False,
            }
            verify_serving_store_manifest(store, manifest_digest)
            report["download"]["serving_store_manifest_verified"] = True
            report["download"]["serving_store_layout"] = "manifests-v2"
            native_report = root / "typed-native.json"
            check = subprocess.run([
                sys.executable, "-I", str(Path(__file__).with_name("check_native_ollama.py")),
                "--endpoint", runtime.endpoint, "--model", MODEL,
                "--expected-digest", model.digest, "--allow-inference", "--check-legacy",
                "--timeout", "180", "--num-predict", "1024",
                "--model-store", str(store), "--output-json", str(native_report),
            ], check=False, timeout=1200)
            report["native_inference"] = json.loads(native_report.read_text(encoding="utf-8"))
            require(check.returncode == 0, "native_inference_acceptance_failed")
            verify_model_removal(runtime, model, store, report)
            if windows:
                stopped = _runtime_lifecycle._stop(
                    runtime, timeout=10, cancellation=None,
                    directory_context=_runtime_lifecycle._windows_observation_directory,
                )
            else:
                stopped = runtime.stop(timeout=10)
            report["conservative_stop"] = stopped.disposition
            require(stopped.disposition == "ownership_unknown" and child.poll() is None,
                    "established_service_not_preserved")
    if windows:
        verify_windows_restart(root, report)
        verify_windows_cancelled_start(root, report)
    report["result"] = "passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-native", action="store_true")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, required=True)
    args = parser.parse_args()
    report = {
        "schema_version": 1, "scope": "unverified",
        "release": RELEASE, "model": MODEL, "result": "failed",
        "not_verified": ["system_wide_installer", "update", "Windows",
                         "macOS", "native_GUI", "paid_responses", "OS_signature"],
    }
    try:
        run(args, report)
    except Exception as exc:
        report["failure_type"] = type(exc).__name__
        # Only locally defined fixed diagnostic codes may appear in CI logs.
        if isinstance(exc, AcceptanceFailure):
            report["failure_code"] = str(exc)
        elif isinstance(exc, RuntimeOperationError):
            report["runtime_failure_code"] = exc.code
    if (report.get("macos_signature_integrity") and report.get("macos_gatekeeper_accepted")
            or report.get("windows_cli_authenticode_valid")):
        report["not_verified"].remove("OS_signature")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
