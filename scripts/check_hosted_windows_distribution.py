"""Verify the official Windows installer on an explicitly gated hosted VM.

Do not execute the installer, start Ollama or modify OS trust settings.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

from modelito.runtime import RuntimeManager, RuntimeOperationError

RELEASE = "0.40.18"
ASSET = "OllamaSetup.exe"
SHA256 = "ad2bb47aa969b21cf8dd81b2d9f9a6d5030270ed242ef55087118c37c510acc2"


class AcceptanceFailure(RuntimeError):
    """Fixed content-free diagnostic."""


def require(condition, code):
    if not condition:
        raise AcceptanceFailure(code)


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


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_authenticode(artifact):
    # A fixed command and literal-path argument carried in the environment:
    # the downloaded executable is never invoked, even on signature failure.
    root = Path(os.environ["SystemRoot"])
    require(root.is_absolute(), "windows_system_root_invalid")
    powershell = root / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = {key: os.environ[key] for key in
           ("SystemRoot", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA")
           if key in os.environ}
    env["MODELITO_ACCEPTANCE_ARTIFACT"] = str(artifact)
    command = (
        "$ErrorActionPreference = 'Stop'; "
        "$sig = Get-AuthenticodeSignature -LiteralPath $env:MODELITO_ACCEPTANCE_ARTIFACT; "
        "if ($sig.Status -ne 'Valid' -or $null -eq $sig.SignerCertificate) { exit 1 }; "
        "[Console]::WriteLine('signature_valid'); exit 0"
    )
    completed = subprocess.run(
        [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
        env=env, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=180, check=False,
    )
    require(completed.returncode == 0 and completed.stdout.strip() == "signature_valid",
            "native_authenticode_not_verified")


def verify_staged(artifact, manager, report):
    plan = manager.plan_installation()
    digest = manager.validate_installation_distribution(
        plan, artifact=artifact, release_version=RELEASE, timeout=300,
    )
    require(digest == SHA256, "pinned_release_digest_changed")
    report["official_asset_sha256"] = digest
    verify_authenticode(artifact)
    # Bind OS verification to the same bytes, not a replacement at the path.
    require(file_sha256(artifact) == digest, "asset_changed_after_signature_check")
    report["windows_authenticode_valid"] = True


def run(args, report):
    check_scope(args.allow_native, sys.platform, platform.machine(), os.environ)
    check_path(args.artifact, Path(os.environ["RUNNER_TEMP"]))
    report["scope"] = "hosted_windows_x64_official_installer_verification"
    manager = RuntimeManager(endpoint="http://127.0.0.1:11434",
                             application_id="hosted-native-acceptance")
    verify_staged(args.artifact, manager, report)
    report["result"] = "passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-native", action="store_true")
    parser.add_argument("--artifact", type=Path, required=True)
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
        elif isinstance(exc, RuntimeOperationError):
            report["runtime_failure_code"] = exc.code
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
