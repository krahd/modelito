# Existing-consumer compatibility audit — 4 December 2026

The tested Modelito candidate preserves Disk Organiser's exercised SDK calls
and matches published Modelito 1.4.9 on the observed error and fallback paths.
The audit also reproduces an existing consumer dispatch defect: its default
`ModelClient("modelito")` resolves the SDK package directly and uses application
heuristics without invoking its Modelito wrapper. Successful explicit-wrapper
tests therefore establish a bounded compatibility result; the default model
integration still has that consumer-owned gap.

This is the Disk Organiser portion of implementation-plan
[unit 6](../IMPLEMENTATION-PLAN-2026-12-03.md). Its dependency pins remain
`modelito==1.4.3`. Its documented default guided workflow is read-only and uses
no AI; the audited model integration belongs to retained experimental legacy
interfaces. See the pinned consumer
[README](https://github.com/krahd/disk_organiser/blob/3ede65a0f392f3c41bccaa0f543143f1e176b199/README.md),
[requirements](https://github.com/krahd/disk_organiser/blob/3ede65a0f392f3c41bccaa0f543143f1e176b199/backend/requirements.txt)
and [model integration documentation](https://github.com/krahd/disk_organiser/blob/3ede65a0f392f3c41bccaa0f543143f1e176b199/docs/MODEL_INTEGRATION.md).

## Exact scope and evidence

| Component | Verified source |
| --- | --- |
| Disk Organiser | Clean checkout `3ede65a0f392f3c41bccaa0f543143f1e176b199` |
| Consumer-pinned baseline | Isolated installed Modelito 1.4.3 wheel; all 31 package Python files matched the downloaded wheel |
| Current published baseline | Isolated installed Modelito 1.4.9 wheel |
| Candidate SDK | Published readiness revision [`4024a08a084eee990314ac52a21a99e513b9d430`](https://github.com/krahd/modelito/commit/4024a08a084eee990314ac52a21a99e513b9d430); package metadata remains 1.4.9, with unreleased native typed inference and runtime additions |
| Local test platform | Linux, Python 3.12.16 |

The downloaded 1.4.3 wheel SHA-256 is
`1ff5f9ac7079d36ecaff36109ea0926e66a164d6c1067657d641e681742db0ca`.
The audit command records SDK source fingerprints, actual import paths, the
consumer revision and source-file hashes, and checks them again after testing.

The [repeatable audit command](../../scripts/check_disk_organiser_compatibility.py)
imports the actual consumer functions and selected SDK. It contains no copied
consumer implementation. It runs the consumer's existing seven focused tests
and twenty additional SDK integration cases. The original tests use disposable
fixture files. The additional cases pass synthetic path strings only and
redirect network operations to a test-owned loopback server at the socket/DNS
boundary. Native subprocess execution is blocked. The consumer checkout stays
unchanged, and bytecode/cache writes are disabled.

| SDK/environment | Existing consumer tests | Actual SDK integration cases | Total |
| --- | ---: | ---: | ---: |
| Published 1.4.3 | 7 passed | 20 passed | **27 passed** |
| Published 1.4.9 | 7 passed | 20 passed | **27 passed** |
| Candidate, extras environment | 7 passed | 20 passed | **27 passed** |
| Candidate, core/dev environment | 7 passed | 20 passed | **27 passed** |

There were no skips. The extras runs exercised the consumer's optional
secondary HTTP fallback through actual `requests` and loopback HTTP. The core
run lacked `requests` and verified the consumer's existing heuristic fallback
for that dependency condition. Each report identifies which path ran.

Baseline assertions record the older package's observed shortcomings as well
as compatible calls. Passing the 1.4.3 characterisation does not certify its
response provenance or native operation.

## Reproduction

Use a clean Disk Organiser checkout at the revision above and a Python
environment with pytest. From the Modelito checkout:

```bash
python scripts/check_disk_organiser_compatibility.py \
  --consumer-checkout /path/to/disk-organiser \
  --expected-sdk-version 1.4.9
```

The default SDK path is the Modelito checkout containing the script. To test
an isolated installed wheel, provide its package parent directory explicitly:

```bash
python scripts/check_disk_organiser_compatibility.py \
  --consumer-checkout /path/to/disk-organiser \
  --sdk-path /path/to/isolated-modelito-1.4.3 \
  --expected-sdk-version 1.4.3 \
  --output-json /path/to/audit-output.json
```

The command rejects another consumer revision, consumer changes or untracked files, an
unexpected SDK import/version, and report or temporary paths inside the
consumer checkout. It runs pytest in a separate process with explicit import
paths and disposable test storage. External pytest configuration and plugins
are disabled, and success requires all 27 cases without skips. Network and
process guard violations are retained and checked at fixture teardown even
if application fallback catches the original exception. The report includes the source identity,
test counts, secondary-fallback coverage and five observed failure outcomes.
`requests` remains optional; install it in the audit environment when verifying
the secondary HTTP path. These audit dependencies do not change Modelito's
runtime requirements.

## Actual consumer behaviour

### SDK calls and JSON planning

The pinned
[wrapper](https://github.com/krahd/disk_organiser/blob/3ede65a0f392f3c41bccaa0f543143f1e176b199/backend/model_wrappers/modelito.py)
constructs `Client(provider=..., model=...)`, supplies real `Message` objects
with system and user roles, and consumes the string returned by `summarize`.
It does not select the new typed API. Direct wrapper calls and the explicit
`ModelClient("backend.model_wrappers.modelito")` path both parsed the same
valid action arrays, fenced JSON, and `actions`/`suggestions` objects across
all three SDK versions. Request roles/order and supplied text were preserved.
Planning and refinement used the actual consumer prompt construction and
parsing functions.

The audit also verifies the two original positional `Response(text, raw)`
arguments across versions. Published 1.4.9 and the candidate preserve the six
positional fields in order: text, raw, model, finish reason, input tokens,
output tokens. Actual `Client.chat` returns a Response on those two versions;
1.4.3 has no `Client.chat`, and this consumer uses `summarize` instead.

### Default dispatch gap, reproduced on every SDK

The consumer's
[provider loader](https://github.com/krahd/disk_organiser/blob/3ede65a0f392f3c41bccaa0f543143f1e176b199/backend/model_client.py)
tries a direct module import before the bundled wrapper namespace. With
`provider_name="modelito"`, importing the installed SDK succeeds. That module
has none of the consumer's planning/refinement methods, so `ModelClient` uses
its own heuristics and sends no model request. This happened with actual
1.4.3, 1.4.9 and candidate imports. The existing seven consumer tests alone
did not demonstrate a working default SDK path.

The explicit wrapper path in the audit exercises real integration while
keeping this default-path finding visible. Correcting provider resolution
belongs to a separate Disk Organiser change.

### Error semantics and retained fallback policy

| Fixture | Actual pinned 1.4.3 | Published 1.4.9 and candidate |
| --- | --- | --- |
| Native request stream control | `stream` omitted | Explicit `stream: false` |
| Provider error object, HTTP 400, or disconnected response | Legacy provider fallback echoes the prompt; the consumer extracts its compact context array and returns entries without `action_type` | Wrapper raises the corresponding provider/connection error |
| Incomplete native response or mismatched model | JSON answer is accepted | Wrapper raises `ModelitoBadResponseError` |
| Non-JSON text, empty action array, or missing action-list field | Wrapper raises; explicit ModelClient uses its existing heuristic/refinement fallback | Same observed consumer behaviour |

The strict error difference already exists in published 1.4.9. The candidate
does not introduce it. In the explicit `ModelClient` path, exceptions from
1.4.9 and the candidate continue into the application's existing fallback
policy. The refinement fixture preserves its existing removal of proposed
`delete_stale` actions when asked to delete nothing, without changing the
input action list.

The duplicate-planning wrapper already supports an additional application
fallback: after SDK failure, a configured `MODELITO_URL` can receive duplicate
data through `requests`. Otherwise it returns deterministic duplicate-move
proposals. That configured HTTP destination may be external; the audit used
loopback exclusively. This retained consumer behaviour is separate from the
new Modelito typed-provider contract and adds no new hosted capability.

The 1.4.3 successful-response fixtures deliberately supplied one JSON object.
Its omitted stream control is recorded; these fixtures do not establish
successful native Ollama use with that request.

## Legacy administration surface

The audit obtains call names from the pinned
[backend/app.py](https://github.com/krahd/disk_organiser/blob/3ede65a0f392f3c41bccaa0f543143f1e176b199/backend/app.py)
and binds the exact positional/keyword call shapes to the actual SDK functions
using `inspect.signature`. All twelve remain callable across the three SDKs:

| Consumer purpose | SDK functions |
| --- | --- |
| Status and inventory | `ollama_installed`, `server_is_up`, `ensure_ollama_running_verbose`, `list_local_models`, `running_model_names`, `list_model_lifecycle_states` |
| Installation and service control | `install_ollama`, `start_ollama`, `stop_ollama`, `serve_model` |
| Explicit model mutation | `download_model`, `delete_model` |

Mutation helpers were not executed. Signature compatibility establishes the
call boundary only. The consumer also retains an endpoint-selection gap:
several administration calls omit configured host/port arguments, while
`running_model_names` receives a host transformed by a helper that discards
the configured port. This static finding predates the candidate; the audit
does not certify consistent administration targets.

## Acceptance limits

This stage verifies selected actual consumer functions, request/response
contracts and public helper call shapes. Native Ollama inference, model
quality, installations, downloads, deletion, service ownership, the complete
Flask backend, UI workflows and filesystem execution were not exercised.
The default dispatch defect and legacy administration targeting remain
consumer-owned gaps. Disk Organiser's guided safety hold and release gates
remain governed by its own canonical documentation. Dependency pins and
consumer source were preserved.
