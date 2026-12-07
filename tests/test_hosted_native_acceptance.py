"""Release-specific model-store evidence; no runtime or network operations."""
import hashlib
import importlib.util
import os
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
