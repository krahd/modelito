# Runtime inspection and model preparation candidate

`modelito.runtime.RuntimeManager` separates read-only inspection from an explicit
model warm-up. This unreleased candidate extends the
[download and inventory surface](RUNTIME-DOWNLOADS.md). Published 1.4.9 consumers
retain their established helpers until the verified dependency migration.
Explicit local start/attach and receipt inspection are documented separately in
[RUNTIME-LIFECYCLE.md](RUNTIME-LIFECYCLE.md); they are never implicit in inspection
or model preparation.

## Effective cloud policy and model-origin evidence (candidate)

The additive runtime methods `inspect_cloud_policy(timeout=5.0, cancellation=None)` and `inspect_model_origin(model, timeout=5.0, cancellation=None)` reuse the existing bounded, no-retry native HTTP transport. They explicitly disable proxies and redirects and never launch, warm, download, generate or mutate configuration. The former reads one `GET /api/status`, requiring an actual boolean `cloud.disabled` and preserving the reported optional source; the latter reads one `POST /api/show` with the exact selected model and requires a details object, preserving validated remote-model and remote-host markers both at top level and within details. Both return immutable, endpoint-bound observations. Missing markers remain unknown; unsupported HTTP routes or malformed evidence raise a runtime error, never imply local-only operation. A runtime's report cannot authenticate its process or prove that it cannot access upstream services, or that an installed model store is immutable.

For the same direct observation policy on version and inventory, pass `use_proxies=False` to `inspect()`, `list_models()` or `list_running_models()`. Both the version and optional tags request in `inspect(model=...)` use the selected policy and share the existing total deadline. Defaults retain existing proxy handling. Neither mode follows redirects or retries; invalid non-boolean policy values and invalid explicit cancellation tokens fail before network I/O. This is read-only transport selection, not authentication or a process-ownership grant.

This provides reusable protocol evidence for independently governed consumers such as Local Executor Bridge. The caller owns trusted endpoint/process/model identity, resource ceilings, policy and authorization; a bridge must independently require an approved disabled-policy source, verify its exact enrolled digest before/after inference, and reject remote markers. These APIs do not change existing runtime methods, Client, legacy APIs or dependency pins. The candidate CI includes an upstream-to-consumer regression matrix: both audited public BatLLM repositories run their full non-live suite against their published baseline and the exact built candidate wheel in independent Python 3.12 environments. Baseline and candidate wheels are hashed, the installed candidate is compared byte-for-byte to tracked Python sources and its packaged catalogue, and no consumer requirements file is edited. This is a hosted Linux compatibility gate, not physical Ollama or cross-platform release acceptance. They are a candidate until qualification and release; no bridge dependency upgrade is implied.

## Read-only inspection

```python
from modelito.runtime import RuntimeManager

runtime = RuntimeManager(
    provider="ollama",
    endpoint="http://127.0.0.1:11434",
    application_id="example-application",
)
snapshot = runtime.inspect("selected-model:tag", timeout=5.0)
if snapshot.failure is not None:
    print(snapshot.failure.message, snapshot.failure.action)
else:
    print(snapshot.version, snapshot.model_present)
```

`inspect(model=None, *, timeout=5.0, cancellation=None)` sends one native
`GET /api/version`. When a model is supplied and that response verifies, it
also reads `/api/tags` once at the same endpoint. No executable discovery,
generation, process launch, download, installation or configuration write occurs.
It does not consult or create `state_dir` or ownership receipts.

The immutable `RuntimeInspection` retains provider, endpoint, application ID and
the requested model. These fields describe the target, not authenticated server
identity. Endpoint prefixes are preserved; credentials, query/fragment fields
and invalid explicit ports are rejected by construction.

| Field | Meaning |
| --- | --- |
| `reachable` | `True` when an HTTP response was observed, including a rejected or malformed response; `False` when the transport could not reach the endpoint; `None` when a timeout occurred without response evidence. A later body failure does not erase observed reachability. |
| `verified_runtime` | `True` after a valid HTTP 200 Ollama version object with non-empty string version; `False` for an observed protocol mismatch; otherwise `None`. This is protocol consistency evidence, not server authentication. |
| `version` | The exact verified version string, or `None`. No unsupported version-number format is inferred. |
| `model_present` | `True` or `False` only after valid inventory was obtained for the requested model; otherwise `None`. |
| `installed_model` | The uniquely matching immutable `InstalledModel`, including reported remote-alias metadata, or `None`. Omitted tag and `:latest` are the only inferred name equivalence. |
| `model_ready` | Always `None`: neither inventory presence nor a responding HTTP service establishes model readiness. |
| `installed`, `ownership` | Always `None` and `"unknown"`, respectively. HTTP inspection does not establish executable installation or process ownership. |
| `failure` | An optional immutable `RuntimeFailure(code, message, action, status_code)` with static, content-free diagnostic text. |

Missing or ambiguous inventory is an explicit failure. A known remote alias
remains visible in the inspection result; inspection does not contact its
reported remote host. A failure after version verification preserves that
version evidence while leaving unknown model fields unset. Results are
observations, not cached readiness state.

## Explicit preparation

The application obtains any required consent and selects the model before
calling this operation:

```python
from modelito.runtime import RuntimeOperationError

try:
    prepared = runtime.prepare("selected-model:tag", timeout=120.0)
except RuntimeOperationError as error:
    print(error.code, str(error))
else:
    assert prepared.ready
```

`prepare(model, *, timeout=120.0, cancellation=None)` verifies version and a
unique installed inventory entry before sending one native `/api/generate`
request. Either `remote_model` or `remote_host` metadata prevents that POST.
This is a local-model preparation policy at the selected endpoint; the Ollama
server itself may run on another machine. Missing remote metadata does not
authenticate local model files or rule out concurrent server-side changes.

The request preserves the existing `preload_model` semantics:

```json
{"model": "selected-model:tag", "keep_alive": "30m", "stream": false}
```

There is no prompt or follow-up `ping` generation. The response must identify
the requested model and contain literal `done: true`. Empty or omitted answer
text is valid for loading. The documented older load response may omit
`done_reason`; an explicit reason must be `load` or `stop`. Length limits,
unloading, tool outcomes, unknown reasons, malformed channels or text, and
transport truncation never produce a prepared result.

`PreparedModel` is immutable and contains provider, endpoint, application ID,
original requested model, inventory entry, version, `ready=True` and the
effective `keep_alive="30m"`. It retains no generated text or raw response.
The result records one completed warm-up; it neither reserves the runtime nor
guarantees subsequent inference, exclusive use or continued availability.
Calling `inspect()` afterwards still leaves `model_ready` unknown.

## Deadlines, cancellation and errors

Each operation has one finite positive monotonic deadline shared across all its
requests, parsing and terminal verification. There are no automatic retries,
redirects, alternate endpoints, CLI fallback or implicit model downloads.
Native JSON reads are bounded in size and reject incomplete declared HTTP
bodies before interpreting a valid-looking JSON prefix as success.

Both methods accept the existing `CancellationToken`; another thread can call
`cancel()` to interrupt connection, headers or body reads. An already cancelled
token prevents network work. Cancellation before final verification prevents a
successful result. Client cancellation does not establish whether the server
stopped loading: `RuntimeCancelledError.server_cancellation` remains `unknown`.

Invalid arguments raise `ValueError` before network work. Inspection returns
ordinary operational failures through `snapshot.failure`; cancellation raises
`RuntimeCancelledError`. Preparation raises `RuntimeOperationError` with a
stable `code`, optional `status_code`, and static actionable text. The generic
name is an identity alias of `RuntimeDownloadError`, preserving existing catch
clauses without changing the original hierarchy. Provider error bodies and
malformed payloads are excluded from public exception traces.

## Scope and evidence

`tests/test_runtime_readiness.py` exercises read-only inspection, protocol
verification, prefix/target preservation, missing and remote models, no-prompt
warm-up parity, malformed terminal responses, HTTP framing, shared deadlines,
cancellation and error privacy using fixtures and disposable loopback servers.
The existing download and transport regressions exercise the reused mechanisms.
These checks do not establish native Ollama or GUI acceptance.

Process start/attach/stop, ownership, installation/update, catalogue selection,
and model unload/delete remain separate operations. Existing legacy helpers
are unchanged by this candidate.

Protocol references checked on 4 December 2026:
[Ollama version](https://docs.ollama.com/api-reference/get-version.md),
[native generate](https://docs.ollama.com/api/generate), and the upstream
[load/unload examples](https://github.com/ollama/ollama/blob/main/docs/api.md#load-a-model).

## Running-model inventory

`RuntimeManager.list_running_models(timeout=5.0)` explicitly reads the selected endpoint's [native running-model inventory](https://docs.ollama.com/api/ps). It returns immutable `RunningModel` records with name, reported digest, size, VRAM size, context length, expiry text and remote-alias metadata where present. Missing fields remain unknown, including counters; an empty tuple represents an observed empty inventory. The call shares the existing strict validation, bounded transport and cancellation, and performs no generation or mutation. Malformed entries fail the entire observation. A loaded model is not a reservation, proof of local weights, guarantee of inference readiness, or permission to unload it. Existing inspection and installed inventory semantics are unchanged.

## Explicit model unload

Use a previously inspected installed model digest and explicit application consent to effects on other clients at the same endpoint. `RuntimeManager.unload(model, expected_digest=digest, confirm_shared=True)` rechecks protocol, installed inventory and running inventory within one deadline. Missing or changed digests, known remote aliases and ambiguous running identities are refused. If the target is already absent, no mutation is sent. Otherwise one native [unload request](https://github.com/ollama/ollama/blob/main/docs/api.md#unload-a-model) is issued, and both the explicit terminal acknowledgement and a subsequent running-inventory absence are required. This does not delete model files or terminate Ollama. Timeout, cancellation, malformed acknowledgement or reappearance produce no successful result and no retry; inspect again before any new explicit action. Ollama does not expose an atomic compare-and-unload operation: another client can change or reload the target between observations, and neither inventory nor provenance establishes exclusive use. The result establishes only an observed absence, not a future state guarantee.

## Explicit model deletion

`RuntimeManager.delete(model, expected_digest=digest, confirm_shared=True)`
requires a previously observed installed digest and explicit consent to shared
storage effects. It verifies the endpoint protocol and unique installed target,
refuses a running target or running alias with matching digest, then rechecks
installed identity before one native [DELETE /api/delete](https://docs.ollama.com/api/delete).
No implicit unload, download, service stop, alternate endpoint or retry occurs.
HTTP 200 with an empty body (native server behaviour) or an empty JSON object
must be followed by observed absence of the selected tag in installed inventory.
Other installed tags sharing the digest do not establish continued presence of
the selected tag. Missing or changed targets, malformed replies and failed
verification do not return a success. The immutable `DeletedModel` records
provider, endpoint, application ID, requested name and confirmed digest.
This conservative policy refuses deletion of a running model rather than
silently unloading it. The server has no atomic compare-and-delete; other
clients may change the target between observations. Neither successful deletion
nor inventory absence guarantees reclaimed bytes or future absence.
