# Modelito consolidation and reasoning-aware inference: implementation plan

**Status:** agreed direction; proposed API contract and implementation sequence, not implemented.  
**Date:** 2026-12-03  
**Owner:** canonical Modelito maintainer; defer student development of Modelito until the consolidation is verified.  
**Tracking:** [Modelito #27](https://github.com/krahd/modelito/issues/27) (parent); [BatLLM #75](https://github.com/krahd/BatLLM/issues/75) (dependent migration). This document is the detailed plan, not a second task register. Check off implementation in the relevant issue/PR only when the corresponding acceptance evidence exists.

## 1. Objective and authority

Modelito owns reusable model access, provisioning, runtime management and diagnostics. BatLLM should be understandable as a game/research application without reading provider SDK, HTTP, installer or process-management code. Ordinary BatLLM users should be able to install the application, select a suitable model and play without developer tools. BatLLM owns its packaging, UI, consent, game mechanics, prompts, conversation policy, strict command grammar, session persistence and research claims. Modelito does not become a game engine, UI toolkit, inference engine, agent framework or automatic tool executor.

Baseline: [Modelito 3327f05](https://github.com/krahd/modelito/tree/3327f0567bf10c1f7f4f3f1480d3310141cf7dce), published 1.4.9 plus unreleased fixes; [BatLLM 6ec8314](https://github.com/krahd/BatLLM/tree/6ec8314017bf94b841c4be1c3d5e3bc2586debd0), 0.3.6 pinned to 1.4.9. Recheck heads, repository instructions and consumers before implementation. No API change, publication, release tag, workshop fork, real installer, model download or paid inference is authorised by this planning change.

### Current evidence

- Modelito already has `Client.chat()`, `Response`, `ChatProvider`, text-only `summarize()/stream()`, and raw OpenAI-compatible protocols. Extend these; do not create a parallel client framework.
- `modelito/ollama.py` validates native completion and model identity but returns only text in the strict summary path. Its stream explicitly allows reasoning-only chunks yet discards their reasoning. Native `/api/chat` and `/api/generate` differ from its raw OpenAI-compatible endpoint; switching endpoints to recover information would change the experiment.
- `modelito/openai.py` has a richer chat response but uses Chat Completions, has non-strict fallbacks and does not reliably impose its constructor timeout on the SDK. Claude/Gemini legacy paths can flatten roles and echo prompts on failure. The registry filters unsupported constructor kwargs. No strict contract may depend on those behaviours.
- `modelito/recording.py`, `connector.py`, `serve.py`, `mock_provider.py`, provider registry and third-party duck-typed providers are compatibility surfaces, not incidental implementation details.
- BatLLM's `src/llm/chat.py` wraps a string in a fabricated dictionary shape, losing provider metadata. `src/llm/service.py` implements runtime detection, startup/ownership and direct Ollama SDK management, including a known stalled-download deadline defect (A4). The main settings screen and standalone configurator must use the same technical operations. Existing research v3 traces intentionally establish application-level evidence, not wire authenticity. Do not rewrite historical artefacts.
- Prior audits: [BatLLM coverage](audits/BATLLM-COVERAGE-2026-10-27.md), [stream contract](audits/STREAM-CONTRACT-2026-11-27.md). Current documentation describes legacy behaviour; this plan describes its intended successor.

## 2. Normative inference contract

### 2.1 Public API and compatibility

Keep the existing positional signatures and dataclass fields. Introduce a single opt-in strict typed path on the existing Client, with keyword-only options, and a typed streaming counterpart. Proposed public names below are the implementation target; validate signatures against all call sites in phase 0. Do not implement a second provider abstraction in BatLLM.

```python
from modelito import Client, Message, ChatOptions

client = Client(provider="ollama", model="qwen3")
messages = [Message(role="user", content="Return a command.")]

response = client.chat(
    messages,
    settings={"think": True},  # explicit native generation control
    options=ChatOptions(capture_reasoning=True),
)
print(response.text)
if response.reasoning_text is not None:
    print(response.reasoning_text)

# With options=ChatOptions(), strict answer-only capture; no forced thinking.
# A missing options argument preserves the legacy compatibility path.
```

Contract:
- `Client.chat(messages, settings=None, *, options: ChatOptions | None = None) -> Response`.
- `Client.stream_events(messages, settings=None, *, options: ChatOptions | None = None) -> ChatEventStream` is always strict typed streaming; None means default ChatOptions. `ChatEventStream` is a closeable, context-managed synchronous iterator of typed events. No implicit synchronous fallback disguised as streaming.
- `ChatOptions` is a frozen, dependency-free dataclass: `capture_reasoning: bool = False`, `capture_raw: bool = False`, `capture_continuation: bool = False`. Options govern exposure/retention, not reasoning effort. Explicit ChatOptions selects the strict typed contract even if the provider's legacy default is non-strict. Unsupported strict typed providers fail before generation. An explicitly non-strict provider configuration conflicts with typed mode and is rejected, not silently upgraded.
- Existing `Response(text, raw=None, model=None, finish_reason=None, tokens_in=None, tokens_out=None)` positional order and defaults remain valid; append fields, do not rename or reinterpret the legacy ones. Legacy text methods retain their documented contracts until an explicit, tested migration/deprecation. Legacy methods of migrated providers may project the shared implementation where behavioural parity is proven. Never use legacy echo/fallback paths to implement typed calls.
- Extend `ChatProvider` through a separate structural capability or adapter method, rather than making every existing duck-typed provider satisfy a new signature. Registry advertises typed capabilities explicitly; do not infer support solely from hasattr or silently filter critical kwargs. An unsupported provider is not a mock provider.
- Keep hosted SDKs optional. No new mandatory framework or dependency solely for reasoning.

### 2.2 Response representation

Existing `Response.text: str` contains only answer-channel text, unmodified: no trim, Markdown extraction, case conversion, repair, or heuristic stripping of tags. It is not a guarantee that the answer is correct, compliant or final. A provider's unmarked prose and literal think tags inside its answer remain answer text. No attempt to extract private/internal reasoning that the provider does not expose.

Add:
- `reasoning_parts: tuple[ReasoningPart, ...] = ()`. Immutable parts with `kind` in `trace | summary | unclassified`, `text: str`, `block_index: int`. Trace means provider-declared exposed trace, **not** raw token IDs, a complete internal record or evidence of faithful cognition. Summary must remain labelled. Unclassified is a documented reasoning channel whose fidelity is unknown, not a guess from content. `reasoning_text: str | None` is a convenience projection of captured nonempty reasoning parts in their original order; labels and boundaries remain available through parts. Never decode signatures to text.
- `reasoning_status`: `not_requested | available | not_returned | unsupported | opaque_only | unknown`. Not requested refers to capture; not returned is not evidence of no reasoning. Available means at least one readable captured part. Opaque-only means observed opaque reasoning without readable text; redacted/omitted distinctions remain in provider-specific metadata if safely available. Unknown is for an unclassified or legacy path, not a fabricated support claim.
- `answer_parts`: ordered typed text parts with original block indices; preserve logical block boundaries. Text is the deterministic concatenation of answer parts with no inserted characters. Do not concatenate distinct choices; reject multiple-choice requests in typed v1 and reject unexpected multiple alternatives. Preserve commentary separately when the protocol explicitly labels it; do not promote commentary to final answer. A response with ambiguous final-answer semantics is unusable until a documented mapping is implemented.
- `status`: `completed | incomplete | refused | tool_call | no_answer | unknown` (legacy default unknown). An observed valid terminal outcome is returned, even if there is no answer; no text is fabricated. Length limit, filtering, explicit refusal and tool requests are distinct from a completed answer; documented reason mapping is provider-specific. If a response contains a tool request, it is not an executable answer; tool execution is out of scope. Unknown terminal semantics are not eligible for normal command execution. A truncated transport or missing terminal marker is an exception, not a successful incomplete result.
- Keep native `finish_reason` (nullable), reported `model` (nullable), `tokens_in`, `tokens_out`; append `reasoning_tokens: int | None`, provider/API family, requested model, safe request ID if reported and versioned adapter identifier. Usage counts are provider-reported, not estimates. Reasoning tokens can be included within billed output; never add them again to the total. Do not infer reasoning counts from the length of exposed text. Unknown counts are None, zero is a real observed value. Preserve native count definitions in documentation; Ollama eval_count is not evidence of separate reasoning-token usage.
- `raw` on the typed path defaults to None. When explicitly opted in, it is the provider response payload or ordered event payloads (JSON-compatible SDK representation, not necessarily wire bytes), with credentials and transport headers excluded. Raw capture can include reasoning, opaque state, personal content and tool arguments even when readable reasoning capture is off. Document that opt-in clearly, keep it separate from export or persistence, and do not claim raw capture is privacy filtering of the provider's generated content.
- `continuation` is optional, opaque, provider/API/endpoint/model/account-scope-bound data for later native requests, not readable reasoning or a user-facing identifier. No automatic storage, cross-provider reuse, decoding, replay or transmission. V1 text-only calls do not promise native continuation support; requests for unsupported continuation fail explicitly. Before enabling a provider continuation workflow, preserve complete ordered native items with IDs, signatures, redacted blocks and required context; validate scope and compatible prefix, do not regenerate or silently drop state. A caller must explicitly opt into that workflow. The initial BatLLM migration does not require native tool continuation and must label text-only conversation semantics honestly.

Reasoning capture, generation controls, raw capture, continuation, provider-side storage, application display and disk persistence are independent policies. Capture does not force or suppress generation, enable a paid/pro mode, or promise that reasoning will be returned. When supported, request a provider's exposure/summary option only if it does not implicitly change computation; otherwise require explicit native settings. If native settings conflict with an explicitly requested exposure option, reject or report the documented incompatibility; do not silently change the experiment. A requested provider control that cannot be honoured is rejected or reported with a documented effective value; never present an unsupported setting as applied. Preserve current provider defaults when settings omit a control. Do not invent a universal low/medium/high or on/off mapping. Use model-specific capability evidence; an older server without capability metadata remains unknown rather than unsupported. No generation request is needed to probe capabilities unless separately authorised.

### 2.3 Streaming

```python
with client.stream_events(messages, options=ChatOptions(capture_reasoning=True)) as events:
    for event in events:
        if event.kind == "answer_delta":
            display_answer(event.text)
        elif event.kind == "reasoning_delta":
            display_reasoning(event.text, event.reasoning_kind)
        elif event.kind == "finished":
            response = event.response
```

Use a small tagged union, not stringly typed undocumented dicts. Delta events carry logical block index and ordered sequence; reasoning deltas carry the same classification as completed parts. Non-answer content (e.g. commentary/refusal/tool requests) must not enter answer deltas; preserve a typed outcome or fail unsupported. A final event carries the fully assembled Response and terminal metadata exactly once. Provider-specific metadata may arrive late; consume through the documented terminal boundary including usage, and distinguish delta versus cumulative snapshot so no duplicated text appears. Concatenate by part and provider order; interleaved reasoning/answer events remain separable. Non-streaming and streaming parsers share mapping and validation, not necessarily identical model samples.

Transport/protocol errors, premature EOF, malformed events, model identity mismatch, unsupported explicit settings and timeout raise typed errors. No successful final event on cancellation, close, truncation or transport error. Partial UI deltas are provisional; caller must not execute a partial command or commit a completed turn. A provider-declared length limit can legitimately finish with an incomplete status; never confuse this with an interrupted connection. Close underlying stream on early exit, exception or context exit. Respect finite monotonic total deadline over connection, reads and terminal event processing; define any unavoidable cleanup bound separately. Idle SDK timeout is not a total deadline. Do not promise server cancellation merely from client-side closure; expose unknown/confirmed status only with evidence. No automatic second generation, retry, fallback, or switch to sync on ambiguous delivery. Explicit replay/mock remains test-only.

## 3. Provider mapping and capability gates

| Surface | Initial mapping | Limits / release gate |
| --- | --- | --- |
| Ollama native chat | message.content -> answer; message.thinking -> exposed trace; done/done_reason, model and counters | Preserve native endpoint/roles/options. Discover supported think values/default via /api/show where available; false may select lowest effort rather than disable; unsupported names may be silently defaulted by server. Validate explicit controls against verified capabilities or report uncertainty, never infer from model name. |
| Ollama native generate | response / thinking, same terminal rules | Preserve empty-message legacy behaviour; typed tests cover both routes. |
| OpenAI hosted | Explicit Responses API route: final output_text, summary items, status/incomplete_details, usage details; encrypted content is opaque | Do not label summaries as trace; existing Chat Completions path remains available and is not automatically translated. Explicit API selection or typed route with documented configuration; record API family. Set store policy explicitly (default false for new research path when supported), no implicit previous_response_id or tool invocation. |
| Anthropic Messages | Text blocks versus thinking summaries / redacted blocks, stop reason; signatures opaque | Future bounded phase. Adaptive thinking and display depend on model; preserve block order and full native continuation when supported. Never flatten roles or replay summaries as original signed blocks. |
| Gemini | GenerateContent thought parts / Interactions thought steps and summaries; usage and signatures | Future bounded phase. Use current official SDK/API, not legacy shim. Keep candidate/part identity, do not conflate signatures and summaries; no universal conversion across API families. |
| OpenAI-compatible local servers | Answer field and explicitly documented reasoning extension for verified server/parser versions | No universal reasoning_content/ reasoning guarantee; no regex splitting. Verify actual runtime/chat template/parser and terminal semantics before claiming typed reasoning support. |
| Mock/replay/other | Explicit deterministic fixtures; typed support only when verified | No fallback from failed real providers; legacy shim availability is not production readiness. |

Keep one capability description per provider/API/model/runtime version with supported / unsupported / unknown, evidence source and freshness. Capabilities for request controls and exposed channels are different. A provider can perform reasoning without making any readable reasoning available. Unknown capability does not imply zero thinking or licence to fabricate text. Start with Ollama; open hosted support only after provider-specific tests. Future adapters are not blockers for local-only BatLLM simplification.

### BatLLM example and semantics

```python
response = client.chat(messages, options=ChatOptions(capture_reasoning=show_reasoning))
if response.status == "completed":
    command = parse_command(response.text)
else:
    handle_non_answer(response.status)
```

The application still owns the distinction between invalid command and non-answer, plus its chosen policy for successful empty outputs, failed requests and cancelled rounds. No model infrastructure determines command validity. A reasoning fragment equal to M or B cannot cause a game action. In particular, if native answer is 'First, there are two players', it remains invalid even if a separate thinking field contains a valid command. Do not request JSON or constrained decoding implicitly: those are explicit experimental variables.

Preserve per-player history and current text-only conversation policy. Do not append reasoning to assistant history automatically, or claim text-only history equals a provider-native continuation. Keep optional reasoning out of standard saved sessions unless a new, explicit retention profile and versioned schema/compatibility plan is approved; distinguish omitted, unavailable and captured. Preserve answer-to-command grounding, existing v2/v3 verification and historical artefacts. Store provider/model/API/settings provenance and effective policy in new traces only with explicit schema versioning and backwards-readable migration. Redacted/hash-only modes must not expose reasoning/raw via a side field.

## 4. Provisioning and runtime boundary

Use existing Modelito service helpers as implementation material; consolidate into a thin namespaced public runtime interface rather than another implementation. Proposed `modelito.runtime.RuntimeManager` is a facade over provider-specific capabilities, not a mandatory dependency for cloud clients. Confirm names against existing exports during phase 0. Constructor accepts explicit provider, endpoint, application owner and state directory. Separate capability inspection from mutations. A simple UI flow needs only inspect, list/recommend, install, start, download, prepare, and stop; advanced unload/delete/update remain explicit.

- Inspect is read-only and returns installed, reachable, verified runtime, model present, model ready, version, ownership and structured actionable failure; unknown and external are distinct. Use actual protocol readiness, not just a port. No implicit downloads, launches, settings writes or network/provider switching.
- Install planning and execution are separate; preview platform method, privilege/interactive steps and known costs. Verify signed/official distribution channels and actual usable binary/version after execution. Never hide privileged scripts, rely on Homebrew/Chocolatey/Python being present, or count opening a webpage as installation. User-only OS steps return awaiting_user, with resume/reinspect. Unsupported platforms give a recoverable outcome. Unify installer detection, executable lookup and version check; preserve safe legacy wrappers until migrated.
- Separate endpoint-bound inventory/catalogue, download, load/warm-up, unload, delete, start and stop. Use native HTTP where appropriate, avoid requiring a local executable for a reachable remote server, refuse local process/installer actions for remote endpoints; no ambient endpoint fallback. Make target, destructive/expensive side effects and required confirmation visible. Never auto-delete or unload a different model to make room.
- Downloads report known/unknown total bytes, per-layer progress (do not present individual layer percentage as total), terminal inventory verification, cancellation and finite total deadline; a stalled stream must time out without waiting for another event. No successful result on unverified completion. Resume/retry after reconciliation; do not repeat ambiguous side effects. Download state keyed by runtime, endpoint, model and operation; not model name alone.
- Owner receipt includes endpoint, application identity, process identity (PID, creation time, executable and command) and appropriate permissions. Do not kill an externally started service or a service used by another application; consider explicit shared use/leases, default to leaving shared/unknown ownership running. Race-safe receipt write and verification, bounded cleanup on failed startup, no stale PID termination. Stop returns stopped/already stopped/external left running/ownership unknown/failure, not misleading success. Model deletion/unload is shared-resource mutation and needs explicit target and warning.
- Hardware assessment uses actual available disk, memory, architecture and known model variant/download size; estimates with uncertainty, no guaranteed performance from parameter count. Catalogue families are not complete variant lists; known variants and cached/source metadata labelled. Recommend a small curated portable model set, with manual advanced selection; application owns teaching preference, Modelito owns technical feasibility and evidence. Distinguish local/remote/cloud models and avoid sending prompts to cloud without informed selection.
- Credential handling via optional OS keychain integration or injected credential resolver; retain environment variables for developers. No mandatory secret database; no credentials in logs, configs, raw payload metadata, cassettes, exceptions or traces. Separate missing/invalid credentials, permission, quota, provider billing and unavailable model. Do not infer billing entitlement from successful authentication.

## 5. Implementation units and verification

Each unit uses a focused branch/PR, pinned baseline, regression tests first where possible, explicit public contract, documentation and STATUS update. Do not change published dependency pins until a verified release is approved. A failure in a downstream migration is not grounds to bypass safety or publish a second package.

| Unit | Target / work | Required exit evidence |
| --- | --- | --- |
| 0 | Inventory all call sites and public API consumers; audit existing tests, packaging, CI, legacy wrappers and settings. Map BatLLM-owned technical code to existing Modelito functions. Resolve exact public signatures, type/status/error enums and compatibility tests. | Pinned inventory, documented decisions; no duplicate implementation; confirm SDK versions and native capability evidence. |
| 1 | Add typed Response extensions, strict options/capability dispatch, event contract, mock fixtures, safe errors; leave legacy positional API intact. | Unit/type/import tests on Python 3.10–3.12, old third-party fake provider still works; typed request on unsupported provider fails before network. |
| 2 | Refactor native Ollama request/parser to expose answer/reasoning from one call, both chat/generate and streamed/non-streamed. Preserve strict endpoint, roles, options, model check, deadline and one-attempt guarantees. | Exact wire fixtures; failure matrix below; compare legacy projections; opt-in live existing nonreasoning and thinking model, no download without approval. |
| 3 | Consolidate runtime install/detection, explicit endpoint operations, verified readiness, download cancellation, ownership and timeout policy in Modelito. Repair legacy wrapper divergence before moving consumers. | Mock and loopback regressions incl. stalled progress; cross-platform command-plan tests; explicitly authorised native ownership/install/download tests with disposable state. |
| 4 | Extend catalogue/compatibility assessment and actionable setup diagnostics. Do not promise unsupported runtime installation. | Fixture coverage for unknown metadata and insufficient resources; clean-platform checks of recommended workflow. |
| 5 | Migrate BatLLM local-only consumer against candidate Modelito; reduce src/llm/chat.py and service.py to composition/application config and presentation; remove direct runtime implementation, duplicated timeout data and SDK imports/dependency only when no remaining production usage. Both UI surfaces and headless runtime share contract. | Before/after production import/call-site inventory; unchanged game/replay semantics; non-live suite, packaging and docs; native acceptance separate. |
| 6 | Verify local release candidate and consumer compatibility (Disk Organiser and any other current users); secure approval to publish Modelito, then pin exact public release in BatLLM runtime/Homebrew and verify package source, CI and installed app. No tag/publish without explicit approval. | Verified release source and fresh install, protected checks and remote refs; no unreleased dependency in ordinary workshop install. |
| 7 | Add BatLLM non-technical first-run flow and end-user packaging; no terminal or preinstalled Python required on supported distribution. Verify installer, runtime setup, model selection, cancellation/recovery, complete game, save/analyser and upgrade on macOS/Windows/Linux. | Native evidence per platform/channel; unresolved existing A3/A4 and release criteria explicitly tracked; no 1.0 claim without sign-off. |
| 8 | Bounded OpenAI Responses adapter and optional BatLLM cloud selection: explicit credentials/privacy/cost/endpoint, SDK retry and total deadline, typed summaries/usage/status, no implicit tool/context continuation. Existing chat API remains available. | Provider-specific mock and opt-in paid live acceptance; no hidden local-to-cloud fallback; schema/privacy tests; separate release/migration. |
| 9 | Reassess Claude/Gemini/compatible servers individually and migrate recording/replay, connector, serve and other consumers only when the required typed capabilities are implemented. Then consider workshop fork from stable canonical baseline. | No provider advertised as typed-ready without verification; workshop policy and stable published dependency; no separate PyPI workshop package. |

Units 2 and 3 may be independent after unit 1/0, but both are required before full local migration. Unit 5 may test a local candidate before release; canonical production pins change only after unit 6. Unit 7 packaging prototype may proceed independently; stable first-run acceptance follows the published dependency. Cloud support is not a prerequisite for local stability or a reason to rewrite BatLLM gameplay. The workshop fork is deferred until maintainers judge the local consolidation and public interface stable; additional hosted adapters need not delay it.

### Contract regression matrix (minimum)

- Reasoning present with valid answer, with invalid prose answer, and with answer equal to a literal think-tag string; reasoning not captured by default; reasoning absent despite request; empty reasoning; summary vs trace vs opaque-only; raw capture explicit and no leak into answer/history/export.
- Same native response fixture parsed once into sync and event results; split Unicode/NDJSON/SSE frames, blank lines, interleaved channels, reasoning-only and metadata-only events, cumulative snapshots vs deltas, multiple blocks, terminal usage after finish marker, no duplicated fragments.
- Null/non-string answer/reasoning, malformed event, missing final marker, wrong model, HTTP and provider error before/after deltas, length-limit status, refusal, tool-only and empty terminal result, unknown completion reason, multiple alternatives. Reject malformed shapes, never coerce arbitrary JSON to answer strings. No action from partial or non-answer events.
- Count real request attempts with loopback server/fake SDK; SDK defaults and injected clients cannot bypass no-retry policy. Finite positive deadline, connection/read/stall/close races, cleanup on early consumer exit and no thread/process leak. Record ambiguity rather than assert server cancellation.
- Capability/setting conflicts, unknown explicit settings, missing /api/show metadata on older Ollama, named levels unsupported, always-thinking model, no forced computation on capture, settings and generators not mutated or consumed twice. Model alias checking preserves the existing narrow Ollama default-tag equivalence; hosted aliases/snapshots require a documented mapping, not spoofed identity.
- Continuation/cassette/trace isolation: no signatures, raw content or reasoning persisted by default. If enabled later, exact opaque round trip with order/prefix and scope checks, no cross-provider/account reuse; reject missing required state. Version cassette keys by contract, provider/API/model/settings/capture policy; old cassettes readable as legacy only, not silently treated as typed evidence. Prevent repr/log/exception leakage and sanitise errors, not generated answer text. Raw is explicit opt-in and not included by default in exports.
- Runtime tests: missing executable, GUI app outside PATH, failed/interactive installer, permission refusal, wrong listener, remote reachable without CLI, two applications/endpoints, stale receipt/PID reuse, ambiguous process launch, stalled/partial downloads, inventory mismatch, cancellation, insufficient disk, catalogue failure and unavailable model. Tests use disposable paths and mock network unless separately gated.
- Consumer tests: same valid/invalid commands and game state; failed requests roll back or follow explicit existing policy, no reasoning-driven action, session v2/v3 reader compatibility, trace retention across all profiles; no provider-specific implementation in production BatLLM outside narrowly documented configuration mapping. Audit other actual consumers before removal.
- Run narrow tests then full pytest, ruff, mypy, package/build checks; default CI without live credentials or install/download side effects. Exercise optional SDK matrix with and without extras. BatLLM core/non-live/docs/packaging/research checks; native live runs separately authorised and recorded with versions, endpoint, model digest where obtainable, settings and limits. Fixtures establish protocol handling, not model cognitive faithfulness. Do not compare two nondeterministic live samples as a parser parity test.

## 6. Adversarial reviews and revisions

### Pass 1: attack the initial design internally

Initial draft: a boolean reasoning flag, a text field plus raw response, unified streaming, automatic installation, broad migration and provider support.

| Failure attempt | Revision retained in this plan |
| --- | --- |
| Boolean conflates generation, capture and logging; reasoning may exist without returned text. | Independent capture/native controls/raw/continuation/persistence and explicit status; no forced effort. |
| String-only reasoning cannot describe summaries, multiple blocks, opaque state or unknowns. | Typed reasoning parts and labels; preserve opaque state separately or reject unsupported continuation. |
| A string with a valid command can come from a truncated/refused/tool response. | Separate terminal outcomes and transport errors; only verified completed answer reaches parser. |
| New API breaks existing third-party providers, consumers and positional Response construction. | Opt-in typed contract on Client, optional structural capability, compatibility matrix and phased migration. |
| Streaming adapter secretly retries or completes early; raw response bypasses privacy. | One attempt, documented terminal boundary, explicit close/deadline and raw opt-in warning; privacy tests on all sinks. |
| Moving every model-related line removes consent and shutdown protections. | Move reusable mechanisms, preserve application policy and UI; owner/endpoint isolation; explicit destructive operations. |
| Full cloud and hardware programme blocks local migration. | Stage local path first, gate each future adapter, no new engine/framework. |

Pass 1 outcome: reject the initial design; retain the revised contract above. No runtime tests have been performed in this planning pass.

### Pass 2: try to eliminate the project and contract against upstream practice

Compared on 2026-12-03 against the primary references in section 7. Findings are design checks, not certification of all provider versions.

- Ollama already gives native separated answer and thinking and can expose model-defined controls. A Modelito regex parser or universal effort enum would be inferior and could mislabel default/lowest effort. Use native fields and verified capabilities; preserve protocol identity and no silent conversion to OpenAI-compatible routes.
- OpenAI Responses offers summaries and opaque context items, while the SDK has retries and per-operation timeouts by default. A single string reasoning abstraction, Chat Completions-only approach or SDK-default strict policy fails. Explicit API route, separate summary/usage/state, explicit no-retry, tested total deadlines and storage policy are mandatory. Do not claim raw private reasoning is available.
- Claude and Gemini distinguish summaries, signatures, omitted/redacted reasoning, and native multi-turn state. A portable text-only history is not native continuation; passing a summary in place of a signed block breaks or changes the experiment. Do not implement generic opaque reconstruction. Gate native continuation per adapter; keep text-only BatLLM semantics explicit. Model-dependent controls evolve, so do not hard-code model-family guesses.
- LiteLLM already normalises reasoning text and selected native thinking blocks, and AI SDK offers typed reasoning/content and streaming. A home-grown full provider framework is not justified. Reuse native SDKs and benchmark a representative mature adapter during phase 0/8 against the same fixtures (roles, settings, reasoning classification, terminal status, attempt count, context fidelity, error semantics, dependency cost). If it satisfies the contract more simply, delegate that adapter internally; Modelito's public provisioning/inference boundary stays. Do not install a gateway or rewrite Modelito merely for feature parity. Reject silent rounding/dropping of parameters for research calls. vLLM reasoning output depends on configured parser/template; generic compatible endpoint support is conditional.
- Privacy attack: disabling display does not stop collection, SDK debug logging, raw payload access or provider-side persistence. Separate these policies, disable content logging by default, ensure optional raw/continuation/cassette retention is explicit, and test every sink. Do not assert zero data retention from store=false or promise deletion/erasure of Python memory.
- Maintenance attack: a new facade that just wraps every old method without deleting any implementation increases complexity. Gate migration on inventory and observed code removal, not counts of features or files. Reject speculative support for extra local engines; use Ollama as portable baseline and evidence-driven additions. Reuse existing public data structures and deprecate only after consumer compatibility.

Pass 2 outcome: keep Modelito for its distinctive provisioning and integration role, not to compete with general-purpose LLM frameworks. Revised API deliberately exposes a small honest common contract and provider-native settings; it does not promise equivalent cognition, raw reasoning from hosted proprietary models, or native state transfer between providers. The initial proposal is defensible only under these restrictions. Remaining empirical risks: SDK cancellation/total deadline, platform installer behaviour, changing provider capability metadata, real model readiness/performance, and exact compatibility with legacy consumers. These are release gates, not claims solved by documentation.

## 7. References and implementation review inputs

Primary documentation reviewed on 2026-12-03 (recheck exact installed versions/models during implementation):
- [Ollama thinking](https://docs.ollama.com/capabilities/thinking) and [chat API](https://docs.ollama.com/api/chat).
- [OpenAI reasoning models](https://developers.openai.com/api/docs/guides/reasoning), [Responses API reference](https://developers.openai.com/api/reference/resources/responses/methods/create), [official Python SDK](https://github.com/openai/openai-python).
- [Anthropic thinking](https://platform.claude.com/docs/en/build-with-claude/thinking) and [extended thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking).
- [Gemini thinking](https://aistudio.google.com/docs/thinking) and [thought signatures](https://aistudio.google.com/docs/thought-signatures).
- [LiteLLM reasoning](https://docs.litellm.ai/docs/reasoning_content), [AI SDK reasoning](https://ai-sdk.dev/docs/ai-sdk-core/reasoning), [AI SDK generating text](https://ai-sdk.dev/docs/ai-sdk-core/generating-text), [vLLM reasoning outputs](https://docs.vllm.ai/en/latest/features/reasoning_outputs/).

## 8. Completion and next action

Plan only: no implementation, live provider invocation, native installation, dependency upgrade, tag, release or workshop fork in this change. Begin with unit 0's bounded consumer/API inventory and compatibility tests, then units 1–2. Update the parent issue with this document's link; keep BatLLM #75 dependent on the upstream work. Record exact verified revisions and test evidence in each implementation PR. Mark completed work only after independent remote verification and required checks. Preserve existing releases and research records. A future maintainer may change a proposed signature with an explicit reviewed rationale and compatible migration; the invariants above are the acceptance contract.
