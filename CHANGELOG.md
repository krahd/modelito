# Changelog

All notable changes to this project will be documented in this file.

## 1.5.2 - 2026-12-08

- Expose recognised OpenAI Responses error codes and observed HTTP status without returning provider messages. Surface exact model identity mismatches as a distinct typed error.

## 1.5.1 - 2026-12-08

- Ship the timeout catalogue in the source distribution and wheel. Verify that installed catalogue bytes match the release source.
- Preserve observed HTTP status in content-free hosted failure diagnostics. Local inference and runtime APIs retain their 1.5.0 contracts.

## 1.5.0 - 2026-12-08

- Add opt-in SQLite cassettes for portable typed responses and completed
  event streams, with separate raw and continuation controls.
- Add explicitly selected synchronous Anthropic Messages and Gemini
  GenerateContent text routes, with provider-labelled reasoning summaries.
- Verify two pinned official Ollama release installs and upgrades with a
  disposable native acceptance matrix; record an Apple Silicon benchmark
  with explicit reasoning control.
- macOS installer handoff remains user-mediated. The install-and-upgrade
  matrix covers private macOS and Linux installs and an unattended Windows
  installer. Interactive acceptance and live OpenAI Responses acceptance
  remain open.

- Add explicit local runtime start/attach, receipt inspection and conservative
  stop assessment. A separate read-only lifecycle snapshot keeps direct protocol
  evidence apart from ownership failures and preserves cancellation. Freeze
  checked loopback addresses, bypass ambient proxies,
  require actual connection refusal before a launch, and attribute readiness
  to the new child's exact process and listening socket. Keep failure cleanup
  separately bounded and report its outcome, including context-release errors.
  Atomic private receipts record provenance without claiming exclusive use;
  no established service is signalled. Windows uses native verified NTFS and
  ACL state for explicit lifecycle operations.

- Add a repeatable audit against the pinned actual Disk Organiser consumer,
  including its existing tests, SDK request/response behaviour and legacy
  helper call signatures. CI exercises the candidate with and without the
  consumer's optional HTTP fallback. Record existing default-dispatch and
  administration-target gaps without changing consumer source or release pins.

- Add read-only runtime inspection and explicit model preparation at one
  endpoint. Preserve unknown installation/ownership/readiness states, reject
  known remote aliases before warming, and verify one no-prompt warm-up within
  a shared deadline. Reject truncated declared HTTP bodies before accepting
  valid-looking JSON prefixes.

- Repair cross-platform explicit HTTP cancellation using bounded nonblocking
  socket waits, preserving partial writes and TLS/proxy handling without
  request replay. Legacy calls without a cancellation token retain their
  transport behaviour.

- Complete strict typed native Ollama generate and `Client.stream_events` with
  closeable event streams, separate answer/reasoning deltas, exact assembly and
  one verified final Response. Total deadlines include inspection, consumer
  pauses and cleanup; cancellation/cleanup failures cannot publish a result.
- Share typed synchronous/streaming native mapping and strict JSON parsing.
  Reject misplaced output channels and invalid explicit URL ports; dispose
  invalid third-party streams and preserve primary errors during cleanup.
  Legacy text/raw/serve/recording contracts remain available and tested.

- Add explicit native Ollama downloads and endpoint-bound inventory through
  `modelito.runtime.RuntimeManager`. Downloads have a total deadline, active
  cancellation, per-layer progress and terminal inventory verification, with
  no CLI requirement, redirect, fallback or automatic retry. Inventory retains
  reported remote-model metadata without treating presence as local weights.

- Add opt-in strict typed native Ollama chat on the existing `Client.chat`,
  preserving exact answer text and exposing separately captured thinking,
  completion, model and usage metadata. New capture options and event value
  types preserve legacy calls and the original Response positional fields.
- Validate typed request fidelity and explicit capabilities before generation;
  reject silently dropped configuration, malformed responses and ambiguous
  JSON. Native typed calls retain one generation attempt, a total deadline,
  configured token limits and the selected endpoint without redirects.
- Document the paired BatLLM candidate and API/consumer compatibility inventory.
  Consumer pins and ordinary installation defaults remain independently managed.

- Preserve explicit first `error` events in non-strict raw Ollama and
  OpenAI-compatible streams instead of returning fabricated fallback output.
  Pre-response transport failures retain the opt-in fallback.
- Close primed upstream streams on early response closure and ASGI disconnect.
  Cancellation during a synchronous worker read requests deferred cleanup,
  preserving cancellation without concurrently closing an executing generator.

## 1.4.9 - 2026-11-28

- Strict raw streams (`OllamaProvider`, `OpenAICompatibleHTTPProvider` and its
  presets) require `data: [DONE]`; end-of-file before it raises
  `ModelitoBadResponseError` instead of ending as a successful stream.
- In-stream `error` events and SSE `event: error` frames raise
  `ModelitoProviderError` instead of being yielded as ordinary chunks.
- Shared SSE parser: comments, `event`/`id`/`retry` fields, CRLF, multi-line
  `data`, strict UTF-8 decoding; newline-only event separation still accepted.
- Strict `raw_complete()` requires a non-empty `choices` list of objects and
  maps `error` bodies to `ModelitoProviderError`. Ollama's strict raw completion
  is single-attempt and classifies connection/timeout failures correctly
  (previously every transport failure surfaced as `ModelitoProviderError`).
- No stream (Ollama native/raw, OpenAI-compatible, OpenAI, Claude, Gemini,
  adapter) appends deterministic fallback output after real output was yielded;
  the failure is raised instead.
- Strict native Ollama streaming accepts thinking/tool-call chunks that omit
  `content` (Ollama 0.40.16 sends `content: ""`, which was already accepted).
- `OpenAIProvider`: streaming uses `chat.completions.create(stream=True)` with
  the official SDK (its `stream()` helper is not a chunk iterator, so raw and
  text streaming previously never streamed); `strict=True` now propagates
  errors from `summarize()`/`stream()` instead of echoing the prompt;
  `list_models()` uses `client.models.list()`; an injected client is used
  without the SDK installed; an empty reply no longer triggers a legacy retry.
- `Client.chat_json()` rejects valid JSON that is not an object. `Client` no
  longer recurses in `__getattr__` when copied or partially constructed.
- `modelito-serve`: POST routes bind the request correctly under real FastAPI
  (previously every chat/embeddings POST returned 422); mid-stream failures
  become an error event without `[DONE]`; pre-stream failures return JSON errors.
- `flatten_message_inputs()` maps `content: None` to `""` (not `"None"`), joins
  text content parts and accepts any mapping. `MockProvider` accepts all
  `MessageInput` forms. `OllamaConnector` preserves typed provider errors and
  records generator inputs in `acomplete()` history.
- The Ollama integration test requires `RUN_OLLAMA_INTEGRATION=1` and
  `OLLAMA_MODEL`; the self-hosted workflow sets both.

## 1.4.8 - 2026-10-29

- Validate Ollama warm-up completion, errors and model identity; never retry its
  timed-out POST. Empty warm-up text remains valid.
- Enforce total native HTTP deadlines across DNS wait, connection, TLS, headers
  and partial body/stream reads; close request sockets on expiry.
- Reject malformed explicit text/message fields in terminal streaming events.
- **Behaviour change:** generic startup no longer downloads models. Download
  remains an explicit caller action before warming a missing model.
- Validate readiness through `/api/version` within the remaining startup budget;
  keep liveness separate from readiness.
- Add BatLLM contract regressions and document the coordinated consumer migration.
  No public API expansion.

## 1.4.7 - 2026-10-26

- Preserve explicitly resolved Ollama endpoints across lifecycle, inventory,
  readiness and adapter operations. Lifecycle inspection/start/stop accept an
  effective configuration mapping without discovering another user config.
- **Behaviour change:** shutdown requires a persisted Modelito ownership receipt
  and matching process identity. External servers are preserved; global model
  unloading and arbitrary listener termination are removed. Optional `psutil`
  is required for ownership verification.
- Bound CLI operations and download progress, including blocked output reads.
  Explicitly closing a progress iterator or adapter stream reaps its child.
- Honour `settings["timeout"]` for strict summary/stream requests. Strict
  summaries disable automatic HTTP retries and require `done: true`.
- Validate strict response model identity; only omitted tags and `:latest` are
  treated as equivalent. This is consistency checking, not model authentication.
- Replace unsupported remote-list CLI flags and `/api/remote-models` probes with
  bounded HTTPS discovery from the official public library. Fetch/parse errors
  propagate instead of becoming successful empty catalogues. Discovery lists
  model families and depends on public HTML structure, not a stable API.
- Add endpoint, timeout, ownership, cancellation and remote-discovery regressions.
  Document lifecycle contracts and compatibility changes.

## 1.4.6 - 2026-10-22

- Fix Ollama summaries to force `stream: false`, preserve conversation roles,
  and pass generation settings including `temperature` and `num_ctx` in native
  `options`. Strict summaries and streams now both use the native API.
- **Behaviour change:** Ollama now defaults to `strict=True`. HTTP, model,
  decoding and malformed-response errors raise instead of silently trying the
  CLI or returning the input. Explicit `strict=False` retains legacy offline
  behaviour with a warning about lost roles/settings and synthetic output.
- Honour the configured request timeout; interrupted native streams raise
  without retrying or appending fallback text.
- Decode Ollama CLI output explicitly as UTF-8 for Windows accented text.
- Force synchronous raw completions to send `stream: false`.


- Added OpenAI-compatible raw passthrough support to `OllamaProvider` via Ollama's `/v1/chat/completions` endpoint.
- Added `OllamaProvider.raw_complete()` and `OllamaProvider.raw_stream()` for preserving raw OpenAI-compatible chat payloads, including tool-call metadata.
- Added tests for Ollama raw passthrough, including endpoint selection, stream parsing, payload immutability, strict malformed-event handling, fallback behaviour, and preservation of OpenAI-compatible generation fields.
- Updated raw fallback responses in `OpenAICompatibleHTTPProvider` to preserve the requested model.
- Updated documentation for Ollama raw passthrough, namespaced recording/replay helpers, and LiteLLM as a future optional adapter rather than a core dependency.

## 1.4.5 - 2026-05-19

- Python 3.10 test compatibility fixed by using `tomli` as fallback for `tomllib` (available from Python 3.11+).
- Model metadata registry made conservative and typed using frozen dataclass; stale entries removed/downgraded, modern model-family inference added.
- Model metadata helpers now exported from package root: `ModelMetadata`, `get_model_info`, `get_model_metadata`, `infer_model_metadata`.
- Model metadata inference no longer treats every `o...` model name as OpenAI; only `gpt-*` and known reasoning prefixes (`o1*`, `o3*`, `o4*`) infer OpenAI.
- README diagrams refactored to use standalone SVG assets in `docs/assets/` instead of raw inline SVG for improved GitHub rendering.
- Release workflow validated for trusted publishing; tag/version validation moved after Python setup.
- Validation completed: Python 3.10+ compatibility, linting, type checking, and test suite all pass.

## 1.4.3 - 2026-05-12

- Release metadata bump from `1.4.2` to `1.4.3`.
- Publish `v1.4.3` to PyPI.

## 1.4.2 - 2026-05-12

- Add `base_url` parameter to `OpenAIProvider` for local OpenAI-compatible server support (llama.cpp, vLLM, LM Studio, SGLang).
- Add `docs/local-openai-compatible.md` with configuration examples for each supported local server.
- Update README to clarify OpenAI provider supports local servers and link to new documentation.

## 1.4.1 - 2026-05-12

- Fix: correct Ollama endpoint routing for message-based requests. Route `/api/chat` for Message instances and `/api/generate` for prompt strings. Extract response fields correctly for each endpoint type.
- Audit remediation: reconciled dev dependencies, added provider extras (gemini, grok), tidied root docs, backfilled CHANGELOG for v1.0.7/v1.0.8, cleaned `.venv-test` from history, included httpx in the `ollama` extra, added `ARCHITECTURE.md`, and clarified Provider/Connector usage in README and examples.

## 1.4.0 - 2026-05-06

- Add `ensure_model_ready_detailed()` function with structured `ReadinessResult`
  return type for richer readiness diagnostics (success, phase, message, source,
  elapsed_seconds, error). Async wrapper `async_ensure_model_ready_detailed()`
  also available.
- Make `start_service()` warmup timeout configurable via `warmup_timeout`
  parameter (default: 30.0 seconds) and CLI `--warmup-timeout` argument.
- Document platform-specific installer policies in API reference: macOS prefers
  `brew`, Linux prefers `apt`, Windows prefers `choco`, with script-based fallbacks.
- Refactor `ensure_model_ready()` to delegate to `ensure_model_ready_detailed()`
  internally for code reuse and consistency.

## 1.3.0 - 2026-05-06

- Add first-class embedder runtime API with `Embedder` wrapper, embedder
  registry lookups, and `available_embedders()` client method.
- Add provider-agnostic transport/retry/error plumbing with normalized
  response envelopes, network error handling, and exponential backoff.
- Extend Ollama API surface with envelope-wrapped operation helpers for
  health checks, readiness probes, model listing, and lifecycle operations.
- Improve Ollama service diagnostics surface with progress-tracked model
  downloads and structured model lifecycle state polling.
- Normalize and validate all markdown and diagnostics for docs, README,
  release notes, and API reference.
- Update STATUS.md with visual architecture and flow diagrams.

## 1.2.2 - 2026-05-06

- Add a broader Ollama administration surface for local model operations.
- Add platform-aware install backend detection with `brew`, `apt`, and
  `choco` support plus script fallback.
- Add structured remote catalog, download lifecycle tracking, and explicit
  model readiness helpers for Ollama.
- Export and document the new Ollama admin helpers across the package root,
  API docs, install docs, and usage docs.
- Add focused unit coverage for the new Ollama administration helpers.
- Set `asyncio_default_fixture_loop_scope = function` in `pytest.ini` to
  remove the local `pytest-asyncio` deprecation warning.

## 1.2.1 - 2026-05-06

- Fix package version fallback to avoid stale runtime version reporting when
  metadata is unavailable.
- Export `estimate_remote_timeout_details` in package exports and align API
  documentation with implementation.
- Fix `OllamaConnector` usage examples in docs to reflect current constructor
  signature.
- Fix mypy typing issue in `modelito/normalization.py`.
- Normalize changelog/release documentation and mark historical v1.0.3 release
  docs as archived records.
- Update project status reporting with comprehensive audit remediation results.

## 1.2.0 - 2026-05-06

- Current package metadata version in `pyproject.toml`.
- Runtime and docs consistency audit completed; release history normalization
  initiated for maintainability.

## 1.0.8 - 2026-04-22

- Stability and compatibility fixes for Ollama provider.
- Integration test improvements and edge-case handling.

## 1.0.7 - 2026-04-21

- Provider protocol refinements and documentation improvements.
- Enhanced streaming support across providers.

## 1.0.6 - 2026-04-21

- Fix: resolve stray git-merge conflict markers that caused import-time
  `SyntaxError`s.
- Fix: restore `estimate_remote_timeout` behavior and include
  `matched_model_override` in diagnostic details.
- Docs: document the `with_source` argument and diagnostic tuple behavior.

## 1.0.5 - 2026-04-21

- Version bump and release notes placeholder.

## 1.0.0 - 2026-04-19

- Major release: break compatibility in favor of a cleaner, modern API.
- Add typed `Message`/`Response` dataclasses and expanded provider Protocols.
- Streaming `stream()` surface implemented for OpenAI, Claude, Gemini, Ollama, and Grok.
- SDK-aware integrations for OpenAI (async/streaming/embed), Claude and Gemini.
- Ollama HTTP streaming implemented with robust fallback behavior.
- Integration tests added (gated by environment variables).
- CI/type/lint updates and general cleanup.

## 0.2.2 - 2026-04-18

- Bump version to 0.2.2.
- All tests passing (24 passed, 1 skipped).

## v0.1.3 - 2026-04-18

- Merge `fix/ollama-compat`: Ollama compatibility improvements (CLI fallback, improved `list_models`).
- Documentation: update `README.md` and `docs/USAGE.md` with clearer overview and quickstart.
- Chore: small post-merge fix to `modelito/ollama.py`.

## 0.2.0 - Unreleased

- Export fixes and API consistency (`install_service`, `ensure_ollama_running_verbose`).
- `OllamaProvider` now attempts to use the local Ollama HTTP API when available and falls back to a deterministic shim.
- `OllamaProvider` now attempts to use the local Ollama HTTP API when available and falls back to the Ollama CLI (when present) before using a deterministic shim.
- Add unit tests covering SDK detection for `OpenAIProvider`, `ClaudeProvider`, `GeminiProvider`, and `OllamaProvider`.
- CI workflow updated to run package tests only for more stable runs.
- Documentation and README updated to reflect a production-ready library and optional extras.

## 0.1.0 - Unreleased

- Initial extraction of core helpers: tokenizer, timeout, connector, config, ollama_service
- Add tests, CI, and publish workflow

## 0.1.1 - Release

- Add packaging metadata and setuptools discovery in `pyproject.toml`
- Export runtime `__version__` from the package
- Build wheel and sdist artifacts
- Add concise usage docs and install/build instructions

## Notes

- Historical entries between `1.0.6` and `1.2.0` are being backfilled from
  release records as available.
