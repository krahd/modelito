# Local runtime lifecycle candidate

This unreleased addition to `modelito.runtime.RuntimeManager` separates explicit
local process work from [HTTP inspection and preparation](RUNTIME-READINESS.md).
Published 1.4.9 and existing service helpers keep their established behaviour.
No public dependency pin changes as part of this candidate.

## Scope and capabilities

The candidate can attach to a verified local Ollama endpoint or launch one
installed executable, record its process provenance, and inspect that receipt.
It does not install or update software, download or warm a model, select an
inference provider, save application preferences, unload a model or delete it.

**An ownership receipt does not establish exclusive use.** This candidate has no
observable exclusive shutdown authority. Its `stop()` method never signals an
established process, including a process with a fully matching receipt. It
reports why the service was preserved or, when both process and endpoint
evidence permit it, that the recorded process is already stopped.

The unreleased source now dispatches the same explicit `RuntimeManager.start()`,
`inspect_ownership()`, `inspect_lifecycle()` and conservative `stop()` APIs to
native Windows private-handle operations when running on Windows. The backend
requires a verified owner-only protected NTFS ACL and rejects unsafe, unknown
or unopenable roots without falling back to POSIX mode bits or ordinary
path-based receipt mutation. Start remains opt-in, never installs Ollama
and launches at most one newly verified direct child. Stop never signals an
established process, on Windows or POSIX. This is a source candidate, not the
published package, an end-user first-run installation or general shutdown
authority. Ordinary HTTP inspection, downloads and preparation remain
available independently of process ownership.

An internal Windows start-composition candidate exercises the same start path
with a held NTFS root, native participating lock, bounded receipt read and
exclusive publication. It uses the existing total budget for lock contention,
never retries other native failures, and retires only an acknowledged exact
publication from the current failed invocation after verified child cleanup.
Unknown publication is preserved. Under the held start lock, a dead receipt
for the same application may be retired only after a second process-absence
check, exact bytes/object identity comparison, and explicit namespace absence.
Foreign, live, reused or uncertain receipts block launch. If retirement succeeds
but a later launch fails, the dead receipt is not recreated. Native filesystem
tests use synthetic process identities and a loopback response, not a real
Ollama child. The previously internal Windows implementation is now selected by the
explicit public RuntimeManager methods in the unreleased source. Real
Windows Ollama, restart, foreign-owner preservation and cancellation
acceptance on isolated hosted Windows x64 exist through PRs #77–79; the
same paths are exercised through the public methods by this candidate's
gated native runner. End-user GUI, installer/update, general descendant
termination and public-release acceptance remain separate.

A separate internal Windows observation candidate opens the existing root with
read-only directory access, never initialises state or acquires a lock, and
uses the same ownership, direct lifecycle inspection and conservative stop
assessment paths. Only a native missing-name observation is treated as absence;
unsafe or unknown state remains a failure. Stop assessment never signals a
process or retires a receipt. Read-only Windows inspection is now routed through the native handle,
without creating a root, lock or receipt. Unsupported permissions,
foreign owners and uncertain evidence continue to fail conservatively.

A native process-evidence test candidate additionally exercises the shared detached
launcher and real Windows process/listener identity against a disposable Python
HTTP server. It verifies conservative stop and direct-child cleanup without
claiming Ollama launch, model, installation or application acceptance. A follow-up
extends the native process fixture to verify an exited child's stale receipt,
foreign-application refusal, and a new verified child under the same application
identity. The concurrent restart fixture additionally requires exactly one new
child and a second attached result under the native sentinel, followed by foreign
attachment without installation lookup, launch or receipt transfer. This evidence
remains distinct from actual Ollama acceptance.

## Explicit construction

```python
from pathlib import Path

from modelito.runtime import RuntimeManager

runtime = RuntimeManager(
    provider="ollama",
    endpoint="http://localhost:11434",
    application_id="example-application",
    state_dir=Path("/absolute/private/application/runtime-state"),
)

result = runtime.start(timeout=30.0, cleanup_timeout=3.0)
if result.disposition in {"started", "attached"}:
    # The runtime protocol is verified. No model has been warmed.
    inspection = result.inspection
else:
    failure = result.failure
    cleanup = result.cleanup
```

The caller supplies a stable application identity and an explicit absolute
state directory. Lifecycle application identities must be valid UTF-8 without
NUL, at most 1024 bytes. Construction performs no I/O. `start()` may create that
directory and an endpoint lock even when it ultimately attaches to a service.
Existing directory/file permissions are checked rather than silently changed.

Only an HTTP origin whose host is a numeric loopback address or literal
`localhost` is accepted for lifecycle methods. TLS, remote hosts, arbitrary
hostnames, wildcard binds and URL path prefixes are refused before process work.
General `runtime.inspect()` remains the interface for read-only remote endpoint
inspection.

`localhost` resolution is bounded, and every usable address must be loopback.
Those checked addresses are frozen for lifecycle HTTP requests. The original
HTTP host is preserved, redirects and ambient proxies are disabled, and the
child must own the listening socket at the actual address that answered its
version request. A response from another listener cannot verify the child.
The child is still responsible for its own bind; its observed socket is checked
before a successful start result.

HTTP port semantics are exact: `http://localhost` and explicit `:80` both mean
port 80. The derived `OLLAMA_HOST` makes that same port explicit; it never
substitutes Ollama's absent-port default of 11434. Normal `:11434` endpoints
remain unchanged. IPv6 bind targets retain brackets. A bind permission failure
does not cause an attempt on another port.

## Start and attach

`start(*, timeout=30.0, cancellation=None, cleanup_timeout=3.0)` returns a frozen
`RuntimeStartResult`:

| Disposition | Evidence and effect |
| --- | --- |
| `started` | One new child passed protocol, process and exact listener checks; its private receipt was committed. |
| `attached` | An existing endpoint passed the protocol check. No binary lookup, launch, replacement receipt or ownership transfer occurs. |
| `failed` | The requested operation did not complete. `failure` is a structured, content-free explanation; `cleanup` reports the new-child outcome. |
| `cancelled` | Cancellation was observed. The same explicit cleanup report remains available. |

Each result carries provider, canonical endpoint, application identity,
operation ID, optional protocol inspection and ownership evidence. Attachment, combined lifecycle inspection and stop assessment compare
recorded listener evidence against the actual responding address, not merely
another checked loopback address. If a successful protocol observation has no
unique responding peer, its listener match remains unknown and the process
listener is not queried. Standalone ownership inspection still checks the
resolved target addresses without claiming to identify a protocol peer. A successful
start is an observation of runtime availability, not model readiness,
authentication, a service reservation or shutdown permission.

Launch requires a specific transport observation: **every checked address
refused the connection**. DNS errors, mixed connection failures, timeouts,
malformed version responses, HTTP errors and unidentified listeners do not
authorise a launch. A live or uncertain recorded process also prevents another
launch when the endpoint is unavailable.

The candidate uses the same read-only `RuntimeManager.inspect_installation()`
[discovery](RUNTIME-INSTALLATION.md) as explicit setup. Missing, unknown and
unsupported installation evidence prevent launch; no legacy resolver fallback
or implicit CLI version probe is used. Candidate discovery is not signature or
version verification. The same private detached-spawn
mechanism serves the legacy and candidate paths. The candidate launches exactly
`ollama serve`, without model arguments, a shell, alternate executables or
implicit installation. Process identity inspection uses optional `psutil`;
there is no new mandatory package dependency. Existing verified services can
be attached to without that optional capability.

One startup budget covers DNS, lock acquisition, protocol checks and readiness
polling. The child is created at most once. Each HTTP probe makes one request
without redirects, proxies or automatic retries; startup polling is an explicit
series of read-only version checks within the same budget.

### Cleanup after unsuccessful creation

Only the new, unpublished child of this invocation is eligible for cleanup.
Its captured PID, creation time, executable and command must still match.
Failure cleanup does not discover processes, consult a stale receipt for
signalling, kill a process group or stop an existing service.

`cleanup_timeout` is a separate finite budget, necessary when the startup
deadline has already expired. It covers graceful termination, a remaining-budget
escalation against the same verified child, and bounded waiting. Cleanup returns
`not_needed`, `stopped` or `unknown`; lack of inspection or signalling
permission remains `unknown`. Cancellation does not interrupt this bounded
cleanup and leave its outcome unreported. A failed-start ownership record may
contain captured child provenance without a persisted receipt; inspect again
before another operation.
Receipt or descriptor-release failure may leave a stale receipt after verified
child cleanup; that record cannot authorise shutdown. Release failures never
skip cleanup or replace an already established primary failure or cancellation.

OS process creation and filesystem/process-inspection system calls cannot in
general be pre-empted by a Python timeout. Deadlines bound the transport, DNS
wait, coordination and explicit wait loops, with checks around local calls.
Native platform behaviour remains an acceptance gate; Python's
[subprocess documentation](https://docs.python.org/3/library/subprocess.html)
describes the corresponding process-creation limitation.

## Receipt inspection and conservative stop

`inspect_lifecycle(*, timeout=5.0, cancellation=None)` is the read-only startup
decision interface. Its frozen `RuntimeLifecycleInspection` contains provider,
endpoint and application identity, plus separate `inspection: RuntimeInspection`
and `ownership: RuntimeOwnership` observations. The protocol probe uses checked,
frozen loopback addresses directly, bypassing ambient proxies and redirects.
A proxy response therefore cannot make an unavailable local service appear
already running. General `inspect()` retains its existing HTTP proxy behaviour.

One deadline covers direct protocol and provenance inspection. This method
does not create files, take locks, look up a binary, launch a process or warm a
model. A valid direct protocol observation remains visible when private-state
inspection is unsupported or fails; protocol failures stay in
`inspection.failure`, and receipt/private-state failures stay in
`ownership.failure`. Target preflight failures produce unknown observations
with actionable failure evidence. Cancellation raises `RuntimeCancelledError`.
Callers can preserve their policy of leaving an already running service alone
without calling `start()` or treating `stop()` as an inspection method.

`inspect_ownership(*, timeout=5.0, cancellation=None)` does not create files,
send HTTP requests, start a process or signal one. It returns
`RuntimeOwnership` with:

- `receipt_status`: `absent`, `invalid`, `foreign`, `stale`, `matched` or
  `unknown`;
- optional immutable `RuntimeReceipt`;
- `process_running` and `listener_matches`, each unknown when not established;
- optional structured `failure`;
- `shutdown_authority="unknown"`, regardless of receipt match.

Schema 1 receipts bind provider, canonical endpoint, application identity,
operation ID, PID, process creation time, actual executable and exact command.
A foreign receipt identifies another participating application; it is not
rewritten on attach. Missing, malformed, mismatched and stale receipts never
authorise a signal. Read-only inspection treats the receipt as a snapshot,
not a lock or service reservation.

Receipts are endpoint-keyed within the explicit state directory. Participants
using that same directory coordinate creation through an OS advisory lock.
Files are opened without following symlinks; private ownership, permissions,
regular-file type and link count are checked. Receipt replacement is atomic,
uses a unique private temporary file, and verifies the directory identity.
Failed POSIX publication only attempts temporary cleanup after exclusive creation,
while the descriptor remains held and the observed private name matches its
identity. A collision or changed name is preserved; this does not exclude
same-user nonparticipants racing namespace operations. The complete record
must satisfy the reader's schema and 64 KiB bound before
publication, so a successful start cannot publish an unreadable receipt.
Locks retain their inode after release. Separate state directories do not
coordinate with each other; process/socket validation still prevents a losing
launch from claiming another service. None of these mechanisms discovers every
external client or establishes exclusive use.

`stop(*, timeout=5.0, cancellation=None)` returns `RuntimeStopResult`:

| Disposition | Meaning |
| --- | --- |
| `already_stopped` | The valid recorded process is gone and all checked endpoint addresses refuse connections. No signal was sent. |
| `external_left_running` | A verified endpoint is outside the matching application/process provenance and was preserved. |
| `ownership_unknown` | Exclusive shutdown authority cannot be established. The service was preserved. |
| `failed` or `cancelled` | Assessment did not complete; inspect the structured failure and available evidence. |

There is deliberately no `stopped` disposition in this candidate's public
stop result because it has no established-service signal path. Callers must not
translate `external_left_running` or `ownership_unknown` into a successful
shutdown. There is no force flag or caller assertion that upgrades unknown use
into exclusivity.

## Errors and validation evidence

Invalid timeout, cancellation token or state-directory arguments raise
`ValueError` before work. Start/stop operational failures and cancellation use
their structured results so cleanup evidence remains visible.
`inspect_ownership()` preserves the existing read-only cancellation exception,
`RuntimeCancelledError`. Failure messages do not expose raw receipts, native
response text or operating-system exception strings.

Focused tests use synthetic process identities and real disposable loopback
HTTP endpoints. They cover provenance/PID reuse, foreign owners, endpoint
separation, simultaneous starts, locked cancellation, private-file failures,
receipt-directory replacement, DNS freezing and refusal mixtures, hostile
proxies, wrong listeners, stalled version responses, deadline/cancellation
cleanup and unchanged legacy launch mechanics. They do not establish success
with a native Ollama executable or an installer on any operating system.

```bash
python -m pytest -q tests/test_runtime_lifecycle.py tests/test_runtime_lifecycle_transport.py tests/test_runtime_lifecycle_inspection.py
```

