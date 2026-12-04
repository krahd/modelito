# Unit 0: inference API and consumer compatibility inventory

Review date: 4 December 2026. Scope: the first paired synchronous inference
candidate, units 0/1/2a/5a of the
[accepted implementation plan](../IMPLEMENTATION-PLAN-2026-12-03.md).

This pinned inventory records the first synchronous milestone. The subsequent
unit-2b generate/event-stream contract is maintained in
[TYPED-CHAT.md](../TYPED-CHAT.md); the original scope and verification below
remain historical evidence for the first milestone.

This inventory covers inspected sources in the two project repositories. It
does not claim to discover every downstream user of the public package.
Candidate changes were reviewed against these pinned planning baselines:

| Repository | Baseline revision | Role |
| --- | --- | --- |
| Modelito | `f842323b58c6cc247ee57250c8b2d959072f2694` | Canonical merge of planning PR #28 and existing library contracts. |
| BatLLM | `da348a4eca63e3b36c35bb0637432806755edbd0` | Canonical merge of planning PR #76 and published-package application baseline. |

The review began at planning commits
`c01b9abfac11ebd5531a588a975c79ba91953b4a` and
`614637766d75c6bb4afa2e8c95c3a9ebaa49f6ea`, respectively. Each canonical merge
has an identical tree to its corresponding planning commit; this was checked
with `git diff` before recording the merged baselines.

The candidate adds opt-in behaviour. Modelito package metadata remains `1.4.9`;
BatLLM's published dependency and Homebrew requirement remain `modelito==1.4.9`.
An editable candidate bearing that version is not evidence that the published
wheel contains the new API. Preserve source revision and installation origin
in validation records. The application defaults remain on its existing
released-package path until a separately verified release and dependency
change are approved.

## API decisions

The detailed candidate API is maintained in [TYPED-CHAT.md](../TYPED-CHAT.md).

| Boundary | Retained decision | Evidence / coverage |
| --- | --- | --- |
| Existing `Client.chat(messages, settings=None)` | Keep positional arguments and legacy dispatch. Keyword-only `options=ChatOptions()` selects typed behaviour; `None` remains legacy. | `modelito/client.py`; `tests/test_client.py`, `tests/test_client_json.py`, `tests/test_typed_chat_contract.py`. |
| Provider duck typing | Separate `TypedChatProvider` marker/method; do not alter legacy provider signatures or infer support solely from method existence. | `modelito/provider.py`, `provider_registry.py`; direct, registered, unsupported and forwarding-proxy fixtures. |
| Explicit strict configuration | Retain caller intent before constructor filtering. Reject explicit non-strict mode on typed use; omitted legacy defaults are not caller intent. | Registry and Client provenance fixtures, including copy/pickle behaviour. |
| Ignored settings | Preserve legacy filtering but reject filtered or unapplied significant constructor settings on typed use. A failed constructor is called once. | Registered third-party and directly supplied instance fixtures. |
| Message fidelity | Preserve exact roles, order, text and one-shot iterables; reject unsupported semantic fields before inference. | `modelito/messages.py`; malformed, multimodal, tool-history and exact-Unicode fixtures. |
| `Response` | Retain original first six positional fields. Append typed parts, status, counts, identity and opt-in capture with safe legacy defaults. | Positional construction and capture/shape validation fixtures. |
| Event values | Define the frozen `AnswerDelta`, `ReasoningDelta`, `ChatFinished` union with fixed tags and validated field shapes. Defer stream lifecycle/dispatch to unit 2b. | `modelito/messages.py`, public exports, `tests/test_chat_events.py`; no `Client.stream_events` capability claimed. |
| Legacy serialisation | Existing cassette serialisation uses explicit old fields. Generic dataclass serialisation includes appended fields and is not a privacy/export contract. | `modelito/recording.py`, `modelito/normalization.py`, `tests/test_recording_provider.py`. |
| Native protocol | Use `/api/chat`; preserve requested model, native roles, native settings and explicit deadline. Never route a typed failure through CLI/mock/compatible HTTP. | `modelito/ollama.py`, `tests/test_ollama_typed_chat.py`. |
| BatLLM token limit | Preserve the existing flat `max_tokens` alias as native `num_predict`; reject conflicting explicit limits. | Native mapping fixtures and the paired configured desktop token-limit test. |
| Completion versus command validity | Provider status determines answer eligibility; BatLLM's existing parser determines command validity. Reasoning never enters that parser. | Native terminal fixtures and paired BatLLM gameplay fixtures. |
| Retry ownership | One generation attempt per Modelito call. Desktop and research retain their different explicit retry policies. | Counted loopback requests, timeout and malformed-response fixtures. |

## Modelito consumers

| Consumer / surface | Current behaviour | Candidate treatment |
| --- | --- | --- |
| `Client.summarize`, `Client.stream` | Legacy text APIs; stream may use its established fallback for providers without a stream method. | Unchanged. Neither is evidence of strict typed event support. |
| `Client.chat_json`, `Client.chat_parsed` | Legacy structured-output setting injection, extraction and validation. | Unchanged; no implicit selection of typed chat or native constrained decoding. |
| Existing provider `chat` methods | OpenAI, Claude, compatible HTTP and mock implementations return legacy `Response` values. | Continue working with default `status="unknown"`; no typed capability advertised for them. |
| `modelito.connector.OllamaConnector` | Manages text histories, calls `provider.summarize`, wraps text in `Response`; has sync/async helpers. | Remains a legacy consumer. Its existing use of a dataclass is distinct from the new strict contract. |
| `RecordingProvider` | Normalises legacy inputs and records `summarize`/`chat` results using a fixed field subset; `__getattr__` forwards other attributes. | Typed proxy forwarding is blocked. No typed cassette schema or capture policy has been implemented. |
| `ReplayProvider` | Reconstructs old responses from cassettes; legacy matching/hash behaviour remains supported. | New statuses default to unknown. Old cassettes cannot certify completion, reasoning capture, or current typed provenance. |
| `modelito.serve` | Prefers `raw_complete`/`raw_stream`; fallback uses legacy `Client.chat`/`stream` and explicit legacy response fields. | Raw routing and serving behaviour remain unchanged. Tests: `tests/test_serve.py`, `tests/test_raw_passthrough.py`. |
| `local_runtime.local_client`, profiles and registry | Select runtime/provider/model and construct the ordinary Client. | Selection is not a typed opt-in. A later explicit typed call requires the selected provider's advertised capability. |
| Readiness, metadata, embeddings and async helpers | Capability-specific operations with their existing contracts. | No added generation probe, mandatory SDK, or automatic typed conversion. |
| Examples and scripts | Mostly call `summarize`, text `stream`, or legacy `chat`. | Existing examples remain compatible; the new example explicitly requires candidate source and an existing model. |

The relevant regression files also include `tests/test_connector.py`,
`tests/test_local_runtime.py`, `tests/test_local_runtime_edge_cases.py`,
`tests/test_mock_provider.py`, `tests/test_normalization.py`, and
`tests/test_import_modelito.py`. Supporting these consumers does not require
expanding their interfaces in the first milestone.

## BatLLM consumers and preserved semantics

The source paths in this section are relative to the BatLLM repository.

| Path / consumer | Existing responsibility | Candidate boundary |
| --- | --- | --- |
| `src/llm/chat.py` | Shared local inference configuration for desktop, research and configurator use; native timeout/options preparation. | `typed_inference=False` preserves published 1.4.9 behaviour. Explicit `True` uses Modelito Client/ChatOptions and returns its Response. Capture requires explicit typed selection; no legacy fallback when the candidate API is absent. |
| `src/game/ollama_connector.py` | Desktop prompt construction, shared/independent histories, augmentation, request attempts and rollback. | Accept only completed typed answers; retain exact text in opted-in diagnostics and trim the desktop history/parser view as before. |
| `src/game/research_runtime.py` | Headless game execution, request records, privacy modes, attempt count, command grounding and v3 verification. | Accept only completed typed answers; retain exact answer text in research history and apply the established export privacy policy. |
| `src/game/replay_engine.py`, `src/game/bot.py` | Command grammar and state transition semantics. | Unchanged. Whitespace/case handling, numeric arguments and shield forms stay application-owned. |
| `src/game/session_schema.py`, `src/game/session_v3.py`, `src/game/trace_contract.py` | v2/v3 schema, retention and verification contracts. | Unchanged export schemas. Reasoning, raw payload and new response metadata are not inserted into standard exports. |
| `src/configs/configurator.py` | Configuration UI, short inference checks and legacy `stream_text` use. | Existing calls remain legacy; candidate typed streaming fails explicitly. |
| `src/llm/service.py`, `src/view/ollama_config_screen.py` | Runtime management, model operations, user confirmation and UI threading. | Separate management migration; do not describe these implementations as removed by inference work. |

The desktop retries a timeout once, for at most two requests, and rolls back the
failed user message. It does not retry a typed non-answer or an arbitrary
provider error. The research runtime retains its existing default of two
attempts for any invocation exception, including typed non-answer rejection.
Each attempt receives the same request/history snapshot. A completed prose
answer may still be an invalid command; grammar rejection is not an inference
retry. Existing cancellation rollback remains application-owned.

The independent-context and prompt-augmentation flags remain separate. Both
values of each flag are exercised together. They do not select separate
providers, add instructions to previously empty non-augmented files, append
reasoning to history, or create native provider continuation.

### Diagnostics and privacy boundary

The first candidate exposes only explicitly requested, in-memory diagnostic
access to the latest Modelito response. This is not a persisted diagnostic
format, an automatic UI display, or a per-attempt audit history. Failure must
clear stale diagnostic state. A later turn may replace the latest response.

The accepted policy forbids exposing readable reasoning or raw text through
diagnostics in redacted/hashed research profiles. Full-profile readable capture
and diagnostic retention require explicit opt-in. The Modelito research client
exposes read-only capture settings. A non-full runtime rejects readable capture,
diagnostic retention, or pre-existing retained diagnostic state at construction,
before inference. Paired tests cover this conflict and absence of diagnostic
state under non-full profiles as well as clean exports.

No persisted diagnostic schema is introduced here. Before adding persistence,
define a separate versioned record, session/play/request/attempt linkage,
provider/API/model/adapter provenance, capture state, and explicit retention
profile. Do not serialise a Response directly into v2/v3 or treat a latest-only
in-memory object as detailed evidence for all attempts. Existing aggregate
attempt counts in v3 remain unchanged.

## Runtime consolidation inventory for subsequent units

Reusable mechanisms still present in BatLLM include executable detection,
installation/startup, preload, ownership receipts, direct SDK pull/delete/unload,
and model catalogue/timeout glue. The configurator and model screen both
consume download progress. At the inspected baseline their consumers can treat
iterator exhaustion as success, while a stalled SDK iterator can prevent a
deadline check from running. Modelito's legacy CLI download helpers also have
different progress units and local-binary/fallback assumptions.

These findings require a verified, endpoint-bound runtime operation before
replacement, followed by actual removal of the duplicate application mechanism.
Keep application identity, confirmations, preferences, UI scheduling and research
policy in BatLLM. Relevant fixtures include BatLLM
`src/tests/test_adversarial_audit.py`, `test_post_merge_repairs.py`,
`test_ollama_config_screen_logic.py`, and Modelito's service/admin/lifecycle tests.
The proposed strict runtime work is separate from this inference milestone and
is not described as released or merged here.

## Packaging, SDKs and validation

Modelito `pyproject.toml` has no mandatory dependencies. Hosted SDKs, HTTP,
Ollama helpers, serving and tokenisation remain optional extras. Its CI declares
Python 3.10, 3.11 and 3.12 tests, lint/type checks, and separate gated Ollama
integration work. The BatLLM requirement remains `modelito==1.4.9`; its ordinary
CI runs the isolated non-live suite, with additional research checks. Candidate
paired tests skip when ChatOptions is absent, so passing released-package CI
alone is not evidence that the candidate integration ran.

The inspected Modelito validation environment on this review date used Python
3.12.16, `pytest 9.2.0`, `ruff 0.17.6`, `mypy 2.4.1`, `httpx 0.29.0`,
`psutil 7.2.2`, and `openai 3.63.0`. Anthropic, google-generativeai and xai-sdk
were not installed in that environment. This is a recorded environment, not an
exhaustive optional-SDK support matrix or a claim that hosted inference ran.

| Evidence | What it establishes | What it does not establish |
| --- | --- | --- |
| `tests/test_typed_chat_contract.py` | Public shape, fidelity, explicit capabilities, strict provenance, capture validation and legacy compatibility. | Native server/model behaviour. |
| `tests/test_chat_events.py` | Frozen tagged event values, exact text, classification, indices and final-response type. | Implemented streaming, assembly, cancellation, terminal/deadline semantics, or provider event parity. |
| `tests/test_ollama_typed_chat.py` | Native mapping, malformed/terminal outcomes, settings checks, deadlines and counted requests against deterministic fixtures. | Live Ollama version/model acceptance. |
| BatLLM `src/tests/test_typed_modelito_integration.py` | Real Modelito HTTP calls to a disposable loopback server, traversing desktop/research consumers, unchanged parser/history/retry/export semantics. | Actual model reasoning, a real classroom failure, or production readiness by itself. |
| Existing package/application non-live suites | Regression coverage on the installed source and selected environment. | Every Python/platform/optional-SDK combination unless those jobs actually ran. |
| Separately authorised existing-model native smoke | Empirical result for the recorded endpoint/runtime/model/settings and source revisions. | Universal model behaviour, reasoning faithfulness, or equality of two nondeterministic samples. |

Focused unit-1 verification at review ran 195 event/contract/client/recording/
mock/normalisation tests successfully. The typed contract file contains 58
passing cases and event-value fixtures contain 30. Current full-suite, build,
static-check and paired application results
belong in [STATUS.md](../../STATUS.md) and the implementation PR; do not infer
them from this inventory. No live native acceptance is claimed by this document.

Remaining gates include the recorded native acceptance, candidate and released
package compatibility runs, the CI platform/version matrix, explicit release
approval before changing dependency pins, and separately bounded implementation
of streaming/generate, management, and later provider/cassette capabilities.
