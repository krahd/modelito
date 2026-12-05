# BatLLM–Modelito consolidation: adversarial audit

Date: 5 December 2026. This is an assessment of the pinned source below, not a
release sign-off. The implementation registers remain [Modelito #27](https://github.com/krahd/modelito/issues/27)
and [BatLLM #75](https://github.com/krahd/BatLLM/issues/75).

## Verdict

The work provides substantial tested, opt-in infrastructure and consumer
integration. It has not completed the agreed consolidation: ordinary BatLLM
still selects the published compatibility paths, the default stalled-download
defect A4 remains, replaced implementations have not been removed, and native
first-run/release acceptance is incomplete. Existing documentation acknowledges
most of these boundaries; implementation and green CI must not be reported as
ordinary-user delivery.

This audit confirmed **three new P2 defect classes**, plus **one inherited P2
installer-test cleanup defect**. P2 here means a bounded correctness problem to
repair before the affected candidate or validation gate is relied upon. No P1
finding was established in the reviewed scope. This is not a claim that all
defects or authority risks have been excluded.

The audit also found contradictory capability/status documentation. Those
contradictions are suitable for bounded documentation repair; source defects
remain open until separately implemented and regression-tested.

## Pinned scope and authority

| Object | Audited revision | Scope |
| --- | --- | --- |
| Modelito canonical main | [`aea074dbefefaaa9d16ede78f03715b067ab265e`](https://github.com/krahd/modelito/tree/aea074dbefefaaa9d16ede78f03715b067ab265e) | Through merged PR #63; tree `5d1decf2116fe1154b1a0e102812b99c90a48852` |
| BatLLM canonical main | [`edcf9ac7f9f60fd840969f54903ede7c20b779a1`](https://github.com/krahd/BatLLM/tree/edcf9ac7f9f60fd840969f54903ede7c20b779a1) | Through merged PR #93; tree `b03f2b788b5209441921f96b741d66b6c320d0e7` |
| BatLLM PR #94 | [`8727f018cd023ed17ca1158c984fd7253bc7fdc1`](https://github.com/krahd/BatLLM/commit/8727f018cd023ed17ca1158c984fd7253bc7fdc1) | Interpreter-isolation follow-up, including the repaired installer fixture |
| Modelito plan baseline | `3327f0567bf10c1f7f4f3f1480d3310141cf7dce` | Used to distinguish migration changes from inherited behaviour |
| BatLLM plan baseline | `6ec8314017bf94b841c4be1c3d5e3bc2586debd0` | Used for the same distinction, including finding F4 |

The governing contract is the [agreed implementation plan](../IMPLEMENTATION-PLAN-2026-12-03.md),
the two repositories' `AGENTS.md`, the candidate contracts and BatLLM's
[release criteria](https://github.com/krahd/BatLLM/blob/edcf9ac7f9f60fd840969f54903ede7c20b779a1/docs/RELEASE_CRITERIA_1_0.md).
Reviewers separately inspected inference/transport, runtime/ownership,
consumer/UI boundaries and packaging/programme claims. The lead reviewer
independently reran the concrete reproductions. A second reviewer challenged
the interpretation of semantic versus HTTP completion before F1 was accepted.

## Findings

### F1 — P2: streaming paths accept semantic success before verifying HTTP completion

**Locations:** [typed native stream](https://github.com/krahd/modelito/blob/aea074dbefefaaa9d16ede78f03715b067ab265e/modelito/ollama.py#L611-L665)
and [native download](https://github.com/krahd/modelito/blob/aea074dbefefaaa9d16ede78f03715b067ab265e/modelito/runtime.py#L700-L759).

Both readers break immediately after an application-level terminal record.
Closing the response context does not establish that the HTTP body was complete.

| Disposable loopback response | Synchronous typed inference | Typed event stream | Candidate download with a pre-existing matching inventory item |
| --- | --- | --- | --- |
| Valid terminal JSON; declared Content-Length exceeds delivered bytes | Raises `ModelitoProviderError` | Emits `finished`, status `completed`, answer `M` | Emits `DownloadCompleted` |
| Valid terminal JSON; chunked response omits the final zero-length chunk | Raises `ModelitoProviderError` | Emits `finished`, status `completed`, answer `M` | Emits `DownloadCompleted` |
| Valid semantic terminal followed by a provider-error record in a correctly framed body | Rejects the extra JSON record | Emits `finished`, ignoring the error | Emits `DownloadCompleted`, ignoring the error |

Each inference case sends one generation request. Each pull case sends one
`POST /api/pull` and one `GET /api/tags`. The pre-existing inventory entry
satisfies the presence check but cannot establish this transaction's transport
success.

The terminal JSON really is semantically complete. The finding is therefore a
violation of this project's stronger strict-transport contract, not evidence of
missing answer text, absent weights, or corrupted model files. The plan's
response and streaming sections require truncated transports to raise and forbid
a successful final event on truncation. The download contract likewise promises
that premature EOF, malformed events and provider errors cannot produce
completion. A first-terminal-wins design would require a contract change; it
is not the documented behaviour.

**Scope:** opt-in native event streaming and candidate downloads. BatLLM's
current typed inference adapter is synchronous and rejects typed streaming;
its synchronous path rejects these framing fixtures. This finding does not
demonstrate an ordinary gameplay inference failure.

**Smallest repair:** retain the semantic result provisionally; finish and
validate HTTP framing under the existing total deadline; reject contradictory
nonempty trailing records; publish completion afterwards. Apply this to the two
NDJSON readers, not a global rule that drains every deliberately closed response.
Keep cancellation, bounded reads and the one-attempt policy.

**Acceptance:** fixed-length and chunked valid controls; both incomplete-frame
cases; trailing provider error; a post-terminal stall; cancellation before final
acceptance. No successful terminal event may escape on those failures.

### F2 — P2: configuration loading removes invalid download endpoint values before preflight

**Locations:** [`_update_ollama_from_cfg`](https://github.com/krahd/BatLLM/blob/edcf9ac7f9f60fd840969f54903ede7c20b779a1/src/configs/configurator.py#L1041-L1048)
and [`prepare_download`](https://github.com/krahd/BatLLM/blob/edcf9ac7f9f60fd840969f54903ede7c20b779a1/src/configs/configurator.py#L237-L240).

The standalone editor coerces the saved port with `int(value or 11434)` and
separately retains the original endpoint for strict readiness/lifecycle checks.
Download preparation instead validates and freezes the already-coerced pair.

Loading a temporary YAML configuration with a fractional port, such as
`38153.5`, through the actual configuration loader makes `readiness_target()`
reject the value. Remote Models → Pull nevertheless offers endpoint
`http://127.0.0.1:38153`. Confirming it sends a real candidate request to the
test-owned loopback server, verifies inventory and reports completion. Boolean
false, zero and string `"11434"` likewise become an accepted download target.

**Impact:** malformed saved configuration can start an expensive operation at
a normalised destination instead of failing preflight. The confirmation displays
that destination correctly; no hidden post-confirmation redirection or absence
of user consent was demonstrated.

**Smallest repair:** derive the original-versus-current endpoint pair using the
same selection already implemented by readiness, validate it, then freeze that
exact pair into the prepared download. Preserve independent backend selection.

**Acceptance:** exercise Load → Remote Models → Pull for fractional, boolean,
zero and string ports. Assert rejection before confirmation, worker scheduling
or HTTP. Retain valid endpoint/path-prefix and confirmed-target tests.

### F3 — P2: typed inference discards invalid endpoint components before upstream validation

**Location:** [`Client._prepare`](https://github.com/krahd/BatLLM/blob/edcf9ac7f9f60fd840969f54903ede7c20b779a1/src/llm/chat.py#L178-L204).

The adapter calls `urlsplit()` and reconstructs the endpoint before Modelito's
strict validator sees it. Two original inputs rejected by direct typed Modelito
are accepted through the real BatLLM desktop connector:

```text
http://127.0.0.1:/proxy       # explicitly empty embedded port
http://127.0.0.1/pro\nxy     # literal newline in the original URL
```

Both become a request to `/proxy/api/chat`, returning the fixture answer `M`.
The control call to direct Modelito raises before any request. The consumer's
promise to reject unsupported endpoint components therefore does not hold for
the original configuration.

**Smallest repair:** validate the original typed host before parsing can remove
whitespace/control characters, and reject an explicitly empty embedded port
before rebuilding the endpoint. Preserve valid reverse-proxy paths, IPv6 and
the existing separate-port mapping.

**Acceptance:** direct Modelito and both BatLLM inference consumers reject the
same malformed inputs without a request; valid endpoint controls remain usable.
This is distinct from F2's configuration-loader/download path, although both
demonstrate lost validation evidence at an application boundary.

### F4 — P2, inherited: installer-smoke timeout leaves descendant work running after staging cleanup

**Locations:** [`_run_installer_script`](https://github.com/krahd/BatLLM/blob/edcf9ac7f9f60fd840969f54903ede7c20b779a1/src/util/packaging_smoke.py#L174-L187)
and [timeout/temporary-directory handling](https://github.com/krahd/BatLLM/blob/edcf9ac7f9f60fd840969f54903ede7c20b779a1/src/util/packaging_smoke.py#L213-L236).

A synthetic release archive contains a shell that starts a test-owned Python
child. With a 0.5-second timeout, the actual smoke wrapper returns a timeout
after approximately 0.502 seconds and removes its staging directory. The child
remains alive and writes a marker at two seconds confirming that the staging
directory is absent. All fixture children were subsequently reaped with exit 0.
No real installer, pip operation or service was run.

This reproduces at the plan baseline, current main and PR #94. The timeout
helper is identical across them (SHA-256
`3a2f74aa7c884146176664b4fae3f1b494dbde5ec884e9078aae65b494422282`).
It is an inherited validation-harness defect, not a regression introduced by
the consolidation or evidence against PR #94's interpreter-isolation repair.

**Scope:** the opt-in install-level smoke wrapper on Linux. Equivalent native
Windows/macOS behaviour and effects on a real pip installation were not tested.

**Smallest repair:** establish a test-owned process-tree boundary; terminate
and wait under bounded cleanup before deleting staging. Preserve/report state
if cleanup cannot be verified. Never signal unrelated processes by name.
Test timeout with a shell/child fixture, ordinary success and nonzero exit.

### D1 — P3: capability and status documentation contradict implemented source

At the audited revision, `docs/TYPED-CHAT.md` says hosted typed adapters are
unsupported and other registered providers have no typed contract;
`docs/RESPONSES-OUTPUT-CANDIDATE.md` says registration/public Client dispatch remain
future work. In fact `provider_registry.py` registers `openai-responses`, its
provider advertises synchronous typed chat, and the separate Responses Client
contract documents that implemented path.

Modelito's `STATUS.md` also mixes stage-specific historical snapshots with a
blanket claim that hosted typed adapters remain unsupported, marks BatLLM
installation/resource adoption pending after implementation, and describes
Windows capability as absent despite internal ACL/state/process implementation.
The public Windows activation gate is still closed; that is the accurate
remaining distinction. Both repositories' status files contain historical
PR/check prose that obscures the next acceptance gate.

Correct the capability pages and the current snapshot, preserving pending
paid/native acceptance and public release. Retain historical detail in dated
audits, existing PRs and Git history. These documentation repairs must not
describe F1–F4 as repaired.

## Programme assessment against the agreed exits

| Plan units | Implemented evidence | Outstanding completion evidence |
| --- | --- | --- |
| 0/1/2a/2b | Inventories, typed contract, native chat/generate/events and deterministic tests | Native model/server acceptance; F1 repair |
| 5a | Desktop/research typed consumption through explicit constructors | Native application milestone and persistent ordinary-user selection |
| 3/5b | Runtime and consumer candidates for download, readiness, lifecycle, installation evidence and model operations | F1/F2 repairs, native parity, release activation and actual removal of replaced mechanisms; public Windows lifecycle remains disabled |
| 4 | Conservative resource evidence and guidance in both consumer interfaces | Native resource/store and selection acceptance |
| 6 | Consumer compatibility audit and isolated built-package/source verification | Authorised verified public release, exact runtime/Homebrew pin changes, activation and workshop synchronisation |
| 7 | Bundle, launcher and smoke hardening | Complete non-technical installation and native first-run/game/save/analyser/upgrade acceptance; current bundles still require separately installed Python |
| 8 | Explicit Responses adapter and headless hosted research candidate | Paid acceptance, desktop selection and release; required mature-adapter comparison evidence was not found in the reviewed repositories |
| 9 | Existing legacy compatibility preserved; unsupported typed routes fail explicitly | Further provider/recording capabilities remain deferred |

No evidence found for the adapter comparison is not proof that no external
comparison ever occurred. It is a missing acceptance record against the plan.

**Ordinary A4 remains concrete.** BatLLM's
[`_legacy_download_model_progress`](https://github.com/krahd/BatLLM/blob/edcf9ac7f9f60fd840969f54903ede7c20b779a1/src/llm/service.py#L683-L698)
checks elapsed time only after the SDK yields. A stalled read cannot be
interrupted by that check. Candidate total deadlines do not protect ordinary
installations while this is their selected route.

BatLLM still contains direct SDK operations, executable search/spawn,
listener/receipt/termination mechanisms and technical inventory/timeout mapping.
The remote catalogue and several JSON/readiness helpers already delegate
upstream and should not be counted as duplicate implementations. Application
consent, preferences, retries, histories and game policy belong in BatLLM.

The migration is presently additive. Physical production Python lines changed
from 11,910 to 17,475 in Modelito and from 12,356 to 15,096 in BatLLM `src`
(+46.7% and +22.2%). Tests, documentation and root release tools are excluded.
BatLLM `service.py` grew from 779 to 921 lines with no baseline top-level
function removed. These measurements establish remaining maintenance surface,
not poor quality by themselves. They do not justify deleting compatibility
before its verified replacement is available.

An injected typed desktop connector is also replaced by `OllamaConnector()`
when New Game runs. The probe rejects a length-limited answer before restart
and accepts it through legacy after restart. Constructor-only opt-in is the
documented development interface, so this is an activation/acceptance gap rather
than a demonstrated regression in ordinary configured gameplay. Durable typed
selection and diagnostics policy must survive the application lifecycle before
ordinary activation can be signed off.

## Verification and limits

All local executions used clean pinned checkouts, Linux and Python 3.12.16.

| Verification | Result |
| --- | --- |
| Modelito full non-integration suite, development and optional test dependencies | **1,470 passed, 63 skipped**, 10 warnings |
| BatLLM non-live suite against exact Modelito candidate | **744 passed, 4 skipped**, plus **4 core** |
| BatLLM non-live suite against the actual published Modelito 1.4.9 installation | **480 passed, 268 skipped**, plus **4 core** |
| Independent focused inference/transport review | **389 passed**; overlaps the full suite |
| PR #94 launcher and packaging-smoke tests | **60 passed, 2 skipped** |
| Consumer adversarial probes and controls | **8 passed**, reproducing current defects and scoped non-findings |
| SDK protocol probes | Two framing variants, sync/stream controls, three pull variants; independently reproduced |
| Installer descendant probe | Reproduced at three revisions; every fixture child reaped |
| PR #94 remote checks at `8727f018…` | **19 successful checks**, including all three platform candidate jobs |

Passing adversarial probes here means the assertions successfully demonstrate
the audited behaviour. It does not mean the defects have been fixed. Counts
from overlapping suites must not be added as independent coverage.

No real Ollama daemon/model download, paid hosted request, credential use,
native GUI interaction, real installer, Homebrew installation or user Mac
access occurred. Windows native primitive/disposable-child evidence in existing
CI is meaningful but is not real Ollama or native application acceptance.
CI's mock-Ollama smoke name does not change that distinction. Skipped tests
and unavailable platforms remain limits, not passes.

The review found no additional confirmed runtime-authority defect within its
scope. Preservation of shared/unknown services, exact direct-child attribution,
guarded model mutations, explicit consent and closed Windows activation are
intentional safeguards. This does not certify hostile same-user races or every
OS-call cleanup bound. The history-cap probe did not establish a different
subsequent normal request/export; it is not promoted to a migration regression.
Falsey `images` output fields expose a low-priority shape-validation question,
but no lost image content or compliant-server failure was demonstrated; they
are not included among the P2 findings.

## Reproduction and repair tracking

The accompanying [repository-native probes](reproductions/2026-12-05/README.md)
preserve the loopback/temporary-process evidence. They are deliberately separate
from the normal regression suite because their assertions describe the defective
pinned baseline. They must be converted to expected-rejection/cleanup regressions
when the production repairs are made.

The existing implementation registers own disposition. The bounded sequence is:
repair F1–F3 with paired negative controls; correct D1 without changing release
claims; repair inherited F4 before relying on installer-timeout cleanup; complete
native/application acceptance; then perform the separately authorised release,
consumer activation and actual duplicate removal. Independent executable work
may continue while a platform/credential gate is unavailable, but adding further
candidate features does not satisfy those completion exits.
