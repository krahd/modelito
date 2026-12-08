"""Verify the official Windows installer on an explicitly gated hosted VM.

Do not execute the installer, start Ollama or modify OS trust settings.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import time

from modelito._runtime_installation import (
    _native_windows_powershell, _recheck_installation_asset,
    _verify_windows_installer_signature,
)
from modelito._windows_private_state import (
    WindowsPrivateStateError, guard_windows_distribution, launch_guarded_windows_image,
)
from dataclasses import replace
from modelito.runtime import CancellationToken, RuntimeManager, RuntimeOperationError

# python -I intentionally excludes the checkout scripts directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_native_ollama_install_upgrade import acquire_fresh  # noqa: E402
from check_hosted_native_ollama import AcceptanceFailure, require  # noqa: E402

RELEASE = "0.40.18"
ASSET = "OllamaSetup.exe"
SHA256 = "ad2bb47aa969b21cf8dd81b2d9f9a6d5030270ed242ef55087118c37c510acc2"
SIZE = 1953587080


def check_scope(allowed, system, machine, env):
    require(
        allowed and system == "win32" and machine.upper() == "AMD64"
        and env.get("GITHUB_ACTIONS") == "true"
        and env.get("MODELITO_ACCEPTANCE_RUNNER") == "github-hosted"
        and env.get("GITHUB_REPOSITORY") == "krahd/modelito",
        "explicit_standard_hosted_windows_x64_only",
    )


def check_path(artifact, temp):
    expected = temp.resolve(strict=True) / "modelito-native-release" / ASSET
    require(artifact == expected and artifact.is_file()
            and artifact.resolve(strict=True) == expected
            and not artifact.is_symlink(), "isolated_staging_required")


def verify_staged(artifact, manager, report):
    plan = manager.plan_installation()
    digest = manager.validate_installation_distribution(
        plan, artifact=artifact, release_version=RELEASE, timeout=300,
    )
    require(digest == SHA256, "pinned_release_digest_changed")
    report["official_asset_sha256"] = digest
    deadline = time.monotonic() + 300.0
    token = CancellationToken()
    # Exercise the production guard, hash and Authenticode helpers on the
    # real official artifact; never call the installer launch helper.
    with guard_windows_distribution(str(artifact)) as guarded:
        bound = Path(guarded.verification_path)
        _recheck_installation_asset(bound, digest, deadline, token)
        _verify_windows_installer_signature(bound, deadline, token)
        _recheck_installation_asset(bound, digest, deadline, token)
        report["windows_authenticode_valid"] = True
        report["guarded_official_asset_verified"] = True


def check_native_image_creation(stage, report):
    # Test CreateProcess on an innocuous copy of the native command
    # interpreter, not on the downloaded installer. The fixed command
    # immediately exits; no profile, shell expansion or user data is read.
    report["native_probe_phase"] = "resolve_system_image"
    _, system_root = _native_windows_powershell()
    source = system_root / "System32" / "cmd.exe"
    probe = stage / "modelito-native-image-probe.exe"
    require(not probe.exists() and source.is_file(), "native_image_probe_path")
    report["native_probe_phase"] = "copy"
    with source.open("rb") as input_file, probe.open("xb") as output_file:
        shutil.copyfileobj(input_file, output_file)
    env = {
        key: os.environ[key] for key in
        ("TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA")
        if key in os.environ
    }
    env["SystemRoot"] = str(system_root)
    env["WINDIR"] = str(system_root)
    report["native_probe_phase"] = "guard"
    with guard_windows_distribution(str(probe)) as guarded:
        require(Path(guarded.verification_path).read_bytes() == probe.read_bytes(),
                "native_image_identity_mismatch")
        report["native_probe_phase"] = "reject_mismatched_suspended_image"
        try:
            launch_guarded_windows_image(
                replace(guarded, native_image_path=guarded.native_image_path + ".wrong"),
                arguments=("/d", "/c", "exit", "/b", "0"), cwd=str(system_root),
                environment=env, before_resume=lambda: None, wait_for_exit=True,
            )
        except WindowsPrivateStateError as exc:
            require(exc.code == "guarded_image_identity_mismatch", exc.code)
        else:
            raise AcceptanceFailure("mismatched_image_resumed")
        report["mismatched_suspended_image_rejected_and_cleaned"] = True
        report["native_probe_phase"] = "cancel_suspended_image"
        checks = 0

        def cancel_before_resume():
            nonlocal checks
            checks += 1
            if checks == 2:
                raise AcceptanceFailure("probe_cancelled_before_resume")

        try:
            launch_guarded_windows_image(
                guarded, arguments=("/d", "/c", "exit", "/b", "0"),
                cwd=str(system_root), environment=env,
                before_resume=cancel_before_resume, wait_for_exit=True,
            )
        except AcceptanceFailure as exc:
            require(str(exc) == "probe_cancelled_before_resume" and checks == 2,
                    "unexpected_probe_cancellation")
        else:
            raise AcceptanceFailure("cancelled_image_resumed")
        report["cancelled_suspended_image_cleaned"] = True
        report["native_probe_phase"] = "create_process"
        code = launch_guarded_windows_image(
            guarded, arguments=("/d", "/c", "exit", "/b", "0"),
            cwd=str(system_root), environment=env, before_resume=lambda: None, wait_for_exit=True,
        )
        require(code == 0, "native_guarded_image_creation_failed")
        report["guarded_benign_image_creation"] = True
    report["native_probe_phase"] = "cleanup"
    probe.unlink()
    report["native_probe_phase"] = "complete"


def run(args, report):
    check_scope(args.allow_native, sys.platform, platform.machine(), os.environ)
    if args.probe_only:
        report["scope"] = "hosted_windows_x64_benign_guarded_image_creation"
        stage = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True) / "modelito-native-image-probe"
        stage.mkdir(exist_ok=False)
        check_native_image_creation(stage, report)
        stage.rmdir()
        report["result"] = "passed"
        return
    temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    manager = RuntimeManager(endpoint="http://127.0.0.1:11434",
                             application_id="hosted-native-acceptance")
    if args.acquire:
        report["scope"] = "hosted_windows_x64_public_installer_acquisition"
        asset = temp / "modelito-native-release" / ASSET
        plan = manager.plan_installation()
        require(plan.status == "awaiting_user", "unexpected_installation_plan")
        acquire_fresh(manager, plan, asset, RELEASE, SIZE, SHA256, report,
                      exercise_refusals=True)
    else:
        report["scope"] = "hosted_windows_x64_official_installer_verification"
        asset = args.artifact
    check_path(asset, temp)
    # Native trust and revalidation remain independent of the transfer.
    # This script never calls the installer handoff or execution operation.
    verify_staged(asset, manager, report)
    report["result"] = "passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-native", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--artifact", type=Path)
    mode.add_argument("--probe-only", action="store_true")
    mode.add_argument("--acquire", action="store_true")
    args = parser.parse_args()
    report = {
        "schema_version": 1, "scope": "unverified", "release": RELEASE,
        "asset": ASSET, "result": "failed",
        "not_verified": ["installer_execution", "installed_cli", "update",
                         "Windows_runtime", "native_GUI", "SmartScreen"],
    }
    try:
        run(args, report)
    except Exception as exc:
        report["failure_type"] = type(exc).__name__
        if isinstance(exc, AcceptanceFailure):
            report["failure_code"] = str(exc)
        elif isinstance(exc, WindowsPrivateStateError):
            report["native_failure_code"] = exc.code
        elif isinstance(exc, RuntimeOperationError):
            report["runtime_failure_code"] = exc.code
        elif isinstance(exc, OSError):
            report["native_winerror"] = getattr(exc, "winerror", None)
            report["native_errno"] = exc.errno
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
