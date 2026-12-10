"""Offline acceptance-harness gates; no downloads, installers or providers."""

from contextlib import nullcontext
import hashlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from modelito.runtime import RuntimeCancelledError, RuntimeOperationError

spec = importlib.util.spec_from_file_location(
    "native_install_upgrade",
    Path(__file__).parents[1] / "scripts/check_native_ollama_install_upgrade.py",
)
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


def fake_host(monkeypatch, system, machine, env):
    monkeypatch.setattr(native, "sys", SimpleNamespace(platform=system))
    monkeypatch.setattr(native, "platform", SimpleNamespace(machine=lambda: machine))
    monkeypatch.setattr(native, "os", SimpleNamespace(environ=env))


@pytest.mark.parametrize("system,machine", [
    ("darwin", "x86_64"), ("darwin", "arm64"),
    ("linux", "x86_64"), ("linux", "aarch64"), ("win32", "AMD64"),
])
def test_hosted_gate_requires_exact_native_architecture(monkeypatch, tmp_path, system, machine):
    root = tmp_path.resolve() / "test"
    env = {"GITHUB_ACTIONS": "true", "MODELITO_INSTALL_RUNNER": "github-hosted",
           "GITHUB_REPOSITORY": "krahd/modelito", "RUNNER_TEMP": str(root.parent)}
    fake_host(monkeypatch, system, machine, env)
    native.verify_host(root, machine)
    for wrong in (None, "not-native"):
        with pytest.raises(native.AcceptanceFailure, match="standard_disposable_hosted_runner_required"):
            native.verify_host(root, wrong)


@pytest.mark.parametrize("key,value", [
    ("GITHUB_ACTIONS", "false"), ("MODELITO_INSTALL_RUNNER", "self-hosted"),
    ("GITHUB_REPOSITORY", "other/modelito"), ("RUNNER_TEMP", None),
    ("RUNNER_TEMP", "other"),
])
def test_intel_hosted_gate_never_falls_through_to_local_mac(monkeypatch, tmp_path, key, value):
    root = tmp_path.resolve() / "test"
    env = {"GITHUB_ACTIONS": "true", "MODELITO_INSTALL_RUNNER": "github-hosted",
           "GITHUB_REPOSITORY": "krahd/modelito", "RUNNER_TEMP": str(root.parent)}
    if value is None:
        del env[key]
    else:
        env[key] = value
    fake_host(monkeypatch, "darwin", "x86_64", env)
    with pytest.raises(native.AcceptanceFailure, match="standard_disposable_hosted_runner_required"):
        native.verify_host(root, "x86_64")


def test_hosted_gate_rejects_extra_scope_before_directory_creation(monkeypatch, tmp_path):
    root = tmp_path.resolve() / "test"
    env = {"GITHUB_ACTIONS": "true", "MODELITO_INSTALL_RUNNER": "github-hosted",
           "GITHUB_REPOSITORY": "krahd/modelito", "RUNNER_TEMP": str(root.parent)}
    fake_host(monkeypatch, "darwin", "x86_64", env)
    for cached, benchmark in ((tmp_path, False), (None, True)):
        with pytest.raises(native.AcceptanceFailure, match="hosted_acceptance_scope_changed"):
            native.run(root, cached, benchmark, {}, "x86_64")
        assert not root.exists()


def test_explicit_local_mac_route_is_not_hosted_evidence(monkeypatch, tmp_path):
    fake_host(monkeypatch, "darwin", "arm64", {})
    native.verify_host(tmp_path.resolve() / "private", None)
    with pytest.raises(native.AcceptanceFailure):
        native.verify_host(tmp_path.resolve() / "private", "arm64")


@pytest.mark.parametrize("case", ["valid", "digest", "progress", "incomplete",
                                  "leftover", "revalidate", "size", "error"])
def test_fresh_acquisition_requires_public_verified_transfer(monkeypatch, tmp_path, case):
    monkeypatch.setattr(native, "sys", SimpleNamespace(platform="darwin"))
    content = b"synthetic distribution"
    digest = hashlib.sha256(content).hexdigest()
    size = len(content)
    runtime, plan, phase = Mock(), object(), {}
    expected = tmp_path / "official-0.40.18" / "Ollama.dmg"

    def download(selected, **kwargs):
        assert selected is plan
        assert kwargs["destination"] == expected
        assert kwargs["release_version"] == "0.40.18"
        assert kwargs["confirmed"] is True
        assert kwargs["max_bytes"] == size
        assert kwargs["timeout"] == 900
        progress = kwargs["on_progress"]
        progress(0, size)
        if case == "error":
            raise RuntimeOperationError("test refusal", code="distribution_transfer")
        progress(1, size)
        if case == "progress":
            progress(1, size)
        if case != "incomplete":
            progress(size, size)
        expected.write_bytes(content if case != "size" else b"x")
        if case == "leftover":
            expected.with_suffix(".partial").write_bytes(b"partial")
        return "0" * 64 if case == "digest" else digest

    runtime.download_installation_distribution.side_effect = download
    runtime.validate_installation_distribution.return_value = (
        "0" * 64 if case == "revalidate" else digest
    )
    if case == "valid":
        assert native.acquire(runtime, plan, tmp_path, "0.40.18", None,
                              size, digest, phase) == expected
        assert phase == {"acquisition": "public_download_and_revalidation",
                         "distribution_progress_events": 3,
                         "distribution_bytes": size}
        runtime.validate_installation_distribution.assert_called_once_with(
            plan, artifact=expected, release_version="0.40.18", timeout=300)
    else:
        with pytest.raises((native.AcceptanceFailure, RuntimeOperationError)):
            native.acquire(runtime, plan, tmp_path, "0.40.18", None,
                           size, digest, phase)
        if case not in {"size", "revalidate"}:
            runtime.validate_installation_distribution.assert_not_called()
    runtime.download_installation_distribution.assert_called_once()


def test_cached_asset_revalidated_without_download(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "sys", SimpleNamespace(platform="darwin"))
    asset = tmp_path / "0.40.18" / "Ollama.dmg"
    asset.parent.mkdir()
    asset.write_bytes(b"fixture")
    digest = hashlib.sha256(b"fixture").hexdigest()
    runtime = Mock()
    runtime.validate_installation_distribution.return_value = digest
    plan, phase = object(), {}
    assert native.acquire(runtime, plan, tmp_path, "0.40.18", tmp_path,
                          7, digest, phase) == asset
    assert phase == {"acquisition": "explicit_cached_asset"}
    runtime.download_installation_distribution.assert_not_called()
    runtime.validate_installation_distribution.assert_called_once_with(
        plan, artifact=asset, release_version="0.40.18", timeout=180)


@pytest.mark.parametrize("case", ["valid", "consent", "ceiling", "cancelled_published",
                                  "cancelled_leftover", "cancelled_no_bytes", "overwrite"])
def test_explicit_acquisition_refusal_probes(tmp_path, case):
    target = tmp_path / "stage" / "OllamaSetup.exe"
    content = b"synthetic distribution"
    digest = hashlib.sha256(content).hexdigest()
    size = len(content)
    runtime, plan, phase = Mock(), object(), {}

    def download(selected, **kwargs):
        assert selected is plan
        assert kwargs["destination"] == target
        assert kwargs["release_version"] == "0.40.18"
        if not kwargs["confirmed"]:
            if case != "consent":
                raise ValueError("consent required")
            return digest
        if kwargs["max_bytes"] == 1:
            if case != "ceiling":
                raise RuntimeOperationError("ceiling", code="distribution_exceeds_consent")
            return digest
        token = kwargs.get("cancellation")
        if token is not None:
            progress = kwargs["on_progress"]
            progress(0, size)
            if case != "cancelled_no_bytes":
                progress(1, size)
                assert token.cancelled
            if case == "cancelled_published":
                target.write_bytes(content)
                return digest
            if case == "cancelled_leftover":
                target.with_suffix(".partial").write_bytes(b"partial")
            raise RuntimeCancelledError()
        if target.exists():
            if case != "overwrite":
                raise RuntimeOperationError("exists", code="distribution_exists")
            return digest
        progress = kwargs["on_progress"]
        progress(0, size)
        progress(size, size)
        target.write_bytes(content)
        return digest

    runtime.download_installation_distribution.side_effect = download
    runtime.validate_installation_distribution.return_value = digest
    if case == "valid":
        assert native.acquire_fresh(runtime, plan, target, "0.40.18", size,
                                    digest, phase, exercise_refusals=True) == target
        assert runtime.download_installation_distribution.call_count == 5
        assert phase["cancelled_after_bytes"] == 1
        assert phase["partial_cleanup"] and phase["overwrite_refused"]
        assert target.read_bytes() == content
        runtime.validate_installation_distribution.assert_called_once()
    else:
        with pytest.raises(native.AcceptanceFailure):
            native.acquire_fresh(runtime, plan, target, "0.40.18", size,
                                 digest, phase, exercise_refusals=True)
        runtime.validate_installation_distribution.assert_not_called()

@pytest.mark.parametrize("architecture,name", [
    ("x86_64", "ollama-linux-amd64.tar.zst"),
    ("aarch64", "ollama-linux-arm64.tar.zst"),
])
def test_linux_assets_are_exact_native_architecture(monkeypatch, architecture, name):
    fake_host(monkeypatch, "linux", architecture, {})
    asset, first, second = native.platform_assets()
    assert asset == name
    assert first != second
    if architecture == "aarch64":
        assert first == (1704011634, "63f01dae3b65641866991e75e2aecb7aed8a4041f4c2c3c7d92862c5a47ebed6")
        assert second == (1705316386, "29e1dd8826628d73c49655b497c70cb3f3c40f7d0d43ca8f8a150a4e6e4dbc72")


def test_linux_unknown_architecture_never_defaults_to_amd64(monkeypatch):
    fake_host(monkeypatch, "linux", "riscv64", {})
    with pytest.raises(native.AcceptanceFailure, match="unsupported_linux_architecture"):
        native.platform_assets()


@pytest.mark.parametrize("case", [
    "valid", "before_version", "after_version", "after_unverified", "after_failed_inspection",
    "before_remote", "after_remote", "after_digest", "after_missing",
    "after_duplicate", "after_manifest", "after_child_exit",
])
def test_upgrade_sample_requires_identity_on_both_sides_of_inference(monkeypatch, tmp_path, case):
    digest = "sha256:" + "a" * 64
    release = "0.40.19"
    entry = SimpleNamespace(name=native.MODEL, digest=digest,
                            remote_model=None, remote_host=None)
    observation = SimpleNamespace(version=release, verified_runtime=True, failure=None)
    runtime, process, client = Mock(), Mock(), Mock()
    runtime.endpoint = "http://127.0.0.1:12345"
    process.poll.return_value = None
    runtime.inspect.return_value = observation
    runtime.list_models.return_value = (entry,)
    client.chat.return_value = SimpleNamespace(status="completed", text="OK")
    monkeypatch.setattr(native, "server", lambda *args: nullcontext(process))
    monkeypatch.setattr(native, "_direct_origin", lambda endpoint: nullcontext())
    monkeypatch.setattr(native, "Client", lambda *args, **kwargs: client)
    manifest = Mock()
    monkeypatch.setattr(native, "verify_serving_store_manifest", manifest)

    if case == "before_version":
        runtime.inspect.side_effect = [
            observation, SimpleNamespace(version="0.40.18", verified_runtime=True, failure=None),
        ]
    if case == "before_remote":
        runtime.list_models.side_effect = [
            (entry,), (SimpleNamespace(name=native.MODEL, digest=digest,
                                      remote_model="alias", remote_host=None),),
        ]

    def infer(*args, **kwargs):
        if case == "after_version":
            runtime.inspect.return_value = SimpleNamespace(version="0.40.18", verified_runtime=True, failure=None)
        if case == "after_unverified":
            runtime.inspect.return_value = SimpleNamespace(version=release, verified_runtime=None, failure=None)
        if case == "after_failed_inspection":
            runtime.inspect.return_value = SimpleNamespace(
                version=release, verified_runtime=True, failure=object(),
            )
        if case == "after_remote":
            runtime.list_models.return_value = (
                SimpleNamespace(name=native.MODEL, digest=digest,
                                remote_model=None, remote_host="remote.invalid"),
            )
        if case == "after_digest":
            runtime.list_models.return_value = (
                SimpleNamespace(name=native.MODEL, digest="b" * 64,
                                remote_model=None, remote_host=None),
            )
        if case == "after_missing":
            runtime.list_models.return_value = ()
        if case == "after_duplicate":
            runtime.list_models.return_value = (entry, entry)
        if case == "after_manifest":
            manifest.side_effect = native.AcceptanceFailure("manifest_changed")
        if case == "after_child_exit":
            process.poll.return_value = 1
        return client.chat.return_value

    client.chat.side_effect = infer
    if case == "valid":
        assert native.sample(runtime, tmp_path / "ollama", {}, tmp_path,
                             tmp_path, release, digest, False) == digest
        assert manifest.call_count == 2
        manifest.assert_called_with(tmp_path, "a" * 64)
    else:
        with pytest.raises(native.AcceptanceFailure):
            native.sample(runtime, tmp_path / "ollama", {}, tmp_path,
                          tmp_path, release, digest, False)
    assert client.chat.call_count == (0 if case.startswith("before_") else 1)


@pytest.mark.parametrize("system", ["win32", "linux", "darwin"])
@pytest.mark.parametrize("case", ["valid", "not_found", "wrong_path", "version", "failure",
                                  "missing_path", "resume_error"])
def test_discovery_before_exact_release_resume(monkeypatch, tmp_path, system, case):
    monkeypatch.setattr(native, "sys", SimpleNamespace(platform=system))
    monkeypatch.setenv("PATH", "original")
    cli = tmp_path / ("ollama.exe" if system == "win32" else "ollama")
    cli.write_bytes(b"never executed")
    cli = cli.resolve()
    runtime, plan, phase = Mock(), object(), {}
    candidate = SimpleNamespace(status="candidate_found", executable=str(cli),
                                client_version=None, failure=None)
    if case == "not_found":
        candidate.status = "not_found"
    if case == "wrong_path":
        candidate.executable = str(tmp_path / "other-ollama")
    if case == "version":
        candidate.client_version = "0.40.19"
    if case == "failure":
        candidate.failure = object()
    if case == "missing_path":
        candidate.executable = None

    expected_path = (
        "system" if system == "win32"
        else str(cli.parent) + native.os.pathsep + "system"
    )

    def inspect():
        assert native.os.environ["PATH"] == expected_path
        runtime.resume_installation.assert_not_called()
        return candidate

    runtime.inspect_installation.side_effect = inspect
    if case == "resume_error":
        runtime.resume_installation.side_effect = RuntimeError("resume failed")

    if case == "valid":
        assert native.discover_and_resume(runtime, plan, cli, "0.40.19", "system",
                                          phase) is runtime.resume_installation.return_value
        runtime.resume_installation.assert_called_once_with(
            plan, expected_executable=str(cli), release_version="0.40.19",
            user_step_completed=True, timeout=90,
        )
        assert phase == {"cli_discovery": (
            "common_user_location" if system == "win32"
            else "explicit_private_prefix_path"
        )}
    elif case == "resume_error":
        with pytest.raises(RuntimeError, match="resume failed"):
            native.discover_and_resume(runtime, plan, cli, "0.40.19", "system", phase)
        runtime.resume_installation.assert_called_once()
    else:
        with pytest.raises(native.AcceptanceFailure, match="installed_cli_discovery_not_verified"):
            native.discover_and_resume(runtime, plan, cli, "0.40.19", "system", phase)
        runtime.resume_installation.assert_not_called()
        assert not phase
    runtime.inspect_installation.assert_called_once_with()
    assert native.os.environ["PATH"] == "original"
