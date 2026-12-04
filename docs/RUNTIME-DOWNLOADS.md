# Native runtime download candidate

`modelito.runtime.RuntimeManager` is the initial downloads/inventory slice of
the [consolidation plan](IMPLEMENTATION-PLAN-2026-12-03.md). It is unreleased;
ordinary published 1.4.9 consumers retain their existing helpers until the
verified dependency migration. Download and inventory do not install software,
launch processes, warm models, manage ownership or select an inference provider.
Read-only inspection and explicit preparation are documented in
[RUNTIME-READINESS.md](RUNTIME-READINESS.md).

## Explicit endpoint and application identity

```python
from modelito.runtime import RuntimeManager

runtime = RuntimeManager(
    provider="ollama",
    endpoint="http://127.0.0.1:11434",
    application_id="example-application",
)
inventory = runtime.list_models(timeout=5.0)
```

Construction performs no network or filesystem work. The endpoint must be an
explicit HTTP(S) base URL without credentials, query or fragment; path prefixes
are preserved. Provider, endpoint and application identity are read-only.
`state_dir` is reserved for later ownership operations and is not read or
created here. Inventory and downloads use the selected endpoint without local
executable discovery or ambient endpoint fallback. Remote reachable runtimes
therefore do not require a local Ollama binary.

`list_models()` returns a tuple of immutable `InstalledModel` values: reported
name, optional manifest digest/size and optional `remote_model`/`remote_host`.
Unknown values remain `None`. Unsupported remote-host URL components fail
explicitly; the reported host is never used to send another request.

Inventory presence does not authenticate local weights, runtime identity or
inference execution. A remote/cloud alias can be listed by a local Ollama
server. The metadata is retained so an application can enforce its own
informed selection and retention policy rather than assume local execution.

## An explicit download

The caller must obtain any required consent before starting this operation.
Preparing the iterator is lazy; the first iteration sends one native pull.

```python
from modelito.runtime import DownloadCompleted, RuntimeManager

runtime = RuntimeManager(
    endpoint="http://127.0.0.1:11434",
    application_id="example-application",
)
with runtime.download("selected-model:tag", timeout=600.0) as operation:
    for event in operation:
        if isinstance(event, DownloadCompleted):
            verified_inventory_entry = event.installed_model
        else:
            layer = event.layer_digest
            transferred = event.completed_bytes
            expected = event.total_bytes
```

| Event | Meaning |
| --- | --- |
| `DownloadProgress` | A provider status with optional layer digest and byte counts. Missing totals remain unknown; zero is a reported value. Counts refer to that layer and must not be presented as an aggregate model percentage. |
| `DownloadCompleted` | A provider success event followed by a uniquely matching inventory entry from the same endpoint. Only omitted-tag versus `:latest` equivalence is accepted. |

Every event retains a `DownloadIdentity` containing provider, endpoint, original
requested model, application ID and unique operation ID. Concurrent operations
are not stored in a global dictionary keyed only by model name. Layer digests
are not equated with the installed manifest digest.

Success remains provisional until inventory verification and HTTP cleanup
finish. Premature EOF, malformed events, provider errors, inventory mismatch,
redirects and expired deadlines never emit `DownloadCompleted`. No automatic
retry follows an ambiguous side effect. An application can reconcile inventory
and explicitly start a new operation when appropriate.

## Deadline, cancellation and closure

The finite positive timeout covers connection, headers, partial-line reads,
consumer pauses, terminal parsing and inventory verification, starting on first
iteration. A stalled stream does not need to produce another event before the
deadline interrupts it. Use the context manager or call `close()` on early exit.

`operation.cancel()` can interrupt a blocked read from another thread. A
caller can alternatively pass a shared `CancellationToken` to `download()` or
`list_models()`. Cancellation is implemented by transport callbacks rather than
an additional polling thread. `close()` also requests cancellation and safely
retires an executing iterator without concurrently closing its generator.

Client cancellation does not prove that the server stopped downloading.
`RuntimeCancelledError.server_cancellation` is `unknown`. Cancellation before
verification prevents success; cancelling after an accepted terminal result
does not revoke that result. System DNS itself has no cancellation API: the
caller stops waiting, and a resolver may finish later without sending a request.

`RuntimeDownloadError` supplies a stable `code`, operation identity when
available and an HTTP status when relevant. Public error traces suppress raw
provider messages and malformed payload causes. Configuration errors fail
before network work. Closing a client operation does not delete or unload a
model or terminate the serving process.

## BatLLM pairing and verification

The paired BatLLM candidate owns confirmation, endpoint selection, presentation
and cancellation UI. It keeps the confirmed endpoint fixed while a worker
starts, rejects remote aliases before claiming local download success, and
retires stale queued callbacks. Its legacy published-package path remains
until release activation; this candidate alone does not close default A4 or
complete the removal of duplicated management code.

Fixtures in `tests/test_runtime_download.py` and
`tests/test_http_deadline_control.py` cover active cancellation, partial stalls,
endpoint and identity isolation, remote runtimes without a local binary,
terminal verification, malformed protocol and error privacy. CI includes the
new transport cases on Windows. Full results are recorded in
[STATUS.md](../STATUS.md). These are loopback checks, not an actual model
download or native GUI acceptance.

Protocol references checked on 4 December 2026:
[Ollama pull](https://docs.ollama.com/api/pull) and
[Ollama inventory](https://docs.ollama.com/api/tags).
