# modelito – Project Status

Last updated: 2026-12-05 03:16

## Project purpose

Modelito is a compact, dependency-light Python library for provider-agnostic
LLM access. It supports hosted and local providers, OpenAI-compatible serving,
streaming and structured responses, embeddings, readiness probes,
token/timeout helpers, Ollama administration, and deterministic/offline-friendly
test fallbacks.

## Current state

- Strict discovery #62 merged at `29c43fe6f0f0942c5b940bb3e030816b2d683c6d`; six applicable checks passed, including 1461/67 on Python 3.12, 999/79 on Windows and 54 Disk Organiser checks. All six changed blobs match the reviewed candidate; main CI pending. The package verification candidate adds sdist-to-wheel build, metadata checks and a clean isolated no-dependency wheel installation with exact Python source comparison and candidate capability smoke. It also repairs the tag workflow's checkout-shadowed import gate. No tag, version bump or publication; exact-head CI and native acceptance remain pending.

- Strict installation discovery candidate enumerates absolute PATH entries in order, skips empty/relative/current-directory candidates, and retains common platform locations. The legacy public lookup is unchanged. Three focused regression cases cover shadowing, order and legacy compatibility; exact-head CI pending. The verified upstream #61 main-push CI passed all seven jobs; BatLLM #87 refreshed candidate verification, with 701/2 on Linux/macOS and 686/17 on Windows. Native installer/signature/GUI acceptance and release activation remain open.

- Attachment peer-evidence repair #60 is merged at `2e84058a53d86a38ca5a86495b46cb9f29374716`; the tree exactly matches reviewed head `f7e23329c62c235d25c8ec9c661884a62cbb26c1`. All six applicable PR checks passed (Python 3.12 1458/67, Windows 996/79, both Disk Organiser 27/27, lint/typing). Post-merge CI pending. Follow-up applies the same unique-peer requirement to combined inspection and stop assessment, skipping the listener query entirely when successful protocol evidence has no unique peer. Standalone ownership inspection remains unchanged. Exact-head follow-up CI pending; no Windows activation or release change.

- Native Windows process restart verification candidate extends the real disposable-child fixture to exercise observed process exit, foreign-application refusal and guarded same-application restart. PR #58 merged at `fe443bc5f4e68edbd3f7b6652597fc4e05519d8b` from `c95e85510f21d5933a2f947c7a732ce840908b8b`; all three changed blobs match. Six applicable PR checks passed (Python 3.12 1457/67, Windows 995/79, including the real-child restart, lint/typing and Disk Organiser compatibility). Main CI pending. This is not Ollama or GUI acceptance. A follow-up native fixture exercises simultaneous same-app stale restart and foreign attachment with no new lookup, launch or receipt transfer. PR #59 merged at `3819ebb9917f72be64e0fa6a983402b2fa026334` from `2248da8b74450176d1fdb8218807f8b8e02bd906`; all three changed blobs match. All six applicable PR checks passed (Python 3.12 1457/67, Windows 995/79, Disk Organiser compatibility and lint/typing); main CI pending. PR #58 main CI succeeded.

- Internal Windows guarded stale-receipt retirement candidate permits an explicit start to retire only dead same-application provenance under the existing lock, after a second process-absence observation, exact native identity/content comparison and verified namespace absence. Foreign/live/reused/uncertain state is preserved. PR #57 merged at `d3a81e102140482378204c6fb254c1e23235d60b` from `44895f1dddc27824eb20ecaf1e1a76dc0beab763`; all four changed blobs match. All six applicable PR checks passed (Python 3.12 1457/67, Windows 995/79, actual Disk Organiser 27/27 per environment, lint/typing). Five native filesystem cases use synthetic process identities; main CI succeeded. Public Windows activation remains gated.

- Native Windows process-evidence test uses the existing detached launcher with a disposable Python HTTP fixture, real psutil process/listener inspection, native private receipts, conservative stop and verified direct-child failure cleanup. PR #56 merged at `191cbf4051804e97f0b918d42c06ee0bb3694e1b` from `278623b45aadceb9996031661cb225b2be835577`; compare reports no changed files. All six applicable PR checks passed (Python 3.12 1457/62, Windows 990/79 including real-child case, both Disk Organiser 27/27 and lint/typing). Main CI succeeded. This is not actual Ollama or GUI acceptance; production Windows activation remains disabled.

- Internal Windows read-only lifecycle observation candidate opens the verified native root without final-directory write access, never creates state or acquires locks, and composes existing ownership, direct protocol and conservative stop assessments. Native missing-name evidence is distinct from unsafe or unknown state. Tests cover absent/unsafe roots, matched/foreign/stale receipts, unchanged state and cancellation with synthetic child identities. PR #55 merged at `b02a0b44bb0478fa20e7d55e426fb95e605a78f9` from reviewed head `5623416e1c2e7ac761d85b4ad61189e06b56ceae`; all five changed blobs match. All six applicable PR checks passed (Python 3.10–3.12 each 1457/61, Windows 989/79 including six new native cases, both Disk Organiser 27/27, lint and typing). Main verification pending; public Windows gate and native process/GUI acceptance remain unchanged.

- POSIX receipt-publication hardening candidate preserves pre-existing temporary names and replacements instead of unlinking them after a failed exclusive open or publication. Cleanup checks the still-held descriptor and current private object identity; uncertain objects are left alone. PR #53 is merged at `ed346c6563e60790a74e1e77cd5c450581ed0c38`; its tree matches exact tested head `c8549c0`. All six applicable PR checks passed (1457/49 per Python 3.10–3.12, Windows 977/79, both Disk Organiser 27/27 and lint). Main verification pending. This does not activate Windows lifecycle or change established-service authority.

- Internal Windows start-composition candidate uses the existing lifecycle start body with a held verified NTFS root, participating sentinel lock, bounded receipt parsing and exclusive publication. Only acknowledged exact same-invocation publication may be retired after verified failure cleanup; unknown publication and stale pre-existing receipts are preserved. Lock contention alone is retried under the existing budget. PR #54 merged at `3e1470ab1229f9fb6580865fc3fcf27762b1a911` from `096029a82155e4670a05cc778d89a11a44bd9787`; all four changed blobs match. All six applicable PR checks passed (Python 3.10–3.12 each 1457/55, Windows 983/79, actual Disk Organiser 27/27 per environment, lint and typing). All seven subsequent main checks passed. Public Windows lifecycle remains gated; native process/GUI, OS-call timing and stale-receipt replacement remain open.

- Internal Windows directory-relative private-child candidate opens or exclusively creates one restricted component under a caller-held verified directory. It supplies a protected owner-only creation descriptor, disables final reparse traversal, verifies both object identities/ACLs and closes the child handle on context exit. Native fixtures cover exclusive creation/reopen, missing objects, unsafe parents/children, hard links and junctions; exact-head CI pending. The follow-up internal lock candidate provides immediate exclusive byte-range acquisition on an existing verified private sentinel, explicit contention and exception-safe release, without file creation or mutation. Initial native tests exposed incompatible full-access/no-delete sharing. The repair narrows sentinel handle access without sharing deletion; separate-process and competing-handle tests are rerunning. PR #46 is merged; all seven subsequent main checks passed. Explicit sentinel initialization now has a separate candidate using FILE_OPEN_IF under a verified parent, with same-handle locking, empty-file validation and no overwrite or ACL repair. PR #47 is merged and all seven main checks passed. An internal exclusive receipt-publication candidate now writes and flushes a bounded private temporary file and renames the exact source handle without replacing existing destinations. PR #48 is merged and its subsequent main CI workflow succeeded. A bounded internal receipt reader now uses a verified relative handle with read-only sharing, exact byte-count and metadata checks, returning bytes and identity without parsing or mutation. PR #49 is merged; its subsequent main CI workflow succeeded. A separate internal guarded retirement candidate compares the previously observed exact bytes and identity on the same exclusive handle before requesting native deletion on close. PR #50 is merged and all seven subsequent main checks passed; disposition is not proof of namespace absence. An internal root acquisition candidate now holds a fixed NTFS volume root and every non-reparse ancestor, supports exclusive creation of the final private directory only, and verifies the final owner-only ACL. PR #51 is merged after all six applicable PR checks passed (Python 3.10–3.12 each 1452/48, Windows 974/76, four native root cases, actual Disk Organiser 27/27 per environment, lint); all four changed blobs match the verified candidate. A follow-up distinguishes actual missing-name evidence from unsafe/unknown opens and adds explicit final-only root initialization under the same held parent. PR #52 is merged after all six applicable checks passed (Python 3.10–3.12 each 1454/49, Windows 977/76, actual Disk Organiser 27/27 per environment, lint); all four changed blobs match the verified head. Post-merge CI succeeded (run 47408528326). Windows lifecycle integration and activation remain unavailable.

- Explicit OpenAI Responses Client candidate: named `openai-responses` or direct `OpenAIResponsesProvider` with `ChatOptions`, explicit credentials, model, deadline and token budget. Legacy generation, streaming, discovery and automatic selection are refused. Existing `openai` Chat Completions behaviour remains unchanged. Loopback Client regression cases added; exact-head CI pending. No paid inference, BatLLM cloud activation, release or dependency change.

- Internal Responses transport candidate adds one explicit, bounded text-only POST through the existing total-deadline HTTP transport and the strict output parser. Request settings are allowlisted; explicit output-token budget, credentials and timeout are required, storage defaults false, and generation controls are independent of capture. No redirects, ambient proxies, retries, tools, continuation or provider registration. Initial head passed all six applicable PR checks, including 1,354/16 on Python 3.12; a review follow-up adds separate requested/reported control evidence, safe request IDs and Windows transport coverage. PR #43 is merged and all seven main checks passed; hosted live acceptance and BatLLM integration remain pending. No API call, package publication or dependency change is performed.

- Internal [Windows private-handle evidence candidate](docs/WINDOWS-PRIVATE-HANDLE.md) adds native owner and protected DACL verification for already-open NTFS objects. No lifecycle activation, creation, ACL repair, locking or process mutation. Native disposable-object CI passed at `adc5842d`: all six applicable PR checks, 1,303 passed / 16 skipped per Python 3.10–3.12, 765 / 72 Windows regressions including all eleven native ACL cases, both 27-test Disk Organiser checks and lint. The initial type-check error and a native fixture whose supplied DACL was automatically protected were repaired; the fixture now explicitly clears and verifies the control bit before testing the refusal. Safe namespace, receipt and lock operations remain separate gates. This is not Windows lifecycle activation.

- Internal [Responses output contract candidate](docs/RESPONSES-OUTPUT-CANDIDATE.md) implements bounded unit-8 payload mapping and deterministic regression fixtures. No hosted transport, advertised capability, credential use, paid inference or provider default change. Initial head `caa0b787` passed all six applicable PR checks (1,300 passed / 5 skipped on each Python 3.10–3.12, 754 / 71 Windows Ollama regressions, lint and both 27-test Disk Organiser compatibility suites). The follow-up `3da71b24` validates the native response envelope and zero usage; all six applicable PR checks passed (1,302 passed / 5 skipped on each supported Python); PR #41 is merged. Windows ACL and local native acceptance remain open.

- Explicit shared-storage deletion candidate verifies the confirmed installed tag/digest, refuses running targets and aliases, and requires native acknowledgement plus observed installed-tag absence. No automatic unload or retry; native acceptance remains open. Paired BatLLM candidate #85 is merged; all 22 subsequent BatLLM main checks and seven Modelito main checks passed.

- The explicit shared-runtime unload candidate checks the confirmed installed digest and current running inventory before sending one no-prompt unload request. It requires a native unload acknowledgement and subsequent observed running-inventory absence; changed or ambiguous identities fail without mutation. No real model is unloaded by tests; BatLLM candidate adoption is merged through #85. Native acceptance and public release remain open.

- A separate read-only running-model inventory candidate (`RuntimeManager.list_running_models`) queries `/api/ps` under the existing deadline/cancellation transport, retaining provider-reported memory counters and expiry separately from installed inventory and readiness. No model mutation or consumer activation is introduced. All six applicable PR checks passed at `953c81c296abe83822f960a664b2f5f7e2143563`; native evidence remains pending.

- [Runtime installation evidence candidate](docs/RUNTIME-INSTALLATION.md) separates read-only CLI discovery, explicit version verification and official user-mediated installation/update plans. A candidate or opened installer is not success; remote targets and unsupported platforms are refused. No script, installer, browser or service is started. Native installer execution, signature verification, BatLLM adoption and acceptance remain open. The first reviewed revision passed all six applicable remote checks: Python 3.10–3.12 each 1,209 passed / 5 skipped, Windows regressions 699 passed / 65 skipped, lint and actual Disk Organiser compatibility (27/27 in each environment). The follow-up adds resolved macOS GUI-link rejection and a real synthetic CLI subprocess test; its exact-head verification is tracked in PR #36.

- The [local resource evidence candidate](docs/RESOURCE-ASSESSMENT.md) adds read-only host memory/disk observations, an explicitly scoped conservative comparison and four dated exact-tag Ollama catalogue estimates. No compatibility guarantee, auto-selection, installation, network request or dependency change is introduced. Eighteen isolated focused tests passed on Python 3.13, including an optional system-probe access failure. All six applicable integrated checks passed at `1e29bb91`: Python 3.10–3.12 each 1073 passed / 5 skipped, Windows regressions 628 passed, actual Disk Organiser 27 passed in each of two environments, and lint passed. Documentation build and self-hosted live integration were skipped. Consumer adoption and native evidence remain pending. This independent unit-4 slice does not replace the active lifecycle/installation work.

- The agreed [consolidation plan](docs/IMPLEMENTATION-PLAN-2026-12-03.md) is tracked in [#27](https://github.com/krahd/modelito/issues/27), with dependent [BatLLM #75](https://github.com/krahd/BatLLM/issues/75). The first paired inference candidate is implemented in source: strict typed native non-streaming Ollama chat and opt-in desktop/research consumption. Modelito owns inference/runtime mechanisms; BatLLM retains game/research policy, consent and UI. The [compatibility inventory](docs/audits/INFERENCE-COMPATIBILITY-2026-12-04.md) records the boundaries. Native acceptance and publication remain open; ordinary BatLLM installations still use published 1.4.9.

- [Typed native inference](docs/TYPED-CHAT.md) is explicitly selected with `ChatOptions` on the existing `Client.chat`, or through `Client.stream_events`. Native chat and empty-history generate preserve exact answer text, separately captured thinking, completion/model/usage, strict inputs and one generation attempt. The context-managed event stream emits provisional channel deltas and one verified final Response; cancellation, protocol/cleanup failure or an expired total deadline cannot publish a result. Raw and reasoning capture default off. Legacy calls/Response fields remain compatible. Hosted typed adapters and typed recording/replay remain unsupported.

- The initial [runtime download candidate](docs/RUNTIME-DOWNLOADS.md) provides
  endpoint-bound inventory and native Ollama downloads with active cancellation,
  total deadlines, per-layer progress and verified terminal inventory. It
  preserves remote-alias metadata and does not equate presence with local
  weights. No local executable, fallback, redirect or automatic retry is used.
  Installation evidence is now integrated separately;
  legacy helpers and published consumer defaults remain available.

- [Runtime inspection and preparation](docs/RUNTIME-READINESS.md) separate
  read-only protocol/model-presence observations from an explicit no-prompt
  warm-up. Version, inventory and preparation share one deadline and endpoint;
  known remote aliases and malformed/truncated responses cannot become ready
  results. Installation, ownership and readiness remain unknown after inspect.
  No CLI, process, file or preference mutation is implicit.

- The [local lifecycle candidate](docs/RUNTIME-LIFECYCLE.md) adds explicit
  start/attach, direct read-only protocol/provenance inspection and conservative
  stop assessment.
  Local process creation uses verified private POSIX state, frozen loopback
  destinations, exact child/listener attribution and separate bounded cleanup.
  Receipts never establish exclusive use; established services are preserved.
  Candidate start now uses the shared read-only installation discovery instead
  of the legacy executable resolver; no implicit CLI version probe is introduced.
  Windows returns an explicit private-state capability limitation until ACL
  support is implemented and natively verified. This is an opt-in source
  candidate, not a complete portable lifecycle release.

- Typed inference, downloads, native generate/streaming, readiness and the
  actual-consumer audit are integrated on canonical `main` through PRs #29–33.
  Their verified source trees and acceptance limits are preserved. The paired
  BatLLM integration is recorded in its own tracker; no public release or
  consumer dependency activation has occurred.

- Package metadata and public PyPI version: `1.4.9`, including the stream and
  response contract repairs described in Recent changes.
- The [actual Disk Organiser audit](docs/audits/EXISTING-CONSUMERS-2026-12-04.md)
  verifies selected SDK calls against its pinned 1.4.3, published 1.4.9 and
  candidate source. Its explicit wrapper remains compatible with the tested
  candidate. The default provider dispatch resolves the SDK module instead
  of the wrapper and uses application heuristics; legacy administration also
  retains endpoint-selection gaps. These are existing consumer-owned findings,
  not complete product acceptance. Consumer source and dependency pins remain
  unchanged.
- Follow-up source repairs are unreleased: explicit first raw-stream errors
  propagate in non-strict mode, and served streams close their upstream on
  completion, early closure or cancellation. An active synchronous read
  finishes before deferred cleanup; cancellation does not wait for it.
- Release tag `v1.4.9` points to `65c7232bd8b13937a1f797ba90bbf78d7a3b9936`.
  Trusted PyPI publication and the GitHub release completed; public package
  Python source matches the release checkout.
- Release tag `v1.4.8` points to `58b9a41af4a3be0301a6ca896688bf80602fd8b9`.
  Trusted PyPI publication and the GitHub release completed. A fresh uncached
  public-PyPI installation, package source equality and live checks are verified.
- Active focus: bounded BatLLM contract repairs and consumer migration. Warm-up
  validates completion/model identity without replay; native HTTP uses total
  deadlines; terminal stream fields are validated; readiness checks Ollama's
  version endpoint within budget; generic startup no longer downloads models.
- BatLLM's 1.4.9 dependency update is merged into canonical `main` through
  PR #73. Runtime and Homebrew pins target 1.4.9, and the local BatLLM
  environment uses the published package.
- Python: 3.10–3.12.
- Licence: MIT.
- Hosted providers include OpenAI, Anthropic/Claude, Gemini, and Grok.
- Local providers include Ollama, BaseRT, vllm-mlx, oMLX, and generic
  OpenAI-compatible HTTP servers.
- `modelito-serve` exposes OpenAI-compatible models, chat-completions, and
  embeddings endpoints.
- `modelito-doctor` and `check_provider_ready()` provide read-only provider
  diagnostics.
- `modelito-benchmark-local` measures conversational latency for already-running
  OpenAI-compatible local runtimes.
- Raw OpenAI chat-completions passthrough is supported by raw-capable providers
  for tool-calling and metadata-preserving integrations.
- Ollama helpers cover installation detection, local service control, model
  lifecycle/readiness, download, preload, and diagnostics while keeping
  mutating operations explicit.
- `RecordingProvider` / `ReplayProvider` provide JSONL cassette recording and
  deterministic replay.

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

- The follow-up raw-stream and server-cleanup repairs remain source-only until
  a separately authorised patch release. BatLLM's verified published baseline
  remains 1.4.9; its strict native path is unaffected by these two defects.
- Monitor BatLLM's 1.4.9 dependency migration. Strict truncated streams and
  in-stream errors now raise; strict `OpenAIProvider` no longer echoes prompts.
  Native cross-platform/install-level application acceptance remains distinct
  from automated checks and is tracked in BatLLM's own `STATUS.md`.
- Complete native acceptance and release validation of the opt-in typed
  inference, streaming, downloads and readiness candidates. Continue paired
  lifecycle consumer and installation work, plus private Windows ACL capability
  before portable lifecycle activation. The actual Disk Organiser audit
  provides bounded consumer evidence; default dispatch and administration
  targeting still need a separately scoped consumer repair. Keep the legacy
  `summarize()` contract and published dependency pins unchanged until release.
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

Priority: verify paired lifecycle consumption and remote checks, then continue explicit installation/detection and private Windows ACL capability through units 3/5b. Typed native streaming/generate (unit 2b), inference, downloads, readiness and actual Disk Organiser SDK parity have passed their applicable local/remote gates and upstream integration. Existing consumer defects, native acceptance and verified public release activation remain open; hardware/catalogue and full native onboarding remain subsequent delivery work. Keep workshop/layout, consent and research policy in BatLLM; remove each duplicate runtime mechanism only after its replacement is verified. The workshop fork remains deferred until local integration and the public contract are stable. The following existing diagnostic and maintenance tasks remain relevant; they are not a competing roadmap.

1. Capture raw
   Ollama `thinking`/`content` for one failing BatLLM turn with the student's
   model and prompt.
2. Monitor consumers upgrading to 1.4.9, especially explicit endpoint management,
   ownership-based shutdown and remote-library discovery.
3. Monitor reports from consumers upgrading from releases before 1.4.6, particularly applications
   that relied on silent Ollama fallbacks; document explicit `strict=False`
   only for intentional legacy/offline use.
4. Run the conversational benchmark on the target Apple-Silicon machine with
   equivalent models/configurations and record results separately from runtime
   marketing benchmarks.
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

Last updated: 2026-12-05 03:16
