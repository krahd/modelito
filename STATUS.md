# modelito – Project Status

Last updated: 2026-12-12 15:07

## Project purpose

Modelito is a compact, dependency-light Python library for provider-agnostic
LLM access. It supports hosted and local providers, OpenAI-compatible serving,
streaming and structured responses, embeddings, readiness probes,
token/timeout helpers, Ollama administration, and deterministic/offline-friendly
test fallbacks.

## Current state

**Windows installer-download regression coverage (candidate):** the existing bounded Windows CI job now selects the offline installer-download suite. The synthetic metadata and transfer fixtures select the official Windows asset name on Windows, and the same tests exercise the actual runner filesystem; no real download, interactive installer, signing or release acceptance is implied. Exact-head CI remains required.

**Installer staging cleanup (merged, unreleased, #110):** after exclusive hard-link publication, the temporary pathname is checked against the created file's identity again before removal. Unknown or missing objects and failed removal produce a distribution-change error without retrying uncertain cleanup or deleting the published target. Isolated actual-filesystem probes reproduced the previous unconditional unlink removing unrelated data, and exercised normal removal, replaced/missing names, symlink, directory and permission failure against the revised helper. Four full-download regression cases passed on Linux; all 12 applicable candidate checks passed and all four changed blobs match merged main `7a460d8b`. Separate resumption review included eight isolated filesystem/failure probes. The previous Windows suite did not select the download test file; merged-main CI is pending. The check is not atomic compare-and-unlink and does not eliminate all concurrent namespace races. No installer execution or release change.

**Installer publication boundary (merged, unreleased, #109):** cancellation and the total deadline are rechecked immediately before the exclusive hard-link operation, after final staged-file and directory inspection. Three deterministic offline regression scenarios cover cancellation, timeout and their precedence during inspection. Merged at `d4272f0f`; all 12 merged-main jobs in 48989985441 passed. This is not atomic cancellation once publication starts.

**Installer staging continuity (merged, unreleased, #108):** the POSIX pre-publication check now retains the full verified descriptor identity, including ctime, to reject an intervening same-inode rewrite with restored mtime. Windows retains its existing path/descriptor timestamp policy. An actual local filesystem probe reproduced the old predicate accepting changed bytes and the new predicate rejecting them. The full download-path regression and hosted CI passed; merged at `f4d62373`, with all 12 merged-main jobs in 48984253512 successful. This is not atomic protection against every concurrent namespace or file mutation; OS handoff still requires separate evidence and consent.

**Inventory cancellation validation (unreleased):** `RuntimeManager.list_models` now validates explicit cancellation arguments through the same helper as `inspect` and `list_running_models`, before I/O. Previously false-valued invalid inputs silently became fresh uncancelled tokens. Both proxy policies are covered by new loopback regressions. #106 merged-main CI 48951597695 passed; #107 merged as `80652594` after all 12 applicable PR checks passed, with 30 new regressions; merged-main CI 48966916538 passed. No release or consumer pin changes.

**Bridge runtime evidence candidate (unreleased):** additive `RuntimeManager.inspect_cloud_policy` and `inspect_model_origin` expose effective cloud-policy and top-level/nested remote-marker observations through the existing bounded native HTTP transport with proxies and redirects disabled. These are observations, not authorisation or proof of local-only service. See `docs/RUNTIME-READINESS.md` and the existing consolidation issue #27. The initial exact candidate passed hosted CI and the official SDK comparison; self-hosted integration was skipped. The new CI matrix exercises the exact public BatLLM canonical and teaching checkouts against their existing published baseline wheels and a separately built candidate wheel, using isolated environments and their full non-live tests. Both actual consumer baselines and the exact candidate wheel passed their full non-live suites in #104; merged-main CI 48713190299 passed. The next additive candidate gives the existing read-only `inspect`, `list_models` and `list_running_models` methods an explicit `use_proxies=False` option, preserving defaults and the shared bounded no-redirect transport. Loopback proxy, redirect, cancellation and strict argument regressions are included; exact candidate CI is required. No physical Mac inference or release parity is claimed. No published package, existing API or BatLLM pin has changed. The execution container could not fetch the complete repository, so no full local test result is claimed.

**Bounded native stream (merged, unreleased, #105):** opt-in `OllamaStreamLimits` on the existing strict Ollama stream adds direct bounded transport, exact model/channel and token evidence, bounded thinking inspection and terminal metrics for governed consumers. Existing typed and legacy callers are unchanged. Exact candidate CI and SDK comparison passed (Python 3.12: 1896 passed, 79 skipped; Windows native: 1184 passed, 85 skipped). Merged at a772646f17237db07ee502f3af9db40e2ddfcaf5. Actual consumer compatibility and physical runtime parity remain pending. See `docs/TYPED-CHAT.md` and #27. No dependency or published version change.

**Modelito 1.5.2 is published.** The Responses adapter exposes recognised OpenAI Responses error codes alongside HTTP status. This distinguishes a temporary rate limit, exhausted credits and spending limits while excluding provider message text. Exact model identity failures have a distinct exception. The wheel and sdist match the published SHA-256 digests and PyPI provenance records. The verified wheel digest is `376b5482c7a472f7743773d4d38384af6c1cbdff4732d4055ec21398c295bd09`. Its 58 installed sources and timeout catalogue match tag `v1.5.2` at `814c6ff439f6d040be4119905959f4dc8b8b0c46`. All eight merged-main checks passed. [PyPI](https://pypi.org/project/modelito/1.5.2/) · [Publishing job](https://github.com/krahd/modelito/actions/runs/48186470948/job/147903678861)

Zero self-hosted runners were registered. The candidate and public wheel passed the local release integration on Apple Silicon against the existing Ollama 0.40.16 service using `python -I scripts/check_native_ollama.py --endpoint http://127.0.0.1:11434 --model smollm2:latest --allow-inference --check-legacy`. It exercised typed and legacy inference without installation, downloads or updates.

**Modelito 1.5.1 is published.** Tag `v1.5.1` points to `ecc2f07f9041e6b12cb23b165bfa7ff46e55101d`. All eight merged-main checks passed. The public sdist and wheel matched PyPI’s SHA-256 values, passed twine and contained the exact tracked timeout catalogue. The wheel SHA-256 is `40142f6463ddf93d50f84cc0b8cd997b3e75dde6ca12a9f40e47b901e5fd2ac4`. A fresh uncached index installation passed dependency checks and matched all 57 package sources. The 1.5.0 public wheel omitted the catalogue, causing its timeout estimator to use the built-in fallback. [PyPI](https://pypi.org/project/modelito/1.5.1/) · [Trusted publishing](https://github.com/krahd/modelito/actions/runs/48142137520)

There were zero registered self-hosted runners. Both the release candidate and freshly installed public wheel passed the maintainer fallback on Apple Silicon with existing Ollama 0.40.16 and `smollm2:latest`: `python -I scripts/check_native_ollama.py --endpoint http://127.0.0.1:11434 --model smollm2:latest --allow-inference --check-legacy`. This exercised typed chat, generate, their streams and legacy compatibility. Installer, download and update controls remained disabled.

The hosted Windows standalone archive check now verifies the extracted CLI with the guarded Authenticode helper. A BatLLM consumer run exposed a stale reference in this acceptance script.

**Modelito 1.5.0 is published.** Tag `v1.5.0` points to
`2cbe013a7783c0f6592f0d0561521fd853203e7f`. All eight merged-main
[CI checks](https://github.com/krahd/modelito/actions/runs/47977623187)
and [PyPI trusted publishing](https://github.com/krahd/modelito/actions/runs/47977936076)
passed. Both public distributions matched PyPI's SHA-256 digests and
passed twine. A fresh uncached index install passed `pip check` and an
exact comparison of all 57 Python package sources. The digest-verified
public wheel passed typed chat, streaming, recording and replay using the
private Ollama 0.40.19 runtime. [Public package](https://pypi.org/project/modelito/1.5.0/)

**Native install and upgrade acceptance ([PR #89](https://github.com/krahd/modelito/pull/89)):**
Ollama 0.40.18 and 0.40.19 passed private Apple Silicon installation, app and
CLI signature checks, Gatekeeper assessment, exact installed CLI and server
version checks, and typed inference. The same `qwen3:0.6b` digest remained
present after the upgrade. The native Linux x86_64 private-prefix job passed.
The [hosted native matrix](https://github.com/krahd/modelito/actions/runs/47975818355)
passed on macOS arm64, Linux x86_64 and Windows x64. Windows ran the signed
unattended installer for both releases and observed the exact installed CLI
and preserved digest. User-interactive installation remains open. An
inherited-descriptor mount experiment with a synthetic image failed with `Bad file descriptor` on
macOS. Production macOS automatic handoff still fails closed.

**Native Intel macOS install/upgrade (#92, merged):** the exact hosted Intel
job [147468494079](https://github.com/krahd/modelito/actions/runs/48063820232/job/147468494079)
passed public acquisition and independent revalidation of both official
DMGs (232,758,599 and 233,223,838 bytes; 223 and 224 progress events),
app/CLI signatures, enabled affirmative Gatekeeper, exact CLI/server versions
0.40.18 and 0.40.19, typed inference and unchanged full qwen3:0.6b digest.
All eight applicable PR checks passed. Canonical merge
`e095dc923459ce245f18e2ff6767c56e84df9640` has the exact tested tree.
Post-merge CI remains to verify. The earlier three-platform upgrade evidence
uses the preceding acquisition harness; interactive installation and automatic
macOS handoff remain unverified.

**Windows public acquisition (#93, merged):** the
[native Windows job](https://github.com/krahd/modelito/actions/runs/48065085321/job/147472910624)
verified 1,953,587,080 official bytes, 1,865 progress events, real
cancellation after 1,048,576 bytes and empty partial staging, consent/ceiling/
overwrite refusal, exact pinned SHA-256 and Authenticode. Seven ordinary
PR jobs and all eight [post-merge jobs](https://github.com/krahd/modelito/actions/runs/48065678085)
passed at `03a9ca0e63a7aeacb1f06495aac2d29253d26b82`. This did not
execute the installer.

**Native Linux ARM64 install/upgrade (#94, merged):** native aarch64
[private install/upgrade](https://github.com/krahd/modelito/actions/runs/48106565400/job/147619827808)
passed using 1,704,011,634 / 1,705,316,386 verified official bytes,
1627 / 1628 progress events, exact CLI 0.40.18 / 0.40.19 and identical
inference/store digest
`7df6b6e09427a769808717c0a93cadc4ae99ed4eb8bf5ca557c90846becea435`.
All seven ordinary PR jobs and all eight
[main jobs](https://github.com/krahd/modelito/actions/runs/48121758097)
passed at `7693be3a758a5643960905fa10a6bdb39074716b`.
**Native Linux ARM64 full lifecycle (#95, merged):** the initial
[exact-head native job](https://github.com/krahd/modelito/actions/runs/48134316994/job/147718562662)
passed with 1,704,011,634 verified official bytes, 1,627 acquisition progress
observations, actual cancellation after 1,048,576 bytes and partial cleanup.
The private 0.40.18 runtime verified 58 model pull progress events, typed and
legacy inference, separate reasoning on all four typed paths, preparation,
resource observations, exact store digest, conservative stop, owned-child
cleanup, stale-digest/running-delete refusal, unload and named manifest removal.
Seven ordinary PR jobs passed at the initial 1.5.0-based candidate.
Reconciled with 1.5.1 main and guarded Windows signature harness changes.
The [repeat native job](https://github.com/krahd/modelito/actions/runs/48147813658/job/147766464189)
passed on the exact reconciled tree, including 53 pull progress events;
seven ordinary PR jobs passed, then #95 merged at
`5303faf4a0421e8b49ddd70e1e0e897140bf15cd` with identical tree
`fd4a5c3d61d169e4b37638f62b898b3542128b78`. All eight
[post-merge jobs](https://github.com/krahd/modelito/actions/runs/48148253132)
passed. Server-side cancellation, reclaimed bytes, interactive GUI and
system installation remain unverified.

The Windows discovery regression candidate exercises actual temporary filesystem
locations using public read-only inspection: LOCALAPPDATA, profile fallback,
missing/directory/relative candidates, absolute PATH precedence and absence.
It uses non-executable synthetic bytes and prohibits subprocess creation.
Ordinary native Windows CI is required; this is not interactive installer acceptance.

The install/upgrade acceptance harness now requires a read-only public
installation discovery of the exact installed CLI before same-plan resume.
Windows uses the common per-user installation location without a PATH
injection; private POSIX prefixes use the explicit absolute PATH. Prior
native runs do not establish this strengthened discovery gate. Ordinary
offline regressions are required; no new installer execution is authorised.

The install/upgrade acceptance harness now requires exact verified runtime,
local single-model inventory/digest, private-store manifest and live owned child
observations before and after inference (and after an optional benchmark).
Offline drift regressions and ordinary CI are required; prior native runs
do not prove the strengthened harness. No installer is run by this change.

**Live OpenAI Responses:** the BatLLM macOS desktop used Modelito 1.5.1 and the exact `gpt-4o-mini-2024-07-18` ID for one confirmed live request. The returned `M` moved the bot. The 1.5.2 public wheel passed a native desktop quota-error fixture. [BatLLM verification](https://github.com/krahd/BatLLM/pull/121)

The earlier standalone probe sent one separately approved request to
`gpt-4.1-mini-2025-04-14` with 32 maximum output tokens was attempted. The
OpenAI transport returned `ModelitoProviderError`. The content-free report
does not distinguish HTTP status. That standalone probe did not establish a completed answer. A focused source candidate now records only an
observed numeric HTTP status in the content-free failure report, with offline
transport/runner regressions; #91 merged at `e5c1610f7d6055c8fae7299a05ae2d89a4ffa94d` and all eight post-merge checks passed. No status is
inferred for the earlier attempt, and no additional paid call is authorised.

**Additional provider and recording capabilities:** explicit Anthropic Messages and Gemini
GenerateContent typed text routes and opt-in SQLite recording/replay for
typed responses and completed event streams. Hosted routes have offline
contract coverage. The Apple M1 Max Ollama benchmark observed median
same-prefix answer TTFT of 20.3 ms on 0.40.18 and 11.9 ms on 0.40.19.
oMLX 0.8.4 and MLX-LM 0.32.2 measured 84.8 ms and 30.5 ms respectively
with an identical MLX conversion of the same model family. BaseRT and
vllm-mlx were unavailable on the test machine. Details and scope are in
[local runtimes](docs/LOCAL-RUNTIMES.md).
The maintainer approved publishing 1.5.0 with outstanding acceptance limits
documented.

The [official metadata framing repair](https://github.com/krahd/modelito/actions/runs/47964833334)
passed ordinary main CI after PR #88 merged.

**Staging integrity (#87, merged):** the explicit official distribution download
re-reads its flushed staging file through the held descriptor under the same
deadline, compares both transport and staged SHA-256 to official metadata,
and checks observed publication identity, size and modification time. This
rejects same-inode content changes during transfer without claiming protection
against arbitrary same-user modification after verification. The offline
rewrite/append and final-progress/sync cancellation regressions passed exact-head CI. The cancellation checks prevent an unnecessary terminal read or sync after cancellation and retain cancellation precedence over digest checks. No installer execution,
release or public pin changes. PR #87 merged at `6ba3d49d497dcca330dd92b2e86b12a820140f8e` with all eight applicable PR and main jobs passed. BatLLM #111 subsequently verified actual native Linux acquisition of the 1,648,243,083-byte official asset and exact SHA-256, then paired native desktop/research inference; all 20 PR and 18 main jobs passed. This does not establish native interactive installation or GUI acceptance.

**Installer handoff security (#85, merged):** native local NTFS handles
pin ancestors and the read-only-sharing file across exact digest and
Authenticode. The native Windows file-sharing tests and real official
Authenticode verification passed, with 1,133 tests recorded in the source
checkpoint. Direct volume-GUID and global-device image creation failed on
the hosted Windows runner; the merged implementation instead creates a
suspended child using the explicit DOS application path, then requires exact
OS-reported native image identity before resuming. A rejected or cancelled
child is terminated only through its own creation handle, with exit checked.
No shell, automatic elevation, fallback or retry is introduced. The signed
installer was never executed in CI: only a fixed benign native command
exercised rejection, cleanup and resume. PR #85 merged as
`82130281e23c42e34e4bcc0eb674b987da2476eb` and all eight post-merge
CI checks passed. macOS asynchronous handoff remains disabled because it
cannot bind the later launch to the verified file object; verified download,
manual OS installation and exact CLI resume remain available. Actual
interactive installation/upgrade, clean-machine first run, macOS automatic
handoff and public release remain unverified.

The [agreed consolidation plan](docs/IMPLEMENTATION-PLAN-2026-12-03.md) remains
tracked in [#27](https://github.com/krahd/modelito/issues/27) and dependent
[BatLLM #75](https://github.com/krahd/BatLLM/issues/75). Source implementation through PR #85 is integrated at `82130281e23c42e34e4bcc0eb674b987da2476eb`; all eight main checks passed. Modelito 1.5.0 is available on PyPI. BatLLM's published pin remains 1.4.9.

The [5 December adversarial audit](docs/audits/CONSOLIDATION-2026-12-05.md)
records exact revisions, passing baselines and independently reproduced gaps.
The scoped F1 source repair is merged in [#65](https://github.com/krahd/modelito/pull/65)
at `5c192267943d5242124621a2a23b5498f6f79e8c` (tested head
`21e463bc8049b67e02cbd25de37f6edb864ba421`, identical tree). All seven
applicable PR checks and all eight subsequent main checks passed.
Strict NDJSON stream and pull completion now require bounded HTTP framing
completion before success, including valid lengths, chunk separators and
trailers; malformed framing headers and trailing provider errors are rejected.
The acceptance matrix exercises native generate directly as well as chat,
including close-delimited controls. PR #66 merged at `aa4112e0…` with seven
successful PR and eight main checks. No native Ollama run or publication occurred.

BatLLM [#96](https://github.com/krahd/BatLLM/pull/96) merged the scoped F2/F3
endpoint repairs at `883e75795b8091a0223bc6bcc25529839268add4` (20 PR and
19 main checks passed). [#97](https://github.com/krahd/BatLLM/pull/97)
merged POSIX owned-group installer timeout cleanup at
`4d24ec0bfe0ef695c7ad38244fc99b605d060359` (19 PR and 18 main checks
passed). BatLLM #100 subsequently integrated native Windows installer-smoke Job Object tests; actual installer acceptance and Modelito public Windows lifecycle remain separate. [#98](https://github.com/krahd/BatLLM/pull/98)
merged preservation of explicitly selected typed inference and capture policy
across New Game at `58e27d5688c66507dd4de4b33535212c19f72783` (20 PR
checks passed). The desktop process-only candidate
selector is not ordinary activation. BatLLM #99 paired the repaired upstream source and both real download
confirmation workers at `8947ecf7…`; all 19 PR and 22 main checks passed.
Published pins, native acceptance and release authorisation remain unchanged.

| Surface | Implemented source capability | Remaining boundary |
| --- | --- | --- |
| Typed inference | Strict native Ollama chat/generate and separate answer/reasoning events on the existing Client; opt-in BatLLM desktop/research consumption | Native application acceptance and public activation; opt-in typed recording available in candidate source |
| Runtime management | Endpoint-bound downloads, inventory, explicit preparation, conservative POSIX lifecycle, running inventory and confirmed unload/delete | Native parity, ordinary consumer activation and actual legacy removal; established/shared services remain preserved |
| Installation | Read-only discovery, official plans, exact-release SHA256/size and consent-bound non-overwriting download; Windows signed-installer handoff and exact-version reinspection after a manual macOS or Linux step | Interactive first run and upgrade; automatic macOS handoff blocked on object identity |
| Windows lifecycle | Explicit public RuntimeManager methods now dispatch on Windows to verified NTFS/ACL/receipt/lock native mechanisms; native Ollama candidate acceptance passed PR #80 | Broader native application acceptance and authorised consumer activation pending; no established-service shutdown authority |
| Resource guidance | Read-only memory/disk evidence and conservative exact-tag catalogue guidance, adopted by both BatLLM interfaces | Native resource/store/selection evidence; no compatibility or performance guarantee |
| Hosted typed route | Explicit synchronous `openai-responses` registration, bounded transport and headless BatLLM research consent | Paid/live acceptance, desktop selection and release; legacy `openai` remains Chat Completions; no implicit hosted substitution |
| Package verification | Wheel built from sdist, isolated no-dependency installation, metadata/capability checks and exact installed Python-source comparison; paired candidate CI | Exact public consumer-pin changes |

Windows process activation [Modelito PR #80](https://github.com/krahd/modelito/pull/80)
is merged at `cebbdc75319b856418a02460c4650cd552c9b2c0`. Explicit public
`RuntimeManager.start()`, `inspect_ownership()`, `inspect_lifecycle()` and
conservative non-signalling `stop()` use the already verified Windows NTFS/ACL
state, coordination and receipt mechanisms. Nine applicable PR checks passed,
including the actual Windows Ollama lifecycle, restart and cancellation harness;
the merge tree exactly matches the tested candidate and all eight subsequent
main checks passed. This does not authorise termination of established/shared
services or demonstrate end-user GUI installer acceptance.

Merged hosted-acceptance PR #81 adds
`scripts/check_live_openai_responses.py` and offline contract tests, using the
existing strict `openai-responses` client. Its seven applicable PR and eight
subsequent main checks passed. One real request would require
separately authorised `--allow-paid`, an explicitly supplied model, an
environment credential, a bounded output-token allowance and a new report path.
Its report excludes generated answers, reasoning, raw payloads, credentials and
provider exception text. The approved live attempt is recorded above.

The bounded official-distribution acquisition candidate adds
`RuntimeManager.download_installation_distribution()`: one explicit user
confirmation and maximum byte budget, unique absolute target, no overwrite,
strict GitHub HTTPS redirect allowlist, total-deadline transfer,
cancellation/progress, official digest verification and private temporary
publication. It does not execute an installer, elevate permissions or
declare successful installation; OS user-step and CLI reinspection remain
separate. The acquisition source and native
Linux distribution-download CI were verified through PR #84; actual
interactive OS and clean-machine acceptance remain pending. See
[installation contract](docs/RUNTIME-INSTALLATION.md).

Merged PR #83 at `840fba43214833bf7d710c8d134bbf8fd27cd0b8` (eight applicable PR and eight main checks passed). The native installer-handoff API provides
`RuntimeManager.handoff_installation_distribution()`, callable only after
explicit user approval of a concrete verified official asset. Later hardening replaced the original launch mechanisms. Windows now uses
Authenticode under a native file guard and checks the suspended child identity.
The returned plan remains `awaiting_user`. macOS and Linux use the manual step. Native interactive OS
prompts, upgrades preserving user state and final consumer adoption remain
unverified. See [installation contract](docs/RUNTIME-INSTALLATION.md).

The native official-distribution acquisition acceptance candidate replaces the
Linux hosted harness's external curl transfer with the installed wheel's public
`RuntimeManager.download_installation_distribution()` path. It requires real
release metadata, refusal of absent consent and undersized byte ceiling, actual
partial transfer cancellation and cleanup, complete progress and the exact
pinned archive digest, no-overwrite refusal and independent public revalidation
before the existing private native runtime tests. Exact-head hosted execution
and ordinary CI remain pending; no system/user installation or upgrade is
performed and no public pin changes.

The [actual Disk Organiser audit](docs/audits/EXISTING-CONSUMERS-2026-12-04.md)
verifies selected SDK calls against its pinned 1.4.3, published 1.4.9 and candidate
source. Its existing default-dispatch and administration-target gaps remain
consumer-owned; this is bounded compatibility evidence, not complete acceptance.

The [phase 0/8 mature-adapter comparison](docs/audits/OLLAMA-SDK-COMPARISON-2026-12-06.md)
executed 30 paired real-loopback cases against official Ollama Python SDK
0.6.5 in isolated CI, with the published wheel digest verified. Both
preserved valid context/settings, answer, thinking and usage. The SDK returned
wrong-model, integer-done and nonterminal responses and transmitted an invalid
option; Modelito rejected those cases. Retain the strict native path rather
than introduce SDK coercion and extra dependencies. No runtime dependency or
native/live inference was added. The exact tested harness and evidence are
linked in the audit; source integration remains subject to ordinary CI.

The [native typed Ollama acceptance runner](docs/NATIVE-ACCEPTANCE.md)
prepares an explicitly selected, already installed local model, verifies
chat/generate synchronous and streamed answer/reasoning/terminal/usage fidelity,
and checks client closure. Its report binds imported Python source and native
runtime/model evidence without retaining generated text. It is gated behind
explicit inference permission and the existing self-hosted integration workflow;
missing runtime or model must fail, never count as a passing skip. Seventeen
fixture regressions and the required hosted CI passed on PR #67's pinned source;
these checks are not a real Ollama run. The gated workflow now folds its legacy
strict sync/stream smoke into the same acceptance runner, after the strict
checks and with repeated exact inventory verification; the prior separate
legacy step could use an ambient endpoint before native preflight. Fixture
regressions cover the same-target path and rejection of changed inventory.
Separate source review also found that legacy transport permits redirects and
both inference paths can use ambient proxies. A scoped direct-origin transport
fence now refuses both during acceptance, without changing normal library defaults;
real-loopback regressions exercise both legacy redirects, typed redirects, hostile
proxy configuration and scope restoration. PR #69 is merged; all main checks passed at `f1daa43e…`.
The next acceptance-runner candidate separately observes the prepared model
in running inventory, checks its reported digest where available, and
rechecks runtime version and installed inventory between generation calls.
PR #70 is integrated and all eight subsequent main checks passed. BatLLM #103 verified this exact Modelito revision against all three candidate consumer suites. No native/live acceptance follows from those hosted checks.
Real native Linux acceptance is now recorded below; no public release is claimed.

The focused installation candidate adds explicit verification of a staged
official stable-release asset against the upstream GitHub release metadata,
and resumption of a matching user-mediated plan with exact CLI version
verification. Neither operation downloads, executes an installer, starts a
runtime or changes a release pin. The artifact digest is not OS signature
verification or proof of the installed executable's provenance. Native
installer execution, platform trust and consumer integration remain gated.
PR #71 is integrated with all eight applicable PR and eight main-push checks passing; no new runtime dependency or provider is added. The isolated hosted Linux native acceptance candidate is separate test infrastructure, using a standard public GitHub-hosted runner and the exact official stable archive in a private disposable directory. The first hosted run verified the official archive digest but failed native CLI version verification before pull/inference; the ordinary Windows regression also failed the independent wrong-digest classification. The focused follow-up retains the exact hash and change checks while separating Windows pathname and descriptor timestamp baselines, and records bounded diagnostic classifications from the actual native CLI probe. All ordinary CI including Windows and the SDK comparison passed at `64b28d5f…`. The exact native run still failed before pull/inference: the actual CLI probe exited 2, panicked and reported missing HOME. The focused repair supplies a disposable HOME/USERPROFILE and temporary location to the existing single isolated version probe; regression tests cover real synthetic execution, cleanup on success/failure and inability to create the home. At `8d83dd32…` all applicable ordinary checks and the SDK comparison passed. The native run verified client version 0.40.18, owned service startup, explicit cancellation without a completed result, empty inventory reconciliation, and a complete pull; both test-owned direct children exited. It then failed the harness's legacy manifest digest check. The exact upstream release uses an authoritative manifests-v2 tag linked to a content-addressed blob, with a separate legacy downgrade anchor. The focused test-only correction verifies the exact v2 name and same-store blob with the full reported digest; new tests reject wrong, missing and redirected evidence. Fresh exact-head CI and native inference acceptance remain required. BatLLM #107 integrated the explicit same-plan user-step resume and its post-merge CI, multiplatform and dependency audit succeeded.

PR #72 is integrated at `64929208062d83f285bc188a508a0ffa61906ea8`,
with the exact candidate and synthetic merge trees verified identical. Its
[actual hosted Linux run](https://github.com/krahd/modelito/actions/runs/47720022819/job/146305949771)
passed official archive/CLI verification, private runtime, cancelled and complete
pull, v2 manifest and running digest evidence, typed sync/stream chat/generate,
legacy inference, readiness/resources and test-owned child cleanup. Ordinary
post-merge CI succeeded. Server-side cancellation and public shutdown authority
remain unverified. BatLLM #108 integrated explicit staged distribution checks
in both interfaces at `592a173fd1bc8eb1828b339b71478135d7ee37c5`;
all post-merge workflows succeeded. The next isolated Linux acceptance
candidate extends the actual runtime test to confirmed unload and delete with
running/stale-target refusal and exact observed store absence. PR #73 merged
at `5a6b57fcfd318d9c7cf4c44946c44d37e50554f2`; all seven applicable PR
checks and eight main checks passed. [Real Linux job](https://github.com/krahd/modelito/actions/runs/47741238505/job/146372664320)
confirmed running/stale-digest refusals, unload preserving the installed
manifest, and deletion with empty inventories and absent exact named manifest.
Reclaimed bytes and server-side cancellation remain unknown.

The next native acceptance candidate reuses that harness on an isolated
standard public macOS Intel VM. It verifies the official v0.40.18 DMG,
mounts read-only, copies the app privately, detaches, verifies app/CLI
signatures and affirmative enabled Gatekeeper assessment, and exercises
same-plan CLI resume and the existing native runtime acceptance. Four
fixture regressions cover sequence, copy-failure detach, rejection and
disabled assessment. The first exact-head run (job 146418481079) passed official DMG digest, strict app/CLI signatures and enabled affirmative Gatekeeper, but the single 15-second isolated CLI version probe timed out before runtime startup. All seven applicable ordinary checks passed. The bounded follow-up gives the macOS cold CLI launch 60 seconds (Linux unchanged at 15), retains the same one-attempt exact-version and fail-closed contract, and records content-free timeout evidence. Four additional fixture cases check both platform budgets and timeout refusal. The [exact Intel native job](https://github.com/krahd/modelito/actions/runs/47762829835/job/146441098086) passed all acceptance checks on the bounded follow-up; all seven applicable ordinary PR jobs passed, and #74 merged at `9719a07989885b151db3a0fb9fe51131b3eb915d` with exact changed-blob parity. The timeout cause remains unknown; all eight #74 post-merge jobs passed. The Apple Silicon candidate reuses the same verified DMG and harness on the standard public `macos-15` runner, with explicit selected architecture and fail-closed shell/Python architecture matching. Eleven parameterised scope regressions retain Linux x86_64, distinguish Intel and arm64, and reject mismatches or unsupported platforms. [Real arm64 job](https://github.com/krahd/modelito/actions/runs/47771304320/job/146468176598) passed the same sequence, including observed reasoning on all four typed routes, exact store identity and owned-child exits. Seven ordinary PR jobs passed; #75 merged at `c93e6a481ff417278679bdfe923cb9c0dd3eaf3b` with exact changed-blob parity. Post-merge CI remains to be checked. No GUI, system-wide installation or update claim. The next Windows distribution candidate is scoped to a pinned official v0.40.18 installer on a standard public hosted x64 runner: validate release metadata and SHA-256, require positive native Authenticode status and recheck the same bytes. Never execute the installer or change trust policy. Fourteen offline cases cover the runner gate, path, signature and digest checks. [Real Windows x64 job 146499353172](https://github.com/krahd/modelito/actions/runs/47780898296/job/146499353172) verified the staged official installer digest and positive native Authenticode, with all seven applicable ordinary PR jobs passing. PR #76 merged at `21f0ed39e9d4058d77cec834c0814dbf5d2352dd` with identical tested Git tree `4d22c84ffb753ea3e69343945d9e6c51942f49f8`; #75 post-merge CI also passed. The next candidate explicitly selects the official standalone Windows x64 ZIP, verifies exact release metadata and pinned bytes, checks its extracted CLI signature, and reuses the real native harness and internal Windows lifecycle candidate without changing public activation. Direct test-owned Popen cleanup is not general descendant or public shutdown authority. Fourteen new fixture cases exercise selected architecture and archive containment. [Native Windows x64 job 146534431855](https://github.com/krahd/modelito/actions/runs/47791451836/job/146534431855) passed the real signed CLI, four typed inference routes, legacy calls, resource/readiness, download/store identity, unload/delete and conservative stop; seven ordinary PR jobs passed and #77 merged at `496b0ead760c57ae363d16d3b8c59f7e9145aa5e` with identical tested tree. Post-merge CI pending. The next Windows-only acceptance candidate exercises same-endpoint attachment without spawning, foreign-owner stop and stale-receipt refusal, exact same-app restart with a new receipt, and observed already-stopped status. [Native Windows job 146577727718](https://github.com/krahd/modelito/actions/runs/47804192847/job/146577727718) passed all five restart observations and direct-child exits; all seven applicable ordinary jobs passed. #78 merged at `b39a65cb37c81b39f384da012cd7c209f8f5c458` with identical tested tree. Post-merge CI pending. The next candidate tests actual Windows cancellation immediately after spawn and after acknowledged receipt publication, requiring the owned direct child to exit, receipt absence and endpoint refusal before test-only cleanup. Native and ordinary CI remain required. No public lifecycle, descendant cleanup, actual interactive installer/update or GUI acceptance.

The migration is additive until verified replacements are activated and the
superseded implementations are removed from BatLLM. Its ordinary download A4
remains open. The workshop
fork is deferred until local integration and the public contract are stable.

Published baseline and established surfaces:

- The latest public Modelito release is `1.5.2`. BatLLM records its application dependency separately.
- Python 3.10–3.12; MIT licence; hosted SDK dependencies remain optional.
- Legacy providers include OpenAI, Anthropic/Claude, Gemini and Grok; local
  providers include Ollama, BaseRT, vllm-mlx, oMLX and generic compatible HTTP.
- `modelito-serve` provides compatible models/chat-completions/embeddings routes;
  raw-capable adapters preserve protocol metadata. `modelito-doctor`, local
  benchmarking and read-only readiness diagnostics remain available.
- Legacy JSONL and opt-in typed SQLite cassettes each retain their documented
  schemas and replay contracts.
- The raw-stream and served-stream cleanup repairs are included in `1.5.0`.
  PRs and dated audits retain the earlier source and validation evidence.

## Local runtime policy

The explicit local-only surface is separate from the established
`Client(provider="auto")` contract:

- `portable`: Ollama as the common macOS/Linux/Windows path;
- `mac-performance`: on Apple Silicon, BaseRT → vllm-mlx → oMLX → Ollama;
- `auto`: `mac-performance` on Apple Silicon and `portable` elsewhere;
- `MODELITO_LOCAL_PROFILE` environment configuration;
- `select_local_runtime()` for read-only selection and diagnostics;
- `local_client()` for a strict local-only client with no hosted or
  deterministic fallback;
- provider-specific model, endpoint, and API-key mappings;
- explicit `prefer=` ordering so benchmark results can override defaults;
- `local_runtime_capabilities()` for conservative runtime-family capability
  metadata.

The candidate order is a deployment starting point, not a universal performance
claim. Modelito does not encode a claim that any one local runtime is fastest
for every model or workload.

## Supported local runtime roles

### Ollama

The portable path. Current Apple-Silicon releases can use MLX and cache/snapshot
optimisations, while later 2026 releases also use llama.cpp paths to broaden
model and hardware support.

### BaseRT

An Apple-Silicon native-Metal runtime exposed through an OpenAI-compatible
server. Modelito integrates only through the local HTTP API.

### vllm-mlx

An Apple-Silicon MLX server with OpenAI-compatible serving, caching/batching,
structured-output and cancellation capabilities in current upstream releases.

### oMLX

An MLX-native server oriented towards persistent conversational/agent
workloads, including continuous batching and tiered prefix/KV caching.

### Generic OpenAI-compatible

The existing `OpenAICompatibleHTTPProvider` remains the escape hatch for
llama.cpp, LM Studio, vLLM, MLX-LM's HTTP server, and other compatible
endpoints. Arbitrary endpoints are not auto-selected.

### MLX-LM reference

Raw MLX-LM remains a benchmark/reference path rather than another automatic
runtime provider. Its prompt caching is useful for repeated conversational
contexts. The benchmark CLI recognises `mlx-lm` as a label for comparisons.

## Conversational benchmark

`modelito-benchmark-local` records:

- first-request TTFT;
- first phrase-like streamed latency;
- estimated decode tokens/s;
- warm-prefix TTFT over repeated requests;
- context-growth TTFT;
- client stream-close latency and a post-cancellation probe;
- optional sampled server process RSS.

The benchmark embeds its own caveats. First-request TTFT is only a cold-model
measurement when the server/model was actually cold. Token rate uses Modelito's
token-count helper, client stream-close time does not prove server-side
cancellation acknowledgement, and process RSS can under-report Metal/unified
memory on macOS.

This benchmark is intended to compare equivalent workloads on the target
machine. It does not replace runtime-specific instrumentation such as
vllm-mlx's `bench-serve` command.

## Architecture overview

The primary application surface is `modelito.Client`, backed by registered
provider adapters. Providers implement a small common interface and may expose
richer raw/streaming capabilities when available. The local-runtime selector is
policy layered above those providers rather than another provider protocol.

### Architecture diagram

<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="390" viewBox="0 0 1040 390" role="img" aria-labelledby="modelito-arch-title modelito-arch-desc">
  <title id="modelito-arch-title">modelito current architecture</title>
  <desc id="modelito-arch-desc">Applications use Client or modelito-serve. Explicit local deployment may pass through the local runtime selector, which probes BaseRT, vllm-mlx, oMLX, or Ollama before constructing a strict provider. Hosted and generic providers remain available through the normal registry.</desc>
  <defs><marker id="archarrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M0 0 L10 5 L0 10 z" /></marker></defs>
  <rect x="25" y="145" width="145" height="80" rx="10" fill="none" stroke="black"/><text x="97" y="178" text-anchor="middle" font-size="14">Applications</text><text x="97" y="199" text-anchor="middle" font-size="12">Client / HTTP callers</text>
  <rect x="205" y="55" width="170" height="80" rx="10" fill="none" stroke="black"/><text x="290" y="88" text-anchor="middle" font-size="14">modelito-serve</text><text x="290" y="109" text-anchor="middle" font-size="12">OpenAI-compatible API</text>
  <rect x="205" y="235" width="170" height="80" rx="10" fill="none" stroke="black"/><text x="290" y="268" text-anchor="middle" font-size="14">local runtime policy</text><text x="290" y="289" text-anchor="middle" font-size="12">select / probe / prefer</text>
  <rect x="420" y="55" width="180" height="80" rx="10" fill="none" stroke="black"/><text x="510" y="88" text-anchor="middle" font-size="14">Provider registry</text><text x="510" y="109" text-anchor="middle" font-size="12">hosted + generic</text>
  <rect x="420" y="235" width="180" height="80" rx="10" fill="none" stroke="black"/><text x="510" y="268" text-anchor="middle" font-size="14">Shared readiness probes</text><text x="510" y="289" text-anchor="middle" font-size="12">actual model availability</text>
  <rect x="645" y="35" width="170" height="100" rx="10" fill="none" stroke="black"/><text x="730" y="68" text-anchor="middle" font-size="14">Hosted providers</text><text x="730" y="90" text-anchor="middle" font-size="12">OpenAI / Claude</text><text x="730" y="109" text-anchor="middle" font-size="12">Gemini / Grok</text>
  <rect x="645" y="220" width="170" height="110" rx="10" fill="none" stroke="black"/><text x="730" y="252" text-anchor="middle" font-size="14">Strict local providers</text><text x="730" y="274" text-anchor="middle" font-size="12">BaseRT / vllm-mlx</text><text x="730" y="293" text-anchor="middle" font-size="12">oMLX / Ollama</text><text x="730" y="312" text-anchor="middle" font-size="12">OpenAI-compatible</text>
  <rect x="860" y="130" width="150" height="110" rx="10" fill="none" stroke="black"/><text x="935" y="164" text-anchor="middle" font-size="14">Common surfaces</text><text x="935" y="186" text-anchor="middle" font-size="12">chat / stream / raw</text><text x="935" y="205" text-anchor="middle" font-size="12">structured / embed</text>
  <line x1="170" y1="170" x2="205" y2="105" stroke="black" marker-end="url(#archarrow)"/><line x1="170" y1="200" x2="205" y2="270" stroke="black" marker-end="url(#archarrow)"/><line x1="375" y1="95" x2="420" y2="95" stroke="black" marker-end="url(#archarrow)"/><line x1="375" y1="275" x2="420" y2="275" stroke="black" marker-end="url(#archarrow)"/><line x1="600" y1="95" x2="645" y2="85" stroke="black" marker-end="url(#archarrow)"/><line x1="600" y1="275" x2="645" y2="275" stroke="black" marker-end="url(#archarrow)"/><line x1="815" y1="85" x2="860" y2="165" stroke="black" marker-end="url(#archarrow)"/><line x1="815" y1="275" x2="860" y2="210" stroke="black" marker-end="url(#archarrow)"/>
</svg>

### Local request flow

<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="250" viewBox="0 0 1040 250" role="img" aria-labelledby="local-flow-title local-flow-desc">
  <title id="local-flow-title">strict local runtime request flow</title>
  <desc id="local-flow-desc">Local intent resolves a profile, orders candidates, probes model availability, selects a concrete model, constructs a strict provider, and then uses the normal Client API. If no candidate is usable, selection raises explicitly.</desc>
  <defs><marker id="flowarrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M0 0 L10 5 L0 10 z" /></marker></defs>
  <rect x="20" y="85" width="125" height="65" rx="10" fill="none" stroke="black"/><text x="82" y="113" text-anchor="middle" font-size="12">local intent</text><text x="82" y="132" text-anchor="middle" font-size="12">profile + model</text>
  <rect x="170" y="85" width="125" height="65" rx="10" fill="none" stroke="black"/><text x="232" y="113" text-anchor="middle" font-size="12">ordered</text><text x="232" y="132" text-anchor="middle" font-size="12">candidates</text>
  <rect x="320" y="85" width="125" height="65" rx="10" fill="none" stroke="black"/><text x="382" y="113" text-anchor="middle" font-size="12">readiness +</text><text x="382" y="132" text-anchor="middle" font-size="12">model discovery</text>
  <rect x="470" y="85" width="125" height="65" rx="10" fill="none" stroke="black"/><text x="532" y="113" text-anchor="middle" font-size="12">resolved local</text><text x="532" y="132" text-anchor="middle" font-size="12">provider/model</text>
  <rect x="620" y="85" width="125" height="65" rx="10" fill="none" stroke="black"/><text x="682" y="113" text-anchor="middle" font-size="12">strict provider</text><text x="682" y="132" text-anchor="middle" font-size="12">no shim fallback</text>
  <rect x="770" y="85" width="125" height="65" rx="10" fill="none" stroke="black"/><text x="832" y="113" text-anchor="middle" font-size="12">normal Client</text><text x="832" y="132" text-anchor="middle" font-size="12">API</text>
  <rect x="470" y="180" width="275" height="45" rx="10" fill="none" stroke="black"/><text x="607" y="208" text-anchor="middle" font-size="12">no usable candidate → explicit selection error</text>
  <line x1="145" y1="117" x2="170" y2="117" stroke="black" marker-end="url(#flowarrow)"/><line x1="295" y1="117" x2="320" y2="117" stroke="black" marker-end="url(#flowarrow)"/><line x1="445" y1="117" x2="470" y2="117" stroke="black" marker-end="url(#flowarrow)"/><line x1="595" y1="117" x2="620" y2="117" stroke="black" marker-end="url(#flowarrow)"/><line x1="745" y1="117" x2="770" y2="117" stroke="black" marker-end="url(#flowarrow)"/><line x1="382" y1="150" x2="520" y2="180" stroke="black" marker-end="url(#flowarrow)"/>
</svg>

## Setup and verification

Git ignores local Python virtual environment directories named `.venv/` or
matching `.venv-*/`.

Development installation:

```bash
python -m pip install -e '.[dev]'
```

Typical checks:

```bash
python scripts/check_no_legacy_dicts.py
ruff check .
black --check .
mypy modelito --ignore-missing-imports
pytest -q --ignore=tests/integration tests
python -m build
```

Local runtime policy, benchmark usage, capability caveats, and upstream sources
are documented in `docs/LOCAL-RUNTIMES.md`.

## Current validation

The 1.5.0 release candidate passed the local Mac offline suite with
**1,771 passed and 72 skipped**, Ruff, mypy, and an isolated wheel test
comparing all 57 installed Python sources. The sdist and wheel passed twine.
The lifecycle fixtures now use a truly unbound endpoint and an assigned
alternate loopback address to model macOS connection refusal accurately.

The 5 December audit at `aea074dbefefaaa9d16ede78f03715b067ab265e`
passed **1,470 tests, 63 skipped**, on Linux/Python 3.12.16. Paired BatLLM
passed **744/4 plus four core** against that source and **480/268 plus four core**
against actual published 1.4.9 (passed/skipped). PR #94's focused packaging checks
passed **60/2**; its exact head `8727f018…` had 19 successful remote checks.
Additional loopback/temporary-process probes independently reproduced F1–F4.
Passing baselines do not resolve those newly demonstrated negative cases.
No real Ollama/model, paid hosted, native GUI or real installer acceptance was run.

### Earlier scoped validation evidence

The following results retain their original revisions and scope; they are not
fresh sign-off of the current candidate or proof that F1–F4 are repaired.

- Combined lifecycle/resource candidate (4 December 2026, including merged
  resource-assessment PR #34): **1,185 passed, 1 skipped**
  with optional dependencies; **1,181 passed, 5 skipped** in core/dev. All
  **108 lifecycle cases** passed, as did the actual Disk Organiser audit's
  **27 cases in each environment**. Independent review reproduced and verified
  repairs for context-release cleanup, unreadable receipt publication and
  direct lifecycle inspection that cannot accept ambient-proxy readiness.
  Cancellation remains observable even during a failed ownership check.
  Repository Ruff, mypy (50 source files), docs checks, sdist/wheel builds and
  twine passed. Windows-specific CI includes capability/transport regressions;
  private POSIX receipt cases remain explicitly skipped there. Remote results
  for this lifecycle revision belong to its implementation PR.
- Actual Disk Organiser compatibility: **27 passed, no skips** on each of
  actual installed 1.4.3, actual installed 1.4.9, candidate with optional
  dependencies, and candidate core/dev. The 20 SDK integration cases and
  seven existing consumer tests use loopback/disposable fixtures; runtime
  mutation helpers are checked only for signature compatibility. Exact
  version/import/source evidence and five fault outcomes are recorded by
  `scripts/check_disk_organiser_compatibility.py`. A dedicated CI job runs the
  candidate with and without optional `requests`; its remote result belongs
  to the implementation PR. This audit changes no package runtime source.
- Combined inference, streaming, downloads and readiness candidate
  (4 December 2026, Python 3.12.16): **1,059 passed, 1 skipped** with optional
  dependencies; **1,055 passed, 5 skipped** without them. The focused
  readiness/download/transport gate passed **214** tests, including **116**
  readiness cases. Ruff and mypy (48 source files) passed. Independent review
  reproduced and verified the truncated-HTTP-body repair; tests distinguish
  reachability, protocol validity, inventory presence and actual warm-up.
- The parent streaming revision passed lint, Python 3.10/3.11/3.12 and Windows
  CI after repairing prompt cancellation across nonblocking socket operations.
  Independent verified-TLS/direct/CONNECT and exact partial-write probes pass.
  The earlier full streaming gate passed 943/1 with extras and 939/5 without;
  both streaming and readiness sdist/wheel builds and twine checks passed.
  Readiness passed all five applicable remote checks; documentation/native
  integration jobs remained separately gated.
- Combined inference/download/streaming/readiness consumer gate: **547 BatLLM non-live
  tests passed, 2 live skips** with candidate source; **401 passed, 148 skipped** with
  the actual published 1.4.9 wheel. Both also passed four core-history checks.
  The matching inference/download PRs passed their applicable remote CI,
  including candidate consumer checks on Linux/macOS/Windows. The paired
  readiness candidate passed all 17 applicable checks in BatLLM PR #79.
- No local Ollama executable or reachable daemon is available here. No live
  inference, real download, native GUI, installer, tag or publication was run.
  Candidate source retains package version 1.4.9; source revision/origin must
  distinguish it from the public wheel. Default BatLLM A4 and actual legacy
  removal remain open until verified release activation.

- Follow-up consumer/stream audit (30 November 2026): fresh Python 3.12
  development environment with OpenAI, FastAPI and httpx; **557 passed, 1
  skipped**, including **114 server/stream-contract tests**. Ten added
  regressions cover explicit first error frames, early closure, ASGI
  disconnect and cancellation during a worker read. Independent review
  reproduced and verified the cancellation repair. Ruff, mypy (45 source
  files), legacy-message, dependency consistency and diff checks passed.
  BatLLM passed **4 core and 349 non-live tests, 2 live skips** against the
  published 1.4.9 package; all 45 installed Python files matched its source.
  Live providers and native GUI acceptance were not repeated. These source
  repairs have not been published as a new package version.

- Release preparation: Python 3.12 non-integration suite **547 passed, 1
  skipped**; Ruff, mypy, legacy-message check, distribution build and twine
  checks passed. Python 3.11 server and stream-contract tests **104 passed**.
  [Release-source CI](https://github.com/krahd/modelito/actions/runs/46180393922)
  and [publication](https://github.com/krahd/modelito/actions/runs/46180417642)
  passed. BatLLM's core preflight and non-live suite passed with a fresh public
  1.4.9 install (**4 passed; 337 passed, 2 skipped**), both in an isolated
  target and its local environment. BatLLM CI passed after retrying a Windows
  Python 3.10 deadline test that initially timed out before the request was
  observed. Modelito live integration was not rerun for the release.

- Stream/response contract audit (27 November 2026, America/Montevideo): fresh
  Python 3.12 development installation; **548 passed, 3 skipped** with the
  OpenAI SDK, FastAPI and httpx installed, and **541 passed, 4 skipped** without
  the OpenAI SDK. Ruff and mypy (45 source files) passed. Live checks against
  local Ollama 0.40.16: the gated integration test (`gemma4:e2b`), thinking
  streams (`qwen3:30b`, `gemma4:e2b`), raw stream/complete, and error
  classification. `modelito-serve` was exercised end to end through real
  FastAPI against complete, truncated, error-event and unavailable upstreams.
  No build, tag or publication. Record: `docs/audits/STREAM-CONTRACT-2026-11-27.md`.

- Workshop pre-fork check (6 November 2026, America/Denver): fresh Python 3.12
  development installation; **486 passed, 1 skipped** with the default non-live
  suite. Ruff, mypy (44 source files) and `pip check` passed. The DNS-budget test
  now clears cached host proxy settings so it exercises its deliberately
  unresolved hostname, consistently with the existing loopback regressions.
  Package runtime code and version remain unchanged. No live model, native
  runtime, build, tag or publication was performed in this review.

- [Release-source CI](https://github.com/krahd/modelito/actions/runs/40834302530)
  passed: Python 3.10–3.12 each **486 passed, 1 skipped**; Windows Ollama/contract
  regressions **125 passed**; lint, typing and docs passed. Windows validation
  corrected disconnect observation, clock-rounding budget overshoot and repeated
  TLS trust-store setup. The final verified context is shared across requests.

- Local repair validation: `.venv-ci/bin/python -m pytest -q --ignore=tests/integration tests`:
  **486 passed, 1 skipped**, including test-owned loopback slow-header, trickling-body,
  partial-stream, socket-disconnection and DNS-budget regressions (Python 3.14.9).
  Ruff, mypy (44 files), focused Black, legacy-message checks and diff checks pass.
- Wheel and sdist build plus twine checks pass; artefacts are outside the checkout.
  The initial isolated build was blocked by sandbox DNS; the permitted rerun passed.
- Existing Ollama / `smollm2:latest`: synchronous and streaming integration passed
  with install/download/update disabled. Native BatLLM catalogue selection loaded
  264 model families; selecting and warming the installed model succeeded and
  saved only the disposable profile. Native control recovered after an attachment
  stall and a transient screen-capture failure. No server start/stop or pull occurred.
- BatLLM complete isolated non-live suite against local repair source:
  **307 passed, 2 skipped** (Python 3.12); documentation validation passed.
  Native scope covers configuration/catalogue/warm-up, not a repeated gameplay audit.
- Supported Python 3.12 contract/audit regressions: **68 passed** (one existing
  pytest configuration warning). BatLLM also passed **307 tests, 2 skipped** against
  the built 1.4.8 wheel installed into an isolated target; import path/version verified.
- [Trusted publication](https://github.com/krahd/modelito/actions/runs/40834488142)
  and [GitHub release](https://github.com/krahd/modelito/releases/tag/v1.4.8) passed.
  Fresh uncached PyPI install and `pip check` passed; all 44 package Python files
  match release source. Public wheel/sdist SHA-256 hashes match PyPI metadata.
  Public-package readiness, warm-up, summary, stream and remote discovery (264
  families) passed with installed `smollm2:latest`; no downloads/service control.
- BatLLM complete isolated suite against the fresh public 1.4.8 package:
  **307 passed, 2 skipped** (Python 3.12, import path/version verified).

Historical release/audit evidence below is retained with its original scope.

- 27 October consumer audit: existing non-live suite totals 463 passed, 1 skipped
  on Python 3.14.9 after rerunning two sandbox-blocked loopback tests with
  permission. Ruff and mypy passed. Targeted reproductions confirmed additional
  defects despite the green existing suite. BatLLM test collection aborted in
  Kivy; adapter-only HTTP compatibility passed. No native acceptance is claimed.

- [Release-source CI](https://github.com/krahd/modelito/actions/runs/40410387950)
  passed at `3a0d67c`: lint, Python 3.10/3.11/3.12 suites (463 passed, 1 skipped
  each), Windows Ollama regressions (102 passed), and documentation build.
  The matching source commit is on canonical `main`; CI was dispatched on an
  isolated release reference while a superseded main run blocked concurrency.
- Final local non-live suite: 463 passed, 1 skipped on Python 3.12.15. The remote
  discovery repair was also verified on Python 3.14.9. Expected warnings exercise
  explicit legacy fallbacks. Ruff, mypy (43 source files), changed-file Black
  checks, the documentation example check and diff checks passed.
- Zero self-hosted runners are registered. The exact maintained live integration
  test ran locally against existing `smollm2:latest`: 1 passed. Command:
  `RUN_OLLAMA_INTEGRATION=1 ALLOW_OLLAMA_INSTALL=0 ALLOW_OLLAMA_DOWNLOAD=0
  ALLOW_OLLAMA_UPDATE=0 OLLAMA_MODEL=smollm2:latest python -m pytest
  tests/integration/test_integration_ollama_stream.py -q`.
- Isolated 1.4.7 wheel/sdist build, twine metadata checks and a dependency-free
  wheel installation passed. Live checks captured native roles, synchronous
  flags, generation options and timeout overrides, completed a full stream,
  verified missing-model HTTP 404 and rejected a synthetic incomplete response.
- [Trusted PyPI publication](https://github.com/krahd/modelito/actions/runs/40410636009)
  succeeded. A fresh uncached installation of `modelito==1.4.7` from public PyPI
  passed import/version/default-strict, the same live/native-wire checks,
  incomplete-response rejection, remote discovery (260 model families) and
  `pip check`. Public wheel package source bytes match the release checkout.
- [GitHub release](https://github.com/krahd/modelito/releases/tag/v1.4.7) is public.
- Published artifacts were downloaded and their SHA-256 hashes verified against
  public PyPI metadata:
  - Wheel: `6b5aceb4aefafd58e4b475d383de13183bbe2a5652157aeb4c378bda97d8543a`.
  - Sdist: `4e32bf2b73965f3bd2ece36b29deaccdb76478f26496875530fa86c087a86607`.
- Windows coverage now includes audit and catalogue regressions. Short IDs retain
  the 4 MiB response-limit payload test without generating a multi-megabyte test
  name. Per-test tracebacks and an outer process-tree watchdog bound diagnostics.
- Real service shutdown, model download/deletion and Ollama installation/update
  were not performed. Windows evidence covers synthetic transports/subprocesses,
  not a Windows Ollama daemon. Response model matching is not model authentication.

## Recent changes

- Added explicit local process lifecycle with truthful provenance and preserved
  established services. Share existing binary lookup, detached spawn and HTTP
  transport; validate receipt identities/size before publication and perform
  exact-child cleanup once even when context release fails. No implicit model
  warm-up, installation, download or application preference change occurs.

- Added an actual-consumer compatibility command and pinned Disk Organiser
  CI fixture. Characterised legacy 1.4.3 weaknesses and existing application
  fallback/dispatch behaviour, while verifying candidate parity with published
  1.4.9 on the exercised contracts. No consumer source or pins changed.

- Preserved explicit server error events before the first raw-stream chunk in
  both non-strict Ollama and OpenAI-compatible providers, while retaining
  fallback for unavailable transports. Added idempotent served-stream cleanup
  and deferred closure when cancellation overlaps a synchronous worker read.
  These repairs do not change BatLLM's strict native Ollama gameplay path.

- Verified an external audit of 1.4.8 and repaired the confirmed defects plus
  further ones found in the same classes. Strict raw streams require `[DONE]`;
  in-stream provider errors raise; a shared SSE parser (`modelito/_sse.py`)
  handles comments, fields, CRLF and multi-line data; strict raw completions
  validate `choices`. No stream appends fallback output after real output.
  `chat_json()` enforces objects. `OpenAIProvider` streams via
  `create(stream=True)` with the official SDK and honours `strict=True` in
  `summarize()`/`stream()`. `modelito-serve` POST routes work under real
  FastAPI (previously 422) and signal mid-stream failure without `[DONE]`.
  `content: None` no longer becomes `"None"`. The thinking-channel concern for
  BatLLM's strict non-streaming path was not reproduced in code or live.

- Repaired consumer-audit F1–F5 using existing public methods. A private standard-
  library HTTP transport enforces total deadlines and shuts down sockets on expiry;
  DNS wait is bounded (an OS resolver may finish later without sending a request).
  Warm-up allows empty text but requires successful completion and model identity.
  Terminal streaming events reject malformed explicit text/message fields.
- Startup warms installed models without pulling. Readiness validates `/api/version`
  with single-attempt probes and clamped sleeps; liveness keeps its separate meaning.
- Prepared the separate BatLLM F6 migration and added behavioural regressions.
  Correctness for the consumer remains the focus; no public API expansion.

- Released 1.4.7 with the Ollama audit repairs and remote catalogue fix. Added
  bounded Windows diagnostic execution and short oversized-response case IDs.
  Maintainer instructions document the exact local integration fallback when
  no self-hosted runner is registered.

- Replaced unsupported remote-list CLI flags and the adapter's unsupported HTTP
  route with bounded HTTPS parsing of the official Ollama library. Results are
  model families; fetch/parse failures propagate through the helper, adapter and
  API instead of becoming empty catalogues. Installed-state inventory retains
  its explicit endpoint. Public HTML structure remains an upstream dependency.

- Added explicit effective configuration for lifecycle inspection/start/stop and
  endpoint arguments for inventory, catalogue, pull/download, deletion and async
  wrappers. Provider, readiness, manager and adapter call sites retain endpoints.
- Shutdown requires a persisted process ownership receipt and exact identity;
  arbitrary listener termination and global model unloading are removed.
- CLI operations expose deadlines; download deadlines cover blocked stdout reads
  and iterator closure cleans up the child process.
- Strict summary and streaming honour per-request timeout overrides and check
  response model identity. Synchronous summaries require `done: true` and disable
  automatic HTTP retries so timed-out generations are not replayed.
- Added `docs/OLLAMA-LIFECYCLE.md` documenting contracts and compatibility changes.

- Ollama defaults to `strict=True`: native summary/streaming HTTP errors raise
  explicitly, with no CLI or deterministic fallback. Both paths preserve roles
  and native generation options, including `temperature` and `num_ctx`.
- Legacy `strict=False` fallback remains an explicit opt-in with a runtime
  warning about lost roles/settings and synthetic output.
- Native streams reject invalid JSON/UTF-8 and incomplete responses without
  replaying requests or appending fallback output. Configured timeout is used.
- CLI output is decoded explicitly as UTF-8; synchronous raw completions force
  `stream: false`. Regression coverage includes Spanish and a real subprocess.

- Ollama native `/api/chat` and `/api/generate` requests now preserve message
  roles, explicitly select synchronous or streaming responses, place known
  generation settings in the native `options` object, and use separate
  documentation-based allowlists for each endpoint's top-level controls.
  Undocumented and unknown flat settings are not guessed; `settings["options"]`
  remains the explicit escape hatch.
- Ollama strict enforcement now lives in the base provider as well as the
  package/registry compatibility export. `strict=True` summary and streaming
  requests use native HTTP and never fall back to CLI or deterministic output;
  explicit `strict=False` retains the legacy chain with a warning.
- Added explicit `portable`, `mac-performance`, and `auto` local-runtime
  profiles without altering the established `Client(provider="auto")` contract.
- Added BaseRT and vllm-mlx OpenAI-compatible provider presets alongside oMLX
  and Ollama.
- Added provider-specific model/endpoint/key mappings, readiness-based model
  resolution, benchmark-overridable `prefer=` ordering, and conservative
  capability metadata.
- Added `modelito-benchmark-local` for first-turn, warm-prefix, context-growth,
  decode, cancellation-close, and approximate RSS measurements.
- Added a strict-aware Ollama surface so local-only clients propagate runtime
  failures instead of returning deterministic fallback text; the package-root
  export now uses the same class as the provider registry.
- Explicitly configured the historical Ruff lint contract after Ruff 0.16
  expanded its unconfigured default rule set. This prevents an unpinned tool
  update from silently redefining repository lint policy.
- Restored repository-wide pending work and inline current-state diagrams in
  this status snapshot.

## Current decisions

1. Do not encode a universal local-runtime performance ranking.
2. Keep Ollama as the portable path.
3. Keep a Mac-oriented path because Apple-Silicon-specific runtimes expose
   materially different caching, serving, and execution strategies.
4. Preserve existing `Client(provider="auto")` behaviour.
5. A local-only client must fail explicitly when no requested local backend or
   model is ready.
6. Provider-specific model identifiers and endpoints must be expressible
   independently.
7. Local runtime defaults remain benchmark-overridable with `prefer=`.
8. Capability metadata is conservative: `conditional` and `unknown` are used
   instead of guessing model- or version-specific support.
9. Speech/VAD/TTS/ASR orchestration does not belong in Modelito's LLM runtime
   abstraction.
10. The user authorised testing, committing, pushing and releasing these repairs
    as 1.4.7 on 26 October 2026.
11. Ollama must fail explicitly by default; legacy offline fallback is opt-in.

## Pending tasks

- Monitor BatLLM's 1.4.9 dependency migration. Strict truncated streams and
  in-stream errors now raise; strict `OpenAIProvider` no longer echoes prompts.
  Native cross-platform/install-level application acceptance remains distinct
  from automated checks and is tracked in BatLLM's own `STATUS.md`.
- Complete interactive installer acceptance and the macOS file-object-bound
  handoff. A new live OpenAI acceptance attempt requires separate approval.
  Consumer activation and legacy removal remain separate. The Disk Organiser
  audit verifies exercised SDK calls. Default dispatch and administration
  targeting remain consumer work.
- Set the `OLLAMA_MODEL` repository variable for the self-hosted Ollama
  integration workflow; the test now fails explicitly when it is missing.

These repository-wide tasks remain open and are not superseded by the local
runtime work:

- `ClaudeProvider` still has no `raw_complete()` / `raw_stream()` surface, so it
  cannot serve as a Pi tool-calling backend through the Modelito HTTP server.
  Anthropic tool-call response translation requires a dedicated follow-up.
- `GeminiProvider` and `GrokProvider` still have no `chat()` implementation;
  they remain lower-priority compatibility shims.

## Remaining empirical work

The repository now contains the benchmark needed for workload-specific local
selection, but a real Apple-Silicon performance ranking must be measured on the
actual target machine with comparable model families, quantisations, runtime
configuration, and cache state. GitHub-hosted Linux CI cannot provide that
evidence.

Until those measurements exist, `mac-performance` is intentionally a curated
candidate order with an explicit `prefer=` override rather than an empirical
winner table.

## Next steps

Complete interactive installation and live OpenAI acceptance, preserving the
explicit installer and conservative lifecycle contracts. Native consumer
activation and workshop synchronisation are tracked downstream.

1. Capture raw
   Ollama `thinking`/`content` for one failing BatLLM turn with the student's
   model and prompt.
2. Monitor consumers upgrading to 1.4.9, especially explicit endpoint management,
   ownership-based shutdown and remote-library discovery.
3. Monitor reports from consumers upgrading from releases before 1.4.6, particularly applications
   that relied on silent Ollama fallbacks; document explicit `strict=False`
   only for intentional legacy/offline use.
4. Extend the Apple Silicon benchmark to BaseRT and vllm-mlx when equivalent
   local models and server configurations are available.
5. Keep reviewing provider additions against the portable-common-surface rule.
6. Continue monitoring Ollama raw passthrough behaviour and keep docs/tests
   aligned with OpenAI-compatible payload expectations.
7. Address Claude raw passthrough and Gemini/Grok chat surfaces in dedicated,
   bounded follow-ups rather than expanding the local-runtime PR.

## Longer-term steps

1. Maintain a small stable provider protocol surface.
2. Keep hosted SDK dependencies optional.
3. Expand provider-specific helpers only when they are clearly useful and
   well-contained.

## Risks and constraints

- Remote catalogue discovery parses official public-library HTML, not a stable
  catalogue API. It enumerates listed families, not every tag or user namespace.

- Owned shutdown requires optional `psutil` and a matching persisted receipt.
  External servers and servers predating receipts must be stopped by their owner.
- Response model matching permits only omitted-tag/`:latest` equivalence; it is
  a consistency check, not authentication of the serving binary or model weights.
- Async executor cancellation does not terminate its worker; the configured
  subprocess deadline still bounds that work. Direct progress iterators and
  adapter streams clean up their children on explicit close.

- Local backend performance and model support change quickly upstream.
- Model identifiers and formats differ between runtimes.
- BaseRT, vllm-mlx, and oMLX are Apple-Silicon-oriented; hosted Linux CI can
  validate adapters and policy but not their native execution.
- Readiness probes establish availability, not latency, quality, memory
  pressure, cache effectiveness, or thermal behaviour.
- Capability metadata can become stale and should be reviewed when upstream
  runtime behaviour materially changes.
- Deterministic fallbacks remain useful for tests but are inappropriate for the
  strict local-only runtime path.

## Standing rationale

- API key storage should not move into a built-in encrypted database in the core
  package.
- Cloud-provider SDKs remain optional and lightweight; legacy shims are not evidence of production readiness. The planned typed strict path must fail explicitly rather than fabricate model output. Preserve legacy compatibility until a reviewed migration.
- The core value of the package is provider-agnostic access, reusable model provisioning/runtime management, and dependency-light embeddability. Preserve provider-specific semantics and exposed reasoning provenance rather than flattening them away.
- CI intentionally excludes integration tests by path/flags to keep default
  hosted CI fast and safe.

Last updated: 2026-12-12 15:07
