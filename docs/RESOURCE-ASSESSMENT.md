# Conservative local resource evidence (unit 4 candidate)

This is a read-only, dependency-light contribution to the onboarding plan in
[Modelito #27](https://github.com/krahd/modelito/issues/27). It does not modify
runtime management, install, select, prepare, download or launch anything.

```python
from modelito.resources import (
    ModelVariant, assess_variant, portable_model_variants, probe_local_resources,
)

# Only pass a store if it is known to be the actual serving runtime's store.
resources = probe_local_resources()
for variant in portable_model_variants():
    assessment = assess_variant(
        variant, resources, scope="local_host", download_needed=True
    )
    print(variant.name, variant.artifact_size_estimate, assessment.storage_status)

# Unlisted/private tags are still available through manual selection.
custom = ModelVariant("my-model:tag")
```

A curated four-variant snapshot uses exact tags, rounded decimal byte estimates,
source URLs, observation date and displayed digest prefixes from the official
[SmolLM2](https://ollama.com/library/smollm2/tags) and
[Qwen3](https://registry.ollama.com/library/qwen3/tags) tag listings reviewed on
4 December 2026. It is not an exhaustive catalogue, a digest pin, or an
instruction-following quality ranking. Tags can change; do not treat cached
metadata as proof of current availability or authenticate downloaded bytes using
the displayed digest prefix.

`probe_local_resources` observes platform/architecture and optional psutil
system memory. Without psutil or a usable reading, memory is unknown. Disk free
space is observed only for an existing absolute directory explicitly identified
by the caller as the model store. Missing/inaccessible paths remain unknown;
no directory is created. Host values can differ from a container's effective
limits, GPU/VRAM availability, service permissions or quotas. They are snapshots,
not reservations. This API does not infer a local serving host from a URL.

`assess_variant` requires the caller to establish the target scope. Remote or
unknown scope never reuses local measurements. Download need must be established
explicitly; inventory aliases alone cannot establish local weights. Unknown
information stays unknown. For a known-needed download, storage below a rounded
catalogue estimate is only a possible shortfall; shared layers, resumable
downloads, temporary space and mutable tags prevent an exact requirement.
Explicit caller-supplied additional storage or workload-memory budgets can
produce an insufficient result; memory is never inferred from model artefact
size. No-shortfall-observed does not mean compatible or ready. Model quality,
context/concurrency, hardware acceleration, backend support, actual runtime
requirements, permission and native setup remain separate checks.

No new mandatory dependencies, public dependency pins, or game policies are
changed. Unit 4 remains pending consumer/UI adoption, verification of an actual
serving store and clean-platform checks; native and release gates are unchanged.
