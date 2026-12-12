"""Explicit installation evidence, official bytes and consented OS handoff.

Only a separately user-confirmed handoff may open an OS installer or DMG.
Discovery, validation, download planning and normal client construction are
non-executing. Installer handoff is never evidence of successful installation.
"""
from __future__ import annotations

import ctypes
import hashlib
import ipaddress
import json
import os
import platform
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
from typing import Callable, Literal
from urllib.parse import urlsplit
from urllib.request import Request

from . import ollama_service
from ._windows_private_state import (
    WindowsDistributionGuard, WindowsPrivateStateError, guard_windows_distribution,
    launch_guarded_windows_image,
)
from ._http_deadline import CancellationToken, urlopen
from .runtime import (
    RuntimeCancelledError, RuntimeFailure, RuntimeInstallation, RuntimeInstallPlan,
    RuntimeManager, RuntimeOperationError, _cancellation, _remaining, _timeout,
)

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
        # Native Ollama initialises its home-dependent configuration even
        # for --version. An absent home can panic; the user's actual home
        # could expose settings/credentials or receive new files. Supply a
        # fresh disposable home and temp location for this one probe.
        with (
            tempfile.TemporaryDirectory(prefix="modelito-version-") as probe_home,
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved,
        ):
            if sys.platform.startswith("win") and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                reserved.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
            env = {
                key: os.environ[key] for key in ("SystemRoot", "WINDIR")
                if key in os.environ
            }
            env.update(
                HOME=probe_home, USERPROFILE=probe_home,
                TMPDIR=probe_home, TMP=probe_home, TEMP=probe_home,
                OLLAMA_HOST=f"http://127.0.0.1:{port}", NO_PROXY="*",
            )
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


# Exact stable release selection only. Never execute a downloaded shell script
# or silently select a different release, architecture, asset or repository.
_RELEASE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_RELEASE_API = "https://api.github.com/repos/ollama/ollama/releases/tags/v"
_RELEASE_ASSETS = "https://github.com/ollama/ollama/releases/download/v"
_RELEASE_METADATA_LIMIT = 2 * 1024 * 1024


def _check_plan(manager: RuntimeManager, plan: RuntimeInstallPlan, release_version: str) -> None:
    if (
        not isinstance(plan, RuntimeInstallPlan)
        or plan.status != "awaiting_user"
        or plan != plan_installation(manager, plan.action)
    ):
        raise ValueError("Use the matching current local installation plan")
    if not isinstance(release_version, str) or not _RELEASE_VERSION.fullmatch(release_version):
        raise ValueError("Select an exact stable Ollama release version without a v prefix")


def _distribution_asset() -> str:
    system = _platform()
    machine = platform.machine().lower()
    if system == "darwin" and machine in {"arm64", "aarch64", "x86_64", "amd64"}:
        return "Ollama.dmg"
    if system.startswith("win") and machine in {"x86_64", "amd64", "arm64", "aarch64"}:
        return "OllamaSetup.exe"
    if system.startswith("linux"):
        if machine in {"x86_64", "amd64"}:
            return "ollama-linux-amd64.tar.zst"
        if machine in {"arm64", "aarch64"}:
            return "ollama-linux-arm64.tar.zst"
    raise ValueError("No supported official distribution for this platform and architecture")


def _distribution_error(code: str) -> RuntimeOperationError:
    return RuntimeOperationError(
        "Official Ollama distribution could not be verified", code=code,
    )


def _official_asset(release_version: str, name: str, deadline: float, token: CancellationToken) -> tuple[int, str]:
    request = Request(
        _RELEASE_API + release_version,
        headers={"Accept": "application/vnd.github+json", "Accept-Encoding": "identity",
                 "User-Agent": "modelito"},
    )
    try:
        with urlopen(
            request, timeout=_remaining(deadline, token), cancellation=token,
            follow_redirects=False, use_proxies=False, strict_ndjson=True,
        ) as response:
            if (
                response.status != 200
                or response.headers.get("Content-Encoding") not in (None, "identity")
            ):
                raise _distribution_error("release_metadata")
            body = response.read(_RELEASE_METADATA_LIMIT + 1)
            # A bounded http.client read can return valid JSON even when
            # declared bytes are missing. Strict transport also requires
            # complete chunk framing; never authorise from a partial body.
            if response.length not in (None, 0):
                raise _distribution_error("release_metadata")
        _remaining(deadline, token)
        if len(body) > _RELEASE_METADATA_LIMIT:
            raise _distribution_error("release_metadata")
        metadata = json.loads(body)
        if (
            not isinstance(metadata, dict)
            or metadata.get("tag_name") != "v" + release_version
            or metadata.get("draft") is not False
            or metadata.get("prerelease") is not False
            or not isinstance(metadata.get("assets"), list)
        ):
            raise _distribution_error("release_metadata")
        matching = [
            asset for asset in metadata["assets"]
            if isinstance(asset, dict) and asset.get("name") == name
        ]
        if len(matching) != 1:
            raise _distribution_error("release_asset")
        asset = matching[0]
        size, digest = asset.get("size"), asset.get("digest")
        if (
            asset.get("state") != "uploaded"
            or asset.get("browser_download_url") != _RELEASE_ASSETS + release_version + "/" + name
            or type(size) is not int or size <= 0
            or not isinstance(digest, str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
        ):
            raise _distribution_error("release_asset")
        return size, digest[7:]
    except (RuntimeOperationError, RuntimeCancelledError):
        raise
    except Exception:
        # Do not include HTTP response bodies or transport exceptions in
        # application-facing diagnostics; never fall back to another source.
        _remaining(deadline, token)
        raise _distribution_error("release_metadata") from None


def _file_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _ordinary_file(info: os.stat_result) -> bool:
    return (
        stat.S_ISREG(info.st_mode)
        and not (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
    )


def validate_installation_distribution(
    manager: RuntimeManager, plan: RuntimeInstallPlan, artifact: str | os.PathLike[str],
    release_version: str, timeout: float, cancellation: CancellationToken | None,
) -> str:
    _check_plan(manager, plan, release_version)
    deadline = time.monotonic() + _timeout(timeout)
    token = _cancellation(cancellation)
    name = _distribution_asset()
    path = Path(artifact)
    if not path.is_absolute() or path.name != name:
        raise ValueError("Select the exact platform distribution at an absolute path")
    _remaining(deadline, token)
    try:
        before = path.lstat()
        if not _ordinary_file(before) or path.resolve(strict=True) != path:
            raise _distribution_error("distribution_path")
    except RuntimeOperationError:
        raise
    except (OSError, RuntimeError):
        raise _distribution_error("distribution_path") from None
    size, expected = _official_asset(release_version, name, deadline, token)
    if before.st_size != size:
        raise _distribution_error("distribution_size")
    digest = hashlib.sha256()
    total = 0
    try:
        # Refuse a replacement FIFO rather than blocking at open on POSIX.
        # O_NOFOLLOW where available, then check the held file and its name.
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as source:
            opened = os.fstat(source.fileno())
            # Windows path and descriptor stat may expose different timestamp
            # representations for the same recently written file. Compare the
            # same object identity across APIs, but preserve both independent
            # timestamp baselines and reject subsequent changes to either.
            path_identity = _file_identity(before)
            opened_identity = _file_identity(opened)
            same_object = (
                opened_identity[:3] == path_identity[:3] if os.name == "nt"
                else opened_identity == path_identity
            )
            if (
                not _ordinary_file(opened) or not same_object
                or (os.name == "nt" and not all(opened_identity[:2]))
                or _file_identity(path.lstat()) != path_identity
                or path.resolve(strict=True) != path
            ):
                raise _distribution_error("distribution_changed")
            while total < size:
                _remaining(deadline, token)
                block = source.read(min(1024 * 1024, size - total))
                if not block:
                    raise _distribution_error("distribution_size")
                total += len(block)
                digest.update(block)
            if source.read(1):
                raise _distribution_error("distribution_size")
            if (
                _file_identity(os.fstat(source.fileno())) != opened_identity
                or _file_identity(path.lstat()) != path_identity
                or path.resolve(strict=True) != path
            ):
                raise _distribution_error("distribution_changed")
    except RuntimeOperationError:
        raise
    except (OSError, RuntimeError):
        raise _distribution_error("distribution_path") from None
    _remaining(deadline, token)
    if digest.hexdigest() != expected:
        raise _distribution_error("distribution_digest")
    return expected


# No ambient proxy, credentials, HTTP downgrade or unconstrained redirect.
# The GitHub asset service sends official release downloads to one of these
# GitHub-owned HTTPS content hosts. A changed origin fails closed.
_RELEASE_DOWNLOAD_HOSTS = frozenset({
    "github.com", "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
})


def _owned_download_temp(temporary: Path, identity: tuple[int, int]) -> bool:
    """Remove a known staging file; report whether removal succeeded."""
    try:
        current = temporary.lstat()
        if (current.st_dev, current.st_ino) == identity and _ordinary_file(current):
            temporary.unlink()
            return True
    except OSError:
        # Changed/unknown staging objects are preserved, never guessed at.
        pass
    return False


def download_installation_distribution(
    manager: RuntimeManager, plan: RuntimeInstallPlan,
    destination: str | os.PathLike[str], release_version: str, max_bytes: int,
    confirmed: bool, timeout: float, cancellation: CancellationToken | None,
    on_progress: Callable[[int, int], None] | None = None,
) -> str:
    """Explicitly fetch an exact official asset, verifying before publication.

    A user-confirmed upper bound controls transfer consent. No executable is
    run, installed, extracted or auto-updated. Only an unused exact filename in
    an existing absolute directory is eligible for atomic no-overwrite publish.
    """
    _check_plan(manager, plan, release_version)
    if confirmed is not True:
        raise ValueError("Official distribution download requires explicit user confirmation")
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError("Specify a positive integer maximum download size")
    if on_progress is not None and not callable(on_progress):
        raise ValueError("on_progress must be callable or None")
    deadline = time.monotonic() + _timeout(timeout)
    token = _cancellation(cancellation)
    name = _distribution_asset()
    target = Path(destination)
    if not target.is_absolute() or target.name != name or target.parent == target:
        raise ValueError("Select a new absolute destination with the exact official asset filename")
    try:
        directory = target.parent
        if not directory.is_dir() or directory.resolve(strict=True) != directory:
            raise ValueError("Destination directory must exist without filesystem aliases")
        target.lstat()
    except FileNotFoundError:
        pass
    except ValueError:
        raise
    except OSError:
        raise _distribution_error("distribution_path") from None
    else:
        raise _distribution_error("distribution_exists")

    _remaining(deadline, token)
    size, expected = _official_asset(release_version, name, deadline, token)
    if size > max_bytes:
        raise _distribution_error("distribution_exceeds_consent")
    _remaining(deadline, token)

    temporary = None
    identity = None
    try:
        fd, location = tempfile.mkstemp(
            prefix=".modelito-ollama-", suffix=".partial", dir=str(directory),
        )
        temporary = Path(location)
        digest = hashlib.sha256()
        transferred = 0
        with os.fdopen(fd, "w+b") as output:
            stat_open = os.fstat(output.fileno())
            identity = (stat_open.st_dev, stat_open.st_ino)
            if not all(identity) or not _ordinary_file(stat_open):
                raise _distribution_error("distribution_path")
            if on_progress is not None:
                on_progress(0, size)
            request = Request(
                _RELEASE_ASSETS + release_version + "/" + name,
                headers={"Accept": "application/octet-stream",
                         "Accept-Encoding": "identity", "User-Agent": "modelito"},
                method="GET",
            )
            with urlopen(
                request, timeout=_remaining(deadline, token),
                cancellation=token, follow_redirects=True, use_proxies=False,
                strict_ndjson=True, allowed_redirect_hosts=_RELEASE_DOWNLOAD_HOSTS,
            ) as response:
                if response.status != 200 or response.headers.get("Content-Encoding") not in (None, "identity"):
                    raise _distribution_error("distribution_transfer")
                while transferred < size:
                    _remaining(deadline, token)
                    chunk = response.read(min(1024 * 1024, size - transferred))
                    _remaining(deadline, token)
                    if not chunk:
                        raise _distribution_error("distribution_size")
                    output.write(chunk)
                    digest.update(chunk)
                    transferred += len(chunk)
                    if on_progress is not None:
                        on_progress(transferred, size)
                # Honour cancellation at the last progress callback before
                # reading the terminal boundary or syncing the staged file.
                _remaining(deadline, token)
                if response.read(1):
                    raise _distribution_error("distribution_size")
            _remaining(deadline, token)
            output.flush()
            os.fsync(output.fileno())
            _remaining(deadline, token)
            # The transfer hash authenticates received bytes, not necessarily
            # the staged file. A progress callback or concurrent writer could
            # change an already written region without replacing its inode.
            if digest.hexdigest() != expected:
                raise _distribution_error("distribution_digest")
            written = os.fstat(output.fileno())
            if (
                not _ordinary_file(written)
                or (written.st_dev, written.st_ino) != identity
                or written.st_size != size
            ):
                raise _distribution_error("distribution_changed")
            output.seek(0)
            readback = hashlib.sha256()
            checked = 0
            while checked < size:
                _remaining(deadline, token)
                block = output.read(min(1024 * 1024, size - checked))
                if not block:
                    raise _distribution_error("distribution_changed")
                readback.update(block)
                checked += len(block)
            extra = output.read(1)
            _remaining(deadline, token)
            if (
                extra
                or _file_identity(os.fstat(output.fileno())) != _file_identity(written)
            ):
                raise _distribution_error("distribution_changed")
            if readback.hexdigest() != expected:
                raise _distribution_error("distribution_digest")
        _remaining(deadline, token)
        staged = temporary.lstat()
        if (
            directory.resolve(strict=True) != directory
            or not _ordinary_file(staged)
            or (staged.st_dev, staged.st_ino, staged.st_size) != (*identity, size)
            # POSIX ctime detects in-place changes even if mtime was restored
            # after descriptor verification. Windows path/descriptor times
            # can differ for an unchanged file; retain its existing policy.
            or (os.name != "nt" and _file_identity(staged) != _file_identity(written))
        ):
            raise _distribution_error("distribution_changed")
        # os.link refuses an existing target, including an unrelated file
        # created while the download was in flight; unlike os.replace it
        # cannot erase a prior installer or a completed user download.
        # Final filesystem inspection can consume the remaining deadline or
        # overlap cancellation. Do not start publication after either is observed.
        _remaining(deadline, token)
        os.link(temporary, target, follow_symlinks=False)
        # The staging name may have changed after the link was created.
        # Check ownership again before removal, and never retry uncertain
        # post-publication cleanup through the finally block.
        staging_name = temporary
        temporary = None
        if not _owned_download_temp(staging_name, identity):
            raise _distribution_error("distribution_changed")
        published = target.lstat()
        if (
            not _ordinary_file(published)
            or (published.st_dev, published.st_ino, published.st_size) != (*identity, size)
            or published.st_mtime_ns != staged.st_mtime_ns
        ):
            raise _distribution_error("distribution_changed")
        return expected
    except (RuntimeCancelledError, RuntimeOperationError):
        raise
    except Exception:
        _remaining(deadline, token)
        raise _distribution_error("distribution_transfer") from None
    finally:
        if temporary is not None and identity is not None:
            _owned_download_temp(temporary, identity)
        # A successfully linked target is never unlinked on an ambiguous
        # post-publish failure. The caller must reinspect it explicitly.




def _native_windows_powershell() -> tuple[Path, Path]:
    """Resolve trusted system PowerShell through the Win32 API, not PATH/env."""
    try:
        kernel = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
        get_directory = kernel.GetSystemDirectoryW
        get_directory.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
        get_directory.restype = ctypes.c_uint
        buffer = ctypes.create_unicode_buffer(32768)
        length = get_directory(buffer, len(buffer))
        if length <= 0 or length >= len(buffer):
            raise ValueError("native system directory unavailable")
        system_dir = Path(buffer.value)
        if not system_dir.is_absolute():
            raise ValueError("native system directory invalid")
        powershell = system_dir / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not powershell.is_file():
            raise ValueError("native PowerShell unavailable")
        return powershell, system_dir.parent
    except (AttributeError, OSError, ValueError):
        raise _distribution_error("distribution_signature") from None


def _verify_windows_installer_signature(path: Path, deadline: float, token: CancellationToken) -> None:
    """Verify a valid native Authenticode signature without executing the asset."""
    powershell, system_root = _native_windows_powershell()
    env = {
        key: os.environ[key] for key in
        ("SystemRoot", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA")
        if key in os.environ
    }
    env["SystemRoot"] = str(system_root)
    env["WINDIR"] = str(system_root)
    env["MODELITO_VERIFIED_INSTALLER"] = str(path)
    fixed_command = (
        "$ErrorActionPreference = 'Stop'; "
        "$sig = Get-AuthenticodeSignature -LiteralPath $env:MODELITO_VERIFIED_INSTALLER; "
        "if ($sig.Status -ne 'Valid' -or $null -eq $sig.SignerCertificate) { exit 1 }; "
        "[Console]::WriteLine('signature_valid'); exit 0"
    )
    try:
        result = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
             "-Command", fixed_command],
            env=env, cwd=str(system_root), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=min(_remaining(deadline, token), 120.0), check=False,
        )
        _remaining(deadline, token)
    except (RuntimeCancelledError, RuntimeOperationError):
        raise
    except (OSError, subprocess.TimeoutExpired):
        raise _distribution_error("distribution_signature") from None
    if result.returncode != 0 or result.stdout.strip() != "signature_valid":
        raise _distribution_error("distribution_signature")



def _recheck_installation_asset(
    path: Path, expected: str, deadline: float, token: CancellationToken,
) -> None:
    """Bind an OS handoff to currently observed official staged bytes."""
    try:
        before = path.lstat()
        if not _ordinary_file(before):
            raise _distribution_error("distribution_changed")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            if not _ordinary_file(opened) or (
                (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)
            ):
                raise _distribution_error("distribution_changed")
            while True:
                _remaining(deadline, token)
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
            if (
                _file_identity(os.fstat(source.fileno())) != _file_identity(opened)
                or _file_identity(path.lstat()) != _file_identity(before)
            ):
                raise _distribution_error("distribution_changed")
        if digest.hexdigest() != expected:
            raise _distribution_error("distribution_digest")
    except (RuntimeOperationError, RuntimeCancelledError):
        raise
    except OSError:
        raise _distribution_error("distribution_changed") from None




def _open_windows_installer(guard: WindowsDistributionGuard, deadline: float, token: CancellationToken) -> None:
    """Create the image synchronously while the caller holds the file guard.

    Do not delegate a mutable path to an asynchronous shell/elevation broker.
    A native elevation-required or other launch error fails closed; the user
    may still follow the official manual installation instructions.
    """
    _, system_root = _native_windows_powershell()
    environment = {
        key: os.environ[key] for key in
        ("SystemRoot", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA")
        if key in os.environ
    }
    environment["SystemRoot"] = str(system_root)
    environment["WINDIR"] = str(system_root)
    def check_deadline() -> None:
        _remaining(deadline, token)

    check_deadline()
    try:
        launch_guarded_windows_image(
            guard, arguments=(), cwd=str(system_root), environment=environment,
            before_resume=check_deadline,
        )
    except (OSError, WindowsPrivateStateError):
        raise _distribution_error("installer_handoff_failed") from None


def handoff_installation_distribution(
    manager: RuntimeManager, plan: RuntimeInstallPlan,
    artifact: str | os.PathLike[str], release_version: str,
    confirmed: bool, timeout: float, cancellation: CancellationToken | None,
) -> RuntimeInstallPlan:
    """Present a fully verified installer to the user's native OS.

    Windows requires a pinned native namespace and read-only sharing through
    Authenticode verification and synchronous image creation. macOS and Linux
    retain the separately verified manual user step until an equivalent
    object-bound handoff exists. Success is awaiting user, never installed.
    """
    _check_plan(manager, plan, release_version)
    if confirmed is not True:
        raise ValueError("Opening the OS installer requires explicit user consent")
    deadline = time.monotonic() + _timeout(timeout)
    token = _cancellation(cancellation)
    system = _platform()
    if system == "darwin":
        # LaunchServices accepts a pathname asynchronously; verification and
        # even an advisory fd lock cannot bind the bytes it opens later.
        raise _distribution_error("installer_handoff_unbound")
    if not system.startswith("win"):
        raise _distribution_error("interactive_install_unsupported")
    path = Path(artifact)
    if not path.is_absolute() or path.name != _distribution_asset():
        raise ValueError("The official staged installer path must be absolute and exact")
    digest = validate_installation_distribution(
        manager, plan, path, release_version, _remaining(deadline, token), token,
    )
    try:
        # The original name may have changed since metadata verification.
        # Hash and sign the pinned object, not the original mutable pathname.
        with guard_windows_distribution(str(path)) as guarded:
            bound = Path(guarded.verification_path)
            _recheck_installation_asset(bound, digest, deadline, token)
            _verify_windows_installer_signature(bound, deadline, token)
            _recheck_installation_asset(bound, digest, deadline, token)
            _remaining(deadline, token)
            _open_windows_installer(guarded, deadline, token)
    except WindowsPrivateStateError:
        # No path-based fallback, no privilege or permission repair.
        raise _distribution_error("installer_handoff_unbound") from None
    # The native dialog or DMG is user-mediated. Opening it never
    # establishes installation completion, ownership or model readiness.
    return plan


def resume_installation(
    manager: RuntimeManager, plan: RuntimeInstallPlan, expected_executable: str,
    release_version: str, user_step_completed: bool, timeout: float,
) -> RuntimeInstallation:
    _check_plan(manager, plan, release_version)
    if user_step_completed is not True:
        raise ValueError("Confirm completion of the user-mediated OS step explicitly")
    result = verify_installation(manager, expected_executable, timeout)
    if result.status == "verified" and result.client_version != release_version:
        return _result(
            manager, "unknown", executable=result.executable, failure=RuntimeFailure(
                "installation_version_changed",
                "The observed CLI version does not match the selected release.",
                "Inspect the installation before explicitly resuming again.",
            ),
        )
    return result
