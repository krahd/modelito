"""Run a pinned Ollama install and upgrade in disposable native environments."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from pathlib import Path
import json
import os
import platform
import shutil
import subprocess
import sys
import time

from modelito import ChatOptions, Client
from modelito._http_deadline import _direct_origin
from modelito._runtime_installation import (
    _recheck_installation_asset,
    _verify_windows_installer_signature,
)
from modelito._windows_private_state import guard_windows_distribution
from modelito.runtime import (
    CancellationToken, RuntimeCancelledError, RuntimeManager, RuntimeOperationError,
)

# Under python -I the checkout scripts directory is deliberately absent.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_hosted_native_ollama import (  # noqa: E402
    AcceptanceFailure,
    MODEL,
    MODEL_DIGEST_PREFIX,
    install_macos_dmg,
    new_endpoint,
    require,
    verify_serving_store_manifest,
)

RELEASES = ("0.40.18", "0.40.19")
ASSETS = {
    "darwin": (
        "Ollama.dmg",
        (232758599, "78880366c6ecc18891bf32eb6dd7d132938aaf55fa8bc9007503701ad6d7d1ed"),
        (233223838, "c938989f515977d56e8b4000573c9643b02aa0e8961f7c76c9c82e6aa7213bbf"),
    ),
    "linux": (
        "ollama-linux-amd64.tar.zst",
        (
            1648243083,
            "b82649006cb5b54ed1237fa2d1a26a7f939a4fd03150033759acbff7ff315adf",
        ),
        (
            1649689331,
            "8eb99f9dd91c82f4c51a2c891415bfbdf07bd43f627d82514c47dfd613d2070f",
        ),
    ),
    "linux-arm64": (
        "ollama-linux-arm64.tar.zst",
        (1704011634, "63f01dae3b65641866991e75e2aecb7aed8a4041f4c2c3c7d92862c5a47ebed6"),
        (1705316386, "29e1dd8826628d73c49655b497c70cb3f3c40f7d0d43ca8f8a150a4e6e4dbc72"),
    ),
    "win32": (
        "OllamaSetup.exe",
        (
            1953587080,
            "ad2bb47aa969b21cf8dd81b2d9f9a6d5030270ed242ef55087118c37c510acc2",
        ),
        (
            1953925384,
            "8b5714e2516809bd8b95d136d42846df2d98b87df514cd5508eb69b5e5f43143",
        ),
    ),
}


def platform_assets():
    """Select pinned native assets; never substitute x86_64 on Linux ARM64."""
    if sys.platform == "linux":
        architecture = platform.machine()
        require(architecture in ("x86_64", "aarch64"), "unsupported_linux_architecture")
        return ASSETS["linux-arm64" if architecture == "aarch64" else "linux"]
    return ASSETS[sys.platform]


def verify_host(root: Path, expected_hosted_arch: str | None) -> None:
    system, machine = sys.platform, platform.machine()
    env = os.environ
    # Preserve the explicitly invoked local macOS private-prefix test route.
    # The hosted workflow must always carry a separate native architecture
    # expectation, including macOS; a hosted mismatch must never fall through
    # to that local exception.
    hosted = (
        expected_hosted_arch is not None
        or env.get("GITHUB_ACTIONS") == "true"
        or env.get("MODELITO_INSTALL_RUNNER") is not None
    )
    if not hosted and system == "darwin":
        require(machine in ("arm64", "x86_64"), "unsupported_macos_architecture")
        return
    require(
        env.get("GITHUB_ACTIONS") == "true"
        and env.get("MODELITO_INSTALL_RUNNER") == "github-hosted"
        and env.get("GITHUB_REPOSITORY") == "krahd/modelito"
        and env.get("RUNNER_TEMP") is not None
        and root.parent == Path(env["RUNNER_TEMP"]).resolve()
        and expected_hosted_arch == machine
        and (system, machine)
        in (("linux", "x86_64"), ("linux", "aarch64"), ("darwin", "arm64"),
            ("darwin", "x86_64"), ("win32", "AMD64")),
        "standard_disposable_hosted_runner_required",
    )


def acquire_fresh(runtime, plan, asset, release, size, digest, phase, *, exercise_refusals=False):
    """Single completed public acquisition, with optional explicit refusal probes."""
    destination = asset.parent
    destination.mkdir(mode=0o700)

    def fetch(**overrides):
        options = dict(destination=asset, release_version=release,
                       max_bytes=size, confirmed=True, timeout=900)
        options.update(overrides)
        return runtime.download_installation_distribution(plan, **options)

    def require_empty():
        require(not list(destination.iterdir()), "distribution_staging_not_empty")

    if exercise_refusals:
        try:
            fetch(confirmed=False)
        except ValueError:
            require_empty()
        else:
            raise AcceptanceFailure("distribution_consent_not_required")
        try:
            fetch(max_bytes=1)
        except RuntimeOperationError as exc:
            require(exc.code == "distribution_exceeds_consent", "distribution_ceiling_wrong_failure")
            require_empty()
        else:
            raise AcceptanceFailure("distribution_ceiling_not_enforced")

        token = CancellationToken()
        cancelled = []

        def cancel_after_bytes(received, total):
            require(total == size and 0 <= received <= total, "distribution_progress_invalid")
            cancelled.append(received)
            if received:
                token.cancel()

        try:
            fetch(cancellation=token, on_progress=cancel_after_bytes)
        except RuntimeCancelledError:
            require(len(cancelled) >= 2 and cancelled[0] == 0
                    and 0 < cancelled[-1] < size and token.cancelled,
                    "distribution_cancellation_not_observed")
            require_empty()
        else:
            raise AcceptanceFailure("distribution_cancellation_published")
        phase["consent_refused"] = True
        phase["size_ceiling_refused"] = True
        phase["cancelled_after_bytes"] = cancelled[-1]
        phase["partial_cleanup"] = True

    last, events = -1, 0

    def progress(received, total):
        nonlocal last, events
        require(
            type(received) is int and type(total) is int
            and total == size and 0 <= received <= size
            and (received == 0 if events == 0 else received > last),
            "distribution_progress_invalid",
        )
        last = received
        events += 1

    observed = fetch(on_progress=progress)
    require(observed == digest, "pinned_asset_digest_changed")
    require(last == size and events >= 2, "distribution_progress_incomplete")
    require(list(destination.iterdir()) == [asset], "distribution_staging_not_clean")
    if exercise_refusals:
        try:
            fetch()
        except RuntimeOperationError as exc:
            require(exc.code == "distribution_exists", "distribution_overwrite_wrong_failure")
        else:
            raise AcceptanceFailure("distribution_overwrite_not_refused")
        phase["overwrite_refused"] = True
    verified = runtime.validate_installation_distribution(
        plan, artifact=asset, release_version=release, timeout=300,
    )
    require(verified == digest, "distribution_revalidation_mismatch")
    require(asset.stat().st_size == size, "pinned_asset_size_changed")
    require(list(destination.iterdir()) == [asset], "distribution_staging_not_clean")
    phase["acquisition"] = "public_download_and_revalidation"
    phase["distribution_progress_events"] = events
    phase["distribution_bytes"] = last
    return asset


def acquire(runtime, plan, root, release, cached_assets, size, digest, phase):
    asset_name = platform_assets()[0]
    if cached_assets is not None:
        asset = cached_assets / release / asset_name
        observed = runtime.validate_installation_distribution(
            plan, artifact=asset, release_version=release, timeout=180,
        )
        require(observed == digest, "pinned_asset_digest_changed")
        require(asset.stat().st_size == size, "pinned_asset_size_changed")
        phase["acquisition"] = "explicit_cached_asset"
        return asset
    return acquire_fresh(
        runtime, plan, root / ("official-" + release) / asset_name,
        release, size, digest, phase,
    )


def apply_release(asset, install, stage, digest, env, report):
    if sys.platform == "win32":
        # The upstream installer may start the tray app and kill matching
        # processes. This branch runs only in the disposable hosted image.
        deadline = time.monotonic() + 180
        token = CancellationToken()
        with guard_windows_distribution(str(asset)) as guard:
            bound = Path(guard.verification_path)
            _recheck_installation_asset(bound, digest, deadline, token)
            _verify_windows_installer_signature(bound, deadline, token)
            _recheck_installation_asset(bound, digest, deadline, token)
            subprocess.run(
                [str(asset), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                check=True,
                timeout=480,
                cwd=stage,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        report["authenticode"] = "valid"
        return install / "ollama.exe"

    prepared = stage / "prepared"
    prepared.mkdir()
    if sys.platform == "darwin":
        cli = install_macos_dmg(asset, prepared, stage, report)
    else:
        subprocess.run(
            [
                "/usr/bin/tar",
                "--zstd",
                "--no-same-owner",
                "--no-same-permissions",
                "-xf",
                str(asset),
                "-C",
                str(prepared),
            ],
            check=True,
            timeout=240,
        )
        cli = prepared / "bin" / "ollama"
    relative = cli.relative_to(prepared)
    if install.exists():
        install.rename(stage / "replaced")
        try:
            prepared.rename(install)
        except OSError:
            (stage / "replaced").rename(install)
            raise
        shutil.rmtree(stage / "replaced")
    else:
        prepared.rename(install)
    return install / relative


@contextmanager
def server(cli, endpoint, env, log):
    with (
        log.open("xb") as output,
        subprocess.Popen(
            [str(cli), "serve"],
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            env={**env, "OLLAMA_HOST": endpoint},
            cwd=log.parent,
        ) as process,
    ):
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def verify_sample_identity(runtime, process, store, release, digest):
    """Require fresh observations at the inference boundary, not a reservation."""
    require(process.poll() is None, "installed_server_exited")
    observed = runtime.inspect(timeout=3)
    require(
        observed.failure is None and observed.verified_runtime is True
        and observed.version == release,
        "sample_server_identity_changed",
    )
    entries = runtime.list_models(timeout=15)
    require(
        len(entries) == 1 and entries[0].name == MODEL
        and entries[0].digest == digest
        and entries[0].remote_model is None and entries[0].remote_host is None,
        "sample_model_identity_changed",
    )
    verify_serving_store_manifest(store, digest.removeprefix("sha256:"))
    require(process.poll() is None, "installed_server_exited")


def sample(runtime, cli, env, stage, store, release, previous, benchmark):
    deadline = time.monotonic() + 90
    with server(cli, runtime.endpoint, env, stage / "serve.log") as process:
        with _direct_origin(runtime.endpoint):
            while time.monotonic() < deadline:
                require(process.poll() is None, "installed_server_exited")
                observed = runtime.inspect(timeout=3)
                if observed.version is not None:
                    require(observed.version == release, "wrong_server_version")
                    break
                time.sleep(0.5)
            else:
                require(False, "installed_server_not_ready")
            before = {
                entry.name: entry.digest for entry in runtime.list_models(timeout=15)
            }
            if previous is None:
                require(not before, "clean_store_not_empty")
                with runtime.download(MODEL, timeout=360) as download:
                    for _ in download:
                        pass
                    require(download.result is not None, "model_download_not_verified")
                    digest = download.result.installed_model.digest
                require(
                    isinstance(digest, str)
                    and digest.removeprefix("sha256:").startswith(MODEL_DIGEST_PREFIX),
                    "model_digest_changed",
                )
            else:
                require(before == {MODEL: previous}, "upgraded_store_not_preserved")
                digest = previous
            require(digest is not None, "model_digest_missing")
            verify_sample_identity(runtime, process, store, release, digest)
            answer = Client(
                "ollama", host=runtime.endpoint, model=MODEL, timeout=90
            ).chat(
                ["Reply with the word OK."],
                {"num_predict": 512},
                options=ChatOptions(),
            )
            require(
                answer.status == "completed" and bool(answer.text.strip()),
                "native_inference_failed",
            )
            verify_sample_identity(runtime, process, store, release, digest)
            if benchmark:
                from modelito.local_benchmark import run_benchmark

                report = run_benchmark(
                    provider="ollama",
                    base_url=runtime.endpoint + "/v1",
                    model=MODEL,
                    api_key=None,
                    timeout=120,
                    max_tokens=96,
                    reasoning_effort="none",
                    repetitions=3,
                    context_turns=(1, 2, 4, 8),
                    pid=process.pid,
                )
                require(
                    report["first_request"]["ttft_ms"] is not None
                    and report["warm_prefix"]["reuse"]["median_ttft_ms"] is not None
                    and all(
                        row["median_ttft_ms"] is not None
                        for row in report["context_scaling"]
                    )
                    and report["cancellation"]["post_cancel_probe"]["ttft_ms"]
                    is not None,
                    "benchmark_answer_samples_missing",
                )
                verify_sample_identity(runtime, process, store, release, digest)
                with (stage / "benchmark.json").open("x", encoding="utf-8") as handle:
                    json.dump(report, handle, indent=2)
        return digest


def discover_and_resume(runtime, plan, cli, release, system_path, phase):
    """Observe the read-only public discovery result before executing a CLI."""
    previous_path = os.environ["PATH"]
    # Windows installs to a supported common user location. Do not inject
    # that location into PATH: a still-running GUI cannot assume that an
    # installer has refreshed its inherited environment. Private POSIX
    # prefixes deliberately use an explicitly configured absolute PATH.
    windows = sys.platform == "win32"
    os.environ["PATH"] = (
        system_path if windows else str(cli.parent) + os.pathsep + system_path
    )
    try:
        candidate = runtime.inspect_installation()
        require(
            candidate.status == "candidate_found"
            and candidate.failure is None
            and candidate.client_version is None
            and candidate.executable is not None
            and Path(candidate.executable) == cli.resolve(strict=True),
            "installed_cli_discovery_not_verified",
        )
        phase["cli_discovery"] = (
            "common_user_location" if windows else "explicit_private_prefix_path"
        )
        return runtime.resume_installation(
            plan,
            expected_executable=candidate.executable,
            release_version=release,
            user_step_completed=True,
            timeout=90,
        )
    finally:
        os.environ["PATH"] = previous_path


def run(root, cached_assets, benchmark, report, expected_hosted_arch=None):
    verify_host(root, expected_hosted_arch)
    if expected_hosted_arch is not None:
        require(cached_assets is None and not benchmark, "hosted_acceptance_scope_changed")
    require(
        root.is_absolute() and root.parent.resolve(strict=True) == root.parent,
        "absolute_resolved_parent_required",
    )
    windows = sys.platform == "win32"
    install = (
        Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Ollama"
        if windows
        else root / "install"
    )
    require(not install.exists(), "fresh_install_directory_required")
    root.mkdir(mode=0o700)
    home, scratch, store = (root / label for label in ("home", "tmp", "models"))
    for folder in (home, scratch, store):
        folder.mkdir(mode=0o700)

    # Preserve only OS execution variables needed by the actual installer.
    env = {
        name: os.environ[name]
        for name in (
            "SystemRoot",
            "WINDIR",
            "COMSPEC",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "ProgramData",
            "ProgramFiles",
            "SystemDrive",
            "USERNAME",
        )
        if windows and name in os.environ
    }
    system_path = (
        str(Path(env["SystemRoot"]) / "System32")
        if windows
        else "/usr/bin:/bin:/usr/sbin"
    )
    env.update(
        {
            "HOME": str(home),
            "TMPDIR": str(scratch),
            "TEMP": str(scratch),
            "TMP": str(scratch),
            "PATH": system_path,
            "OLLAMA_MODELS": str(store),
            "OLLAMA_NO_CLOUD": "1",
            "OLLAMA_CONTEXT_LENGTH": "2048",
            "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_MAX_LOADED_MODELS": "1",
        }
    )
    # The Windows installer may launch its own app. Give it a different
    # loopback endpoint from the exact CLI child used for acceptance.
    env["OLLAMA_HOST"] = new_endpoint()
    digest = None
    report["phases"] = []
    specs = platform_assets()[1:]
    saved_env = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        for release, action, spec in zip(
            RELEASES, ("install", "update"), specs, strict=True
        ):
            size, sha = spec
            stage = root / release
            stage.mkdir()
            runtime = RuntimeManager(
                endpoint=new_endpoint(), application_id="native-install-upgrade"
            )
            plan = runtime.plan_installation(action=action)
            phase = {"action": action, "requested_version": release}
            report["phases"].append(phase)
            asset = acquire(runtime, plan, root, release, cached_assets, size, sha, phase)
            phase["asset_sha256"] = sha
            cli = apply_release(asset, install, stage, sha, env, phase)
            result = discover_and_resume(
                runtime, plan, cli, release, system_path, phase
            )
            phase["cli_status"] = result.status
            phase["cli_failure"] = result.failure.code if result.failure else None
            require(
                result.status == "verified" and result.client_version == release,
                "installed_cli_version_not_verified",
            )
            phase["cli_version"] = result.client_version
            digest = sample(runtime, cli, env, stage, store, release, digest, benchmark)
            phase["inference_and_store_digest"] = digest
            phase["pre_and_post_inference_identity_observed"] = True
            if cached_assets is None:
                asset.unlink()
    finally:
        os.environ.clear()
        os.environ.update(saved_env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-install-upgrade", action="store_true", required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--cached-assets", type=Path)
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--expected-hosted-architecture", choices=("x86_64", "aarch64", "arm64", "AMD64"))
    args = parser.parse_args()
    require(
        args.cached_assets is None or sys.platform == "darwin",
        "cached_assets_macos_only",
    )
    report = {
        "platform": sys.platform,
        "architecture": platform.machine(),
        "scope": {
            "win32": "native_unattended_installer",
            "darwin": "private_signed_app_bundle",
            "linux": "private_native_archive_prefix",
        }.get(sys.platform),
        "interactive_gui_observed": False,
        "result": "failed",
    }
    try:
        run(args.root, args.cached_assets, args.benchmark, report, args.expected_hosted_architecture)
    except AcceptanceFailure as exc:
        report["failure"] = str(exc)
    except Exception as exc:
        report["failure"] = getattr(exc, "code", None) or type(exc).__name__
    else:
        report["result"] = "passed"
    print(json.dumps(report, indent=2))
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
