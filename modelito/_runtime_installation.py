"""Explicit installation evidence and official user-mediated setup guidance.

No installer, shell, browser, model download, or service start is executed.
"""
from __future__ import annotations

import ipaddress
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
from typing import Literal
from urllib.parse import urlsplit

from . import ollama_service
from .runtime import RuntimeFailure, RuntimeInstallation, RuntimeInstallPlan, RuntimeManager, _timeout

_VERSION = re.compile(
    r"Warning: client version is ([0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.+-]+)?)"
)


def _platform() -> str:
    return sys.platform


def _local(manager: RuntimeManager) -> bool:
    parsed = urlsplit(manager.endpoint)
    if parsed.scheme != "http" or parsed.path or not parsed.hostname:
        return False
    if parsed.hostname == "localhost":
        return True
    try:
        return "%" not in parsed.hostname and ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        return False


def _supported(platform: str) -> bool:
    return platform == "darwin" or platform.startswith(("win", "linux"))


def _result(
    manager: RuntimeManager,
    status: Literal["candidate_found", "not_found", "verified", "unknown", "unsupported"],
    *, executable: str | None = None, version: str | None = None,
    failure: RuntimeFailure | None = None,
) -> RuntimeInstallation:
    return RuntimeInstallation(
        manager.provider, manager.endpoint, manager.application_id, status,
        executable=executable, client_version=version, failure=failure,
    )


def inspect_installation(manager: RuntimeManager) -> RuntimeInstallation:
    platform = _platform()
    if not _local(manager) or not _supported(platform):
        return _result(manager, "unsupported", failure=RuntimeFailure(
            "unsupported_installation_target", "Local installation inspection is unavailable for this target.",
            "Use a supported local HTTP loopback origin or manage the remote runtime separately.",
        ))
    expected_name = "ollama.exe" if platform.startswith("win") else "ollama"
    uncertain = False
    try:
        candidates = ollama_service._strict_ollama_binary_candidates()
        cwd = Path.cwd().resolve()
    except (OSError, RuntimeError):
        candidates = []
        cwd = None
        uncertain = True
    for candidate in candidates:
        # Do not execute or treat GUI launchers, directories, relative PATH
        # entries or a Windows current-directory lookup as CLI evidence.
        name = candidate.name.lower() if platform.startswith("win") else candidate.name
        if not candidate.is_absolute() or name != expected_name:
            continue
        if platform == "darwin" and candidate.parent.name.casefold() == "macos":
            continue
        try:
            if candidate.parent.resolve() == cwd:
                continue
            target = candidate.resolve(strict=True)
            if target.parent == cwd:
                continue
            if platform == "darwin" and (target.parent.name.casefold() == "macos" or target.name != "ollama"):
                continue
            if platform.startswith("win") and target.suffix.lower() != ".exe":
                continue
            if not stat.S_ISREG(target.stat().st_mode) or not os.access(target, os.X_OK):
                continue
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, RuntimeError):
            uncertain = True
            continue
        return _result(manager, "candidate_found", executable=str(target))
    if uncertain:
        return _result(manager, "unknown", failure=RuntimeFailure(
            "installation_inspection_failed", "Could not inspect all local CLI locations.",
            "Check access to the installation and retry inspection.",
        ))
    return _result(manager, "not_found")


def plan_installation(
    manager: RuntimeManager, action: Literal["install", "update"],
) -> RuntimeInstallPlan:
    if action not in ("install", "update"):
        raise ValueError("action must be install or update")
    platform = _platform()
    scope = (manager.provider, manager.endpoint, manager.application_id, action, platform)
    if not _local(manager) or not _supported(platform):
        return RuntimeInstallPlan(*scope, "unsupported", instructions=(
            "Manage this runtime separately; no local installer action is available."
        ))
    if platform == "darwin":
        return RuntimeInstallPlan(
            *scope, "awaiting_user", "https://docs.ollama.com/macos",
            "https://ollama.com/download/mac",
            "Use the official macOS application installer and complete any OS permission prompts. "
            "Reinspect the CLI afterwards.", True,
        )
    if platform.startswith("win"):
        return RuntimeInstallPlan(
            *scope, "awaiting_user", "https://docs.ollama.com/windows",
            "https://ollama.com/download/windows",
            "Use the official Windows installer in your account and complete its interactive steps. "
            "Reinspect the CLI afterwards.", False,
        )
    return RuntimeInstallPlan(
        *scope, "awaiting_user", "https://docs.ollama.com/linux",
        "https://ollama.com/download/linux",
        "Follow the official Linux installation instructions for your architecture. "
        "System changes may require administrator privileges. Reinspect afterwards.", True,
    )


def verify_installation(
    manager: RuntimeManager, expected_executable: str, timeout: float,
) -> RuntimeInstallation:
    duration = _timeout(timeout)
    if not isinstance(expected_executable, str) or not expected_executable:
        raise ValueError("expected_executable must be the previously discovered CLI path")
    observed = inspect_installation(manager)
    if observed.status != "candidate_found":
        return observed
    if observed.executable != expected_executable:
        return _result(manager, "unknown", executable=observed.executable, failure=RuntimeFailure(
            "installation_candidate_changed", "The selected CLI path has changed.",
            "Inspect the current candidate before explicitly verifying it.",
        ))
    try:
        # Ollama --version normally queries its configured server. Reserve a
        # non-listening numeric loopback port and supply a minimal environment
        # so a server or proxy cannot provide the purported client version.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
            if sys.platform.startswith("win") and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                reserved.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
            env = {
                key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP")
                if key in os.environ
            }
            env.update(OLLAMA_HOST=f"http://127.0.0.1:{port}", NO_PROXY="*")
            proc = subprocess.run(
                [expected_executable, "--version"], env=env,
                cwd=str(Path(expected_executable).parent), stdin=subprocess.DEVNULL,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=duration, check=False,
            )
    except subprocess.TimeoutExpired:
        return _result(manager, "unknown", executable=expected_executable, failure=RuntimeFailure(
            "installation_probe_timeout", "The CLI version probe timed out.",
            "Check the installed executable and retry explicitly.",
        ))
    except (OSError, ValueError):
        return _result(manager, "unknown", executable=expected_executable, failure=RuntimeFailure(
            "installation_probe_failed", "The CLI version probe could not run.",
            "Check executable access and the installation.",
        ))
    versions = [
        match.group(1)
        for line in ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines()
        if (match := _VERSION.fullmatch(line.strip()))
    ]
    if proc.returncode != 0 or len(versions) != 1:
        return _result(manager, "unknown", executable=expected_executable, failure=RuntimeFailure(
            "installation_version_unverified", "No unique successful client version was reported.",
            "Check the official installation; server version alone is not CLI evidence.",
        ))
    return _result(manager, "verified", executable=expected_executable, version=versions[0])
