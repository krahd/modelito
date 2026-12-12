"""Official installer downloads: offline authenticated-metadata and HTTP fixtures.

No real release, installer or model is downloaded or executed.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
from io import BytesIO
import os
from pathlib import Path
import time
from urllib.request import Request

import pytest

from modelito import _runtime_installation as installation
from modelito import _http_deadline as transport
from modelito.runtime import (
    CancellationToken, RuntimeCancelledError, RuntimeManager, RuntimeOperationError,
)

PAYLOAD = b"synthetic vendor distribution; not executable" * 3
VERSION = "0.40.18"
NAME = "OllamaSetup.exe" if os.name == "nt" else "ollama-linux-amd64.tar.zst"


@pytest.fixture
def runtime(monkeypatch):
    # Use the Windows distribution fixture on native Windows filesystems;
    # all transfers remain synthetic and no installer is ever executed.
    monkeypatch.setattr(installation, "_platform", lambda: "win32" if os.name == "nt" else "linux")
    monkeypatch.setattr(installation.platform, "machine", lambda: "x86_64")
    return RuntimeManager(endpoint="http://127.0.0.1:11434", application_id="test-download")


@pytest.fixture
def peer(monkeypatch):
    data = {"bytes": PAYLOAD, "size": len(PAYLOAD), "digest": hashlib.sha256(PAYLOAD).hexdigest(),
            "metadata": [], "requests": [], "status": 200, "encoding": None}

    def metadata(release, name, deadline, token):
        data["metadata"].append((release, name))
        assert release == VERSION and name == NAME
        return data["size"], data["digest"]

    class Response(BytesIO):
        def __init__(self, payload):
            super().__init__(payload)
            self.status = data["status"]
            self.headers = {"Content-Encoding": data["encoding"]} if data["encoding"] else {}

    @contextmanager
    def fetch(request, **kwargs):
        data["requests"].append(request)
        assert isinstance(request, Request)
        assert request.full_url == (
            "https://github.com/ollama/ollama/releases/download/v" + VERSION + "/" + NAME
        )
        assert request.get_method() == "GET"
        assert kwargs["use_proxies"] is False
        assert kwargs["follow_redirects"] is True
        assert kwargs["strict_ndjson"] is True  # HTTP framing, not content format
        assert kwargs["allowed_redirect_hosts"] == installation._RELEASE_DOWNLOAD_HOSTS
        assert kwargs["timeout"] > 0
        with Response(data["bytes"]) as result:
            yield result

    monkeypatch.setattr(installation, "_official_asset", metadata)
    monkeypatch.setattr(installation, "urlopen", fetch)
    return data


def download(runtime, directory, *, max_bytes=len(PAYLOAD), confirmed=True, **kwargs):
    path = directory / NAME
    return runtime.download_installation_distribution(
        runtime.plan_installation(action="install"),
        destination=path, release_version=VERSION, max_bytes=max_bytes,
        confirmed=confirmed, timeout=3, **kwargs,
    )


def test_exact_download_is_verified_then_published_once(runtime, peer, tmp_path):
    observations = []
    digest = download(runtime, tmp_path, on_progress=lambda received, total:
                      observations.append((received, total)))
    path = tmp_path / NAME
    assert path.read_bytes() == PAYLOAD
    assert digest == peer["digest"]
    assert observations == [(0, len(PAYLOAD)), (len(PAYLOAD), len(PAYLOAD))]
    assert len(peer["metadata"]) == len(peer["requests"]) == 1
    assert not list(tmp_path.glob(".modelito-*.partial"))


def test_consent_and_max_bytes_fail_before_network(runtime, peer, tmp_path):
    plan = runtime.plan_installation(action="install")
    for kwargs in (
        {"confirmed": False, "max_bytes": len(PAYLOAD)},
        {"confirmed": 1, "max_bytes": len(PAYLOAD)},
        {"confirmed": True, "max_bytes": 0},
        {"confirmed": True, "max_bytes": True},
    ):
        with pytest.raises(ValueError):
            runtime.download_installation_distribution(
                plan, destination=tmp_path / NAME, release_version=VERSION,
                timeout=3, **kwargs,
            )
    assert peer["metadata"] == peer["requests"] == []
    assert list(tmp_path.iterdir()) == []


def test_known_asset_size_exceeding_explicit_consent_never_fetches(runtime, peer, tmp_path):
    with pytest.raises(RuntimeOperationError) as caught:
        download(runtime, tmp_path, max_bytes=len(PAYLOAD) - 1)
    assert caught.value.code == "distribution_exceeds_consent"
    assert len(peer["metadata"]) == 1 and peer["requests"] == []
    assert not list(tmp_path.iterdir())


def test_existing_target_is_untouched_and_blocks_network(runtime, peer, tmp_path):
    target = tmp_path / NAME
    target.write_bytes(b"prior verified evidence")
    with pytest.raises(RuntimeOperationError) as caught:
        download(runtime, tmp_path)
    assert caught.value.code == "distribution_exists"
    assert target.read_bytes() == b"prior verified evidence"
    assert peer["metadata"] == peer["requests"] == []


@pytest.mark.parametrize("change,expected", [
    ("digest", "distribution_digest"),
    ("short", "distribution_size"),
    ("extra", "distribution_size"),
    ("bad_status", "distribution_transfer"),
    ("encoding", "distribution_transfer"),
])
def test_invalid_vendor_response_never_publishes(runtime, peer, tmp_path, change, expected):
    if change == "digest":
        peer["digest"] = "0" * 64
    elif change == "short":
        peer["bytes"] = PAYLOAD[:-1]
    elif change == "extra":
        peer["bytes"] = PAYLOAD + b"x"
    elif change == "bad_status":
        peer["status"] = 403
    else:
        peer["encoding"] = "gzip"
    with pytest.raises(RuntimeOperationError) as error:
        download(runtime, tmp_path)
    assert error.value.code == expected
    assert not (tmp_path / NAME).exists()
    assert not list(tmp_path.glob(".modelito-*.partial"))


def test_download_cancellation_prevents_publication(runtime, peer, tmp_path):
    token = CancellationToken()
    events = []

    def cancel(received, total):
        events.append((received, total))
        if received == total:
            token.cancel()

    with pytest.raises(RuntimeCancelledError):
        download(runtime, tmp_path, cancellation=token, on_progress=cancel)
    assert events and events[-1][0] == len(PAYLOAD)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("invalid_digest", [False, True])
def test_final_progress_cancel_skips_sync(runtime, peer, tmp_path, monkeypatch, invalid_digest):
    if invalid_digest:
        peer["digest"] = "0" * 64
    token = CancellationToken()
    syncs = []

    def sync(fd):
        syncs.append(fd)

    def cancel(received, total):
        if received == total:
            token.cancel()

    monkeypatch.setattr(installation.os, "fsync", sync)
    with pytest.raises(RuntimeCancelledError):
        download(runtime, tmp_path, cancellation=token, on_progress=cancel)
    assert syncs == []
    assert not list(tmp_path.iterdir())


def test_cancel_during_sync_precedes_digest_error(runtime, peer, tmp_path, monkeypatch):
    peer["digest"] = "0" * 64
    token = CancellationToken()
    syncs = []

    def sync(fd):
        syncs.append(fd)
        token.cancel()

    monkeypatch.setattr(installation.os, "fsync", sync)
    with pytest.raises(RuntimeCancelledError):
        download(runtime, tmp_path, cancellation=token)
    assert len(syncs) == 1
    assert not list(tmp_path.iterdir())


def test_download_cannot_overwrite_racing_user_file(runtime, peer, tmp_path):
    target = tmp_path / NAME

    def publish_race(received, total):
        if received == total:
            target.write_bytes(b"other user file")

    with pytest.raises(RuntimeOperationError) as error:
        download(runtime, tmp_path, on_progress=publish_race)
    assert error.value.code == "distribution_transfer"
    assert target.read_bytes() == b"other user file"
    assert not list(tmp_path.glob(".modelito-*.partial"))


@pytest.mark.parametrize("replacement", ["missing", "file", "directory"])
def test_download_preserves_unknown_staging_name_after_link(
    runtime, peer, tmp_path, monkeypatch, replacement,
):
    original_link = os.link
    changed = []

    def link(source, target, **kwargs):
        original_link(source, target, **kwargs)
        partial = Path(source)
        partial.unlink()
        if replacement == "file":
            partial.write_bytes(b"unrelated user data")
        elif replacement == "directory":
            partial.mkdir()
        changed.append(partial)

    monkeypatch.setattr(installation.os, "link", link)
    with pytest.raises(RuntimeOperationError) as failure:
        download(runtime, tmp_path)
    assert failure.value.code == "distribution_changed"
    assert len(changed) == 1
    assert (tmp_path / NAME).read_bytes() == PAYLOAD
    if replacement == "file":
        assert changed[0].read_bytes() == b"unrelated user data"
    elif replacement == "directory":
        assert changed[0].is_dir()
    else:
        assert not changed[0].exists()
    assert len(peer["metadata"]) == len(peer["requests"]) == 1


def test_download_does_not_retry_uncertain_post_link_cleanup(
    runtime, peer, tmp_path, monkeypatch,
):
    original_unlink = Path.unlink
    attempts = []

    def unlink(path, *args, **kwargs):
        if path.parent == tmp_path and path.suffix == ".partial":
            attempts.append(path)
            raise PermissionError("synthetic cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(RuntimeOperationError) as failure:
        download(runtime, tmp_path)
    assert failure.value.code == "distribution_changed"
    assert len(attempts) == 1
    assert attempts[0].read_bytes() == PAYLOAD
    assert (tmp_path / NAME).read_bytes() == PAYLOAD
    assert len(peer["metadata"]) == len(peer["requests"]) == 1


@pytest.mark.parametrize("mutation", ["rewrite", "append"])
def test_download_rejects_same_inode_staging_mutation(runtime, peer, tmp_path, mutation):
    # A full 1 MiB block exceeds the file buffer, so the callback can
    # modify actual previously written bytes without replacing the file.
    payload = b"a" * (1024 * 1024 + 32)
    peer.update(bytes=payload, size=len(payload), digest=hashlib.sha256(payload).hexdigest())
    changed = []

    def tamper(received, total):
        if received == 1024 * 1024:
            partial, = tmp_path.glob(".modelito-*.partial")
            before = partial.stat()
            with partial.open("r+b") as stream:
                if mutation == "rewrite":
                    stream.write(b"wrong")
                else:
                    # Extend past the final expected write.
                    stream.seek(total)
                    stream.write(b"extra")
            after = partial.stat()
            assert (before.st_dev, before.st_ino) == (after.st_dev, after.st_ino)
            changed.append(received)

    with pytest.raises(RuntimeOperationError) as error:
        download(runtime, tmp_path, max_bytes=len(payload), on_progress=tamper)
    assert error.value.code in {"distribution_changed", "distribution_digest"}
    assert changed == [1024 * 1024]
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(os.name == "nt", reason="POSIX ctime identity")
def test_download_rejects_post_readback_rewrite_with_restored_mtime(
    runtime, peer, tmp_path, monkeypatch,
):
    # Change the exact staged inode at the first path stat after verified
    # descriptor readback and close. Preserve size and mtime deliberately.
    original_lstat = Path.lstat
    changed = []

    def lstat(path):
        before = original_lstat(path)
        if (
            path.parent == tmp_path and path.name.startswith(".modelito-")
            and path.suffix == ".partial" and not changed
        ):
            time.sleep(0.02)
            path.write_bytes(b"x" * before.st_size)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            after = original_lstat(path)
            assert installation._file_identity(before)[:4] == installation._file_identity(after)[:4]
            assert before.st_ctime_ns != after.st_ctime_ns
            changed.append(path)
            return after
        return before

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(RuntimeOperationError) as failure:
        download(runtime, tmp_path)
    assert failure.value.code == "distribution_changed"
    assert len(changed) == 1
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("boundary,expected", [
    ("cancel", "cancelled"),
    ("timeout", "timeout"),
    ("both", "cancelled"),
])
def test_download_rechecks_deadline_and_cancellation_before_publication(
    runtime, peer, tmp_path, monkeypatch, boundary, expected,
):
    token = CancellationToken()
    clock = [100.0]
    monkeypatch.setattr(installation.time, "monotonic", lambda: clock[0])
    original_lstat = Path.lstat
    inspected = []

    def lstat(path):
        result = original_lstat(path)
        if (
            path.parent == tmp_path and path.name.startswith(".modelito-")
            and path.suffix == ".partial" and not inspected
        ):
            # First staged-path stat occurs after descriptor readback and close.
            # Advance the clock / cancel during this final filesystem inspection.
            inspected.append(path)
            if boundary in {"cancel", "both"}:
                token.cancel()
            if boundary in {"timeout", "both"}:
                clock[0] = 104.0
        return result

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(RuntimeOperationError) as failure:
        download(runtime, tmp_path, cancellation=token)
    assert failure.value.code == expected
    assert len(inspected) == 1
    assert len(peer["metadata"]) == len(peer["requests"]) == 1
    assert not list(tmp_path.iterdir())


def test_download_callback_error_is_not_fabricated_success(runtime, peer, tmp_path):
    def callback(_received, _total):
        raise RuntimeError("private UI exception")

    with pytest.raises(RuntimeOperationError) as failure:
        download(runtime, tmp_path, on_progress=callback)
    assert failure.value.code == "distribution_transfer"
    assert "private UI exception" not in str(failure.value)
    assert not list(tmp_path.iterdir())


def test_reject_different_plan_and_filename_before_network(runtime, peer, tmp_path):
    from dataclasses import replace

    plan = runtime.plan_installation()
    for changed_plan, target in (
        (replace(plan, endpoint="http://example.invalid:11434"), tmp_path / NAME),
        (plan, tmp_path / "install.sh"),
        (plan, tmp_path / ("Ollama.dmg" if os.name == "nt" else "OllamaSetup.exe")),
        (plan, tmp_path / "nested" / NAME),
    ):
        with pytest.raises((RuntimeOperationError, ValueError)):
            runtime.download_installation_distribution(
                changed_plan, destination=target, release_version=VERSION,
                max_bytes=500, confirmed=True, timeout=3,
            )
    assert peer["metadata"] == peer["requests"] == []


@pytest.mark.parametrize("redirect", [
    "http://release-assets.githubusercontent.com/asset",
    "https://malicious.example.com/asset",
    "https://localhost:443/asset",
    "https://release-assets.githubusercontent.com:444/asset",
    "https://user@release-assets.githubusercontent.com/asset",
    "https://release-assets.githubusercontent.com/asset\n",
])
def test_untrusted_redirect_rejected_before_network(redirect):
    handler = transport._AllowlistedHTTPSRedirect(installation._RELEASE_DOWNLOAD_HOSTS)
    request = Request("https://github.com/ollama/ollama/releases/download/v0.40.18/asset")
    with pytest.raises(ValueError):
        handler.redirect_request(request, None, 302, "Redirect", {}, redirect)


def test_known_https_release_asset_redirect_accepted():
    handler = transport._AllowlistedHTTPSRedirect(installation._RELEASE_DOWNLOAD_HOSTS)
    request = Request("https://github.com/ollama/ollama/releases/download/v0.40.18/asset")
    redirected = handler.redirect_request(
        request, None, 302, "Redirect", {},
        "https://release-assets.githubusercontent.com/asset?signature=encoded",
    )
    assert redirected.full_url == "https://release-assets.githubusercontent.com/asset?signature=encoded"
