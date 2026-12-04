from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from modelito.resources import (
    ModelVariant, ResourceSnapshot, assess_variant, portable_model_variants,
    probe_local_resources,
)


def snapshot(free=100, memory=200):
    return ResourceSnapshot("Linux", "x86_64", memory, 400, free, "fixture", "/store")


def variant():
    return ModelVariant("example:tag", 150, "https://example.com", "2026-12-04")


@pytest.mark.parametrize("free,expected", [(0, "below_estimate"), (149, "below_estimate"), (150, "no_shortfall_observed"), (151, "no_shortfall_observed")])
def test_estimate_only_warns(free, expected):
    result = assess_variant(variant(), snapshot(free), scope="local_host", download_needed=True)
    assert result.storage_status == expected
    assert result.storage_basis == "catalogue_estimate"
    assert result.memory_status == "unknown"


def test_explicit_budgets():
    result = assess_variant(variant(), snapshot(), scope="local_host", download_needed=True, additional_disk_required_bytes=101, workload_memory_required_bytes=201)
    assert result.storage_status == result.memory_status == "insufficient"
    assert result.storage_basis == "caller_requirement"
    assert result.storage_comparison_bytes == 101
    assert result.memory_comparison_bytes == 201


def test_remote_does_not_use_local_evidence():
    result = assess_variant(variant(), snapshot(), scope="remote_or_unknown", download_needed=True, additional_disk_required_bytes=500, workload_memory_required_bytes=500)
    assert result.storage_status == result.memory_status == "unknown"
    assert result.storage_comparison_bytes is result.memory_comparison_bytes is None


def test_manual_selection_and_unknown_download_need():
    unknown = ModelVariant("private:custom")
    assert assess_variant(unknown, snapshot(), scope="local_host", download_needed=True).storage_status == "unknown"
    assert assess_variant(variant(), snapshot(), scope="local_host").storage_status == "unknown"
    assert assess_variant(variant(), snapshot(), scope="local_host", download_needed=False).storage_status == "not_needed"


@pytest.mark.parametrize("value", [-1, True, 1.5, "100"])
def test_invalid_counts(value):
    with pytest.raises(ValueError):
        ModelVariant("x", value, "https://example.com", "2026-12-04")
    with pytest.raises(ValueError):
        assess_variant(variant(), snapshot(), scope="local_host", additional_disk_required_bytes=value)


def test_invalid_evidence():
    with pytest.raises(ValueError):
        ModelVariant("x", 1)
    with pytest.raises(ValueError):
        ResourceSnapshot("x", "y", 2, 1)
    with pytest.raises(ValueError):
        ResourceSnapshot("x", "y", disk_free_bytes=100)
    with pytest.raises(ValueError):
        assess_variant(variant(), snapshot(), scope="local_host", download_needed=False, additional_disk_required_bytes=1)


def test_catalogue_is_small_exact_dated_and_unique():
    entries = portable_model_variants()
    assert len(entries) == len({v.name for v in entries}) == 4
    assert all(":" in v.name and v.artifact_size_estimate and v.source_url and v.observed_on and v.digest_prefix for v in entries)


def test_probe_reads_only_explicit_store(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(virtual_memory=lambda: SimpleNamespace(available=3, total=4)))
    paths = []
    def disk_usage(path):
        paths.append(path)
        return SimpleNamespace(free=9)
    monkeypatch.setattr("modelito.resources.shutil.disk_usage", disk_usage)
    assert probe_local_resources().disk_free_bytes is None
    absent = tmp_path / "absent"
    assert probe_local_resources(model_store=absent).disk_free_bytes is None
    assert not absent.exists()
    result = probe_local_resources(model_store=tmp_path)
    assert result.available_memory_bytes == 3 and result.total_memory_bytes == 4
    assert result.disk_free_bytes == 9 and paths == [str(tmp_path.resolve())]
    with pytest.raises(ValueError):
        probe_local_resources(model_store=Path("relative"))


def test_optional_memory_and_disk_errors(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "psutil", None)
    def unavailable(path):
        raise OSError("unavailable")
    monkeypatch.setattr("modelito.resources.shutil.disk_usage", unavailable)
    result = probe_local_resources(model_store=tmp_path)
    assert result.available_memory_bytes is result.total_memory_bytes is result.disk_free_bytes is None


def test_zero_is_evidence_not_unknown():
    result = assess_variant(variant(), snapshot(0, 0), scope="local_host", download_needed=True, additional_disk_required_bytes=0, workload_memory_required_bytes=1)
    assert result.storage_status == "no_shortfall_observed"
    assert result.memory_status == "insufficient"


def test_malformed_memory_is_unknown(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(virtual_memory=lambda: SimpleNamespace(available=None, total=4)))
    result = probe_local_resources()
    assert result.available_memory_bytes is result.total_memory_bytes is None


def test_psutil_specific_access_failure_is_unknown(monkeypatch):
    class ProbeError(Exception):
        pass

    def inaccessible():
        raise ProbeError("permission denied")

    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(Error=ProbeError, virtual_memory=inaccessible))
    result = probe_local_resources()
    assert result.available_memory_bytes is result.total_memory_bytes is None
