# Official Ollama Python SDK comparison — 6 December 2026

## Scope and exact evidence

Required representative mature-adapter comparison for phase 0/8 of the
[consolidation plan](../IMPLEMENTATION-PLAN-2026-12-03.md), tracked in #27.
The official Ollama Python SDK is the direct mature reference for native
Ollama chat/generate. This is not an evaluation of hosted Responses adapters,
real model output, speed, server cancellation or installation.

- Modelito source base: `aa4112e0701c2918f7c66391a5e099d32a96f41b`.
- Harness revision: `b64b5a7536a4b4c178142e080f4752294986c3cf`;
  CI synthetic merge `ff5fec55cba20ce3778b599b86b8ffc7e5d3b1e7`.
  Both have identical tree `8a2b5e8e221af660cc21e8e9cda20c963cc7ed9c`.
- [Successful executed job](https://github.com/krahd/modelito/actions/runs/47607524151/job/145949440404).
  It recorded 30 paired observations and passed all Modelito contract
  assertions. [Machine-readable artifact](https://github.com/krahd/modelito/actions/runs/47607524151/artifacts/15969786859)
  (subject to GitHub retention); complete synthetic JSON also appears in
  the job log.
- Official [Ollama SDK 0.6.5](https://pypi.org/project/ollama/0.6.5/), released
  3 December 2026, official release commit
  [e49895cc](https://github.com/ollama/ollama-python/tree/e49895cccdcb4d97550563519482d78baadf2cbc).
  The wheel SHA-256
  `0f728db8cfe36eb84e7b0cecdc320033dd6a9ccd4444fd0fdb82fd06c07fca8c`
  matched the published digest in CI.
- Independent isolated virtual environment, Python 3.12/Linux. SDK direct
  requirements `httpx>=0.27`, `pydantic>=2.9`; installed versions
  httpx 0.29.0, pydantic 2.14.4. Transitive environment: annotated-types
  0.8.0, anyio 4.16.0, certifi 2026.11.20, httpcore 1.0.9, idna 3.21,
  pydantic-core 2.50.5, typing-inspection 0.4.5, typing-extensions 4.16.0
  (full pip freeze and pip check in the job log). Modelito core itself
  requires no runtime dependencies.

## Method

Both libraries contact a disposable real HTTP peer bound to numeric loopback.
The same semantic payload and the same response fixtures are used for each
route/mode: chat and generate, sync and stream. The chat context has four
role-preserving turns with whitespace and Unicode; generate has an exact
prompt. Both receive the same native generation options. Output uses
distinct Unicode thinking text and whitespace-bearing answer text. The
harness records wire payload, attempts, returned fields and exceptions.
No runtime or model is installed, no inference or paid account is contacted,
and no SDK dependency is added to Modelito.

The SDK observation aggregates native response frames only. This aggregation
is an audit convenience, **not** an SDK-implemented strict typed response
or a claim that SDK callers necessarily accept all returned values. The
SDK does expose separate answer and thinking fields, but leaves strict
validation and application-level disposition to the caller.

## Results

Four route/mode combinations per row, except trailing error (stream only).
In all successful controls both implementations preserved the answer and
thinking text; Modelito additionally classifies the exposed thinking as
trace. Both preserve the role sequence, whitespace, Unicode and three tested
generation options in outgoing payloads. SDK chat adds an empty tools list.
All exercised requests reached the peer exactly once, except Modelito's
preflight rejection of the invalid setting, which issued zero requests.

| Fixture | Modelito | Official SDK |
| --- | --- | --- |
| Valid stop (4) | Completed; separate trace; exact usage | Returns done=true, reason=stop; separate fields and usage |
| Length limit (4) | Incomplete, not eligible as completed | Returns done=true, reason=length; caller must classify |
| Wrong model (4) | BadResponseError | Returns differing model, done=true |
| Integer done=1 (4) | BadResponseError | Coerces done to true |
| Invalid string num_ctx (4) | ConfigurationError before request | Sends string to peer, returns normal response |
| HTTP 503 (4) | ProviderError | ResponseError |
| Missing terminal (4) | BadResponseError | Returns nonterminal response/iterator EOF |
| Trailing provider error (2) | ProviderError; no completed result | ResponseError when iterator consumed |

## Decision

Retain the existing strict native transport and typed validation for the local
release candidate. The official SDK provides useful native request/response
types, but direct substitution would leave the caller responsible for the
demonstrated preflight, type, identity and terminal checks; some response
coercion would already have occurred before strict validation. Wrapping it to
reconstruct the contract would not be a simpler implementation and would add
dependencies. Continue reusing the established helpers rather than creating a
second framework. This is a bounded architectural decision from these
fixtures, not a universal judgement about the SDK.

No native model, lifecycle, download, resource, GUI, performance or paid
Responses acceptance is established. Those gates and publication authorisation
remain separate. A later adapter version or changed contract can warrant
repeating the comparison. The reproducible workflow and harness are retained.
