"""Read-only local-host resource evidence, not a model compatibility guarantee."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import platform
import shutil
from typing import Literal


ResourceStatus = Literal["unknown", "not_needed", "below_estimate", "insufficient", "no_shortfall_observed"]


def _bytes(value: int | None) -> None:
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("byte counts must be non-negative integers or None")


@dataclass(frozen=True)
class ModelVariant:
    """A named variant; catalogue sizes are rounded observations, not requirements."""

    name: str
    artifact_size_estimate: int | None = None
    source_url: str | None = None
    observed_on: str | None = None
    digest_prefix: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("a model name is required")
        _bytes(self.artifact_size_estimate)
        if self.artifact_size_estimate == 0:
            raise ValueError("artifact size estimate must be positive")
        if self.artifact_size_estimate is not None and not (self.source_url and self.observed_on):
            raise ValueError("size estimates require dated source evidence")


def portable_model_variants() -> tuple[ModelVariant, ...]:
    """Small illustrative Ollama variants, not a quality ranking or complete catalogue."""
    smol = "https://ollama.com/library/smollm2/tags"
    qwen = "https://registry.ollama.com/library/qwen3/tags"
    date = "2026-12-04"
    return (
        ModelVariant("smollm2:360m-instruct-q4_K_M", 271_000_000, smol, date, "4ca41655e80e"),
        ModelVariant("qwen3:0.6b-q4_K_M", 523_000_000, qwen, date, "7df6b6e09427"),
        ModelVariant("smollm2:1.7b-instruct-q4_K_M", 1_100_000_000, smol, date, "8ea75f835db9"),
        ModelVariant("qwen3:1.7b-q4_K_M", 1_400_000_000, qwen, date, "8f68893c685c"),
    )


@dataclass(frozen=True)
class ResourceSnapshot:
    """Local process-visible observations; disk is only for an explicit store path."""

    system: str
    architecture: str
    available_memory_bytes: int | None = None
    total_memory_bytes: int | None = None
    disk_free_bytes: int | None = None
    memory_source: str | None = None
    model_store_path: str | None = None

    def __post_init__(self) -> None:
        for value in (self.available_memory_bytes, self.total_memory_bytes, self.disk_free_bytes):
            _bytes(value)
        if self.available_memory_bytes is not None and self.total_memory_bytes is not None:
            if self.available_memory_bytes > self.total_memory_bytes:
                raise ValueError("available memory exceeds total memory")
        if self.disk_free_bytes is not None and not self.model_store_path:
            raise ValueError("disk evidence requires an explicit store path")


def probe_local_resources(*, model_store: str | Path | None = None) -> ResourceSnapshot:
    """Read host memory and an existing absolute model-store directory, if supplied.

    The caller must establish that the path is the serving runtime's actual store.
    No home-directory guess, directory creation, process launch or network request.
    Without optional psutil or accessible measurements, memory remains unknown.
    """
    available = total = free = None
    memory_source = store = None
    try:
        import psutil  # type: ignore[import-untyped]
    except (ImportError, OSError, RuntimeError):
        pass
    else:
        try:
            memory = psutil.virtual_memory()
            _bytes(memory.available)
            _bytes(memory.total)
            if (
                memory.available is not None
                and memory.total is not None
                and memory.available <= memory.total
            ):
                available, total = memory.available, memory.total
                memory_source = "psutil.virtual_memory"
        except (OSError, RuntimeError, AttributeError, ValueError):
            pass
        except psutil.Error:
            # Optional system observations must not prevent manual selection.
            pass
    if model_store is not None:
        path = Path(model_store)
        if not path.is_absolute():
            raise ValueError("model_store must be an absolute directory path")
        try:
            if path.is_dir():
                store = str(path.resolve(strict=True))
                free = shutil.disk_usage(store).free
                _bytes(free)
        except (OSError, RuntimeError, ValueError):
            free = None
    return ResourceSnapshot(platform.system(), platform.machine(), available, total, free, memory_source, store)


@dataclass(frozen=True)
class ResourceAssessment:
    variant: ModelVariant
    scope: Literal["local_host", "remote_or_unknown"]
    storage_status: ResourceStatus
    memory_status: ResourceStatus
    storage_comparison_bytes: int | None
    memory_comparison_bytes: int | None
    storage_basis: Literal["unknown", "catalogue_estimate", "caller_requirement"]


def assess_variant(
    variant: ModelVariant,
    resources: ResourceSnapshot,
    *,
    scope: Literal["local_host", "remote_or_unknown"],
    download_needed: bool | None = None,
    additional_disk_required_bytes: int | None = None,
    workload_memory_required_bytes: int | None = None,
) -> ResourceAssessment:
    """Compare evidence, never certify a model or initiate an operation.

    Explicit requirements are caller-provided budgets (including relevant overhead).
    A rounded catalogue size is not the missing bytes: shared layers, temporary
    space and partial downloads can change that. It can only flag a possible shortfall.
    Memory is compared only against an explicit workload budget, not model size.
    The caller establishes local host/store scope; a loopback URL alone is insufficient.
    """
    if scope not in ("local_host", "remote_or_unknown"):
        raise ValueError("invalid resource scope")
    if download_needed is not None and type(download_needed) is not bool:
        raise ValueError("download_needed must be bool or None")
    _bytes(additional_disk_required_bytes)
    _bytes(workload_memory_required_bytes)
    if download_needed is False and additional_disk_required_bytes not in (None, 0):
        raise ValueError("no-download and positive additional disk requirement conflict")
    storage: ResourceStatus = "unknown"
    memory: ResourceStatus = "unknown"
    basis: Literal["unknown", "catalogue_estimate", "caller_requirement"] = "unknown"
    disk_comparison = memory_comparison = None
    if scope == "local_host":
        if download_needed is False:
            storage = "not_needed"
        elif download_needed is True and resources.disk_free_bytes is not None:
            if additional_disk_required_bytes is not None:
                disk_comparison = additional_disk_required_bytes
                basis = "caller_requirement"
                storage = "insufficient" if resources.disk_free_bytes < disk_comparison else "no_shortfall_observed"
            elif variant.artifact_size_estimate is not None:
                disk_comparison = variant.artifact_size_estimate
                basis = "catalogue_estimate"
                storage = "below_estimate" if resources.disk_free_bytes < disk_comparison else "no_shortfall_observed"
        if workload_memory_required_bytes is not None and resources.available_memory_bytes is not None:
            memory_comparison = workload_memory_required_bytes
            memory = "insufficient" if resources.available_memory_bytes < memory_comparison else "no_shortfall_observed"
    return ResourceAssessment(variant, scope, storage, memory, disk_comparison, memory_comparison, basis)
