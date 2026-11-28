# Stream and response contract audit — 27 November 2026

Verification of an external adversarial audit of revision `53a8ae2` (1.4.8),
followed by a repository audit of the same failure classes. Live checks used a
local Ollama 0.40.16 server.

## External findings

| Finding | Verdict | Evidence | Repair |
| --- | --- | --- | --- |
| Strict `_strict_summarize()` mixes `message.thinking` into `content` | Not present | Code reads `message.content` only; live `qwen3:30b` with `think: true` returned `'5'` | None needed |
| Strict raw streams end silently without `[DONE]` (Ollama and OpenAI-compatible) | Confirmed | EOF returned normally | Strict EOF before `[DONE]` raises `ModelitoBadResponseError` |
| Thinking-only native stream chunk without `content` rejected | Code path confirmed; not triggered by Ollama 0.40.16 | Live `/api/chat` and `/api/generate` thinking chunks carry `content: ""` / `response: ""` | Omitted text tolerated when `thinking` or `tool_calls` is present |
| `chat_json()` returns non-dict JSON | Confirmed | `[]` returned under a `dict` contract | `ValueError` for non-object JSON and non-text replies |
| Raw stream `error` events yielded as chunks | Confirmed | No `error` check in either raw reader | `ModelitoProviderError`, including SSE `event: error` |
| Strict raw completion accepts `{"choices": "invalid"}` | Confirmed | Only key presence checked | Non-empty list of objects required; `error` body is a provider error |
| SSE parsing incomplete | Confirmed | Comments raised in strict mode; multi-line data unsupported | Shared parser in `modelito/_sse.py` |

The BatLLM conclusion stands: none of these defects explains reasoning text in
BatLLM's non-streaming command path. Capture raw Ollama `thinking` and `content`
for one failing turn with the student's exact model and prompt.

## Additional defects found and repaired

- Non-strict streams in every provider appended deterministic fallback output
  after real output when the transport failed mid-stream.
- `OpenAICompatibleHTTPProvider.raw_stream()` silently dropped non-object events
  in strict mode.
- `OllamaProvider.raw_complete()` classified every transport failure as
  `ModelitoProviderError` (the `json_post` wrapper hid the cause) and retried
  strict POSTs up to three times.
- `OpenAIProvider` with the official SDK: `chat.completions.stream()` is a
  non-iterable context manager, so `raw_stream()` always failed in strict mode
  and `stream()` never streamed; `strict=True` did not apply to `summarize()` or
  `stream()` (the prompt was echoed as output); `list_models()` used the removed
  `Model.list()` API; an injected client was ignored without the SDK; an empty
  modern reply triggered a legacy-API request.
- `modelito-serve` POST routes returned 422 under real FastAPI because the
  `request` parameter was read as a query parameter; upstream stream failures
  were followed by `[DONE]` or became 200 responses with a broken body.
- `flatten_message_inputs()` converted `content: None` into the text `"None"`.
- `Client.__getattr__` recursed on `copy.copy()`; `MockProvider` rejected dict
  and string messages; `OllamaConnector` erased typed errors and lost generator
  input history in `acomplete()`.
- The Ollama integration test ran without `RUN_OLLAMA_INTEGRATION` and failed
  with HTTP 400 whenever a server was reachable but `OLLAMA_MODEL` was unset.

## Verification

- `tests/test_stream_contract_audit.py`: 60 regressions. Against the pre-repair
  code, 47 of the 56 that do not need the new `_sse` module fail; the other 9
  are positive controls (complete streams, pre-event fallback, valid objects).
- Full suite on Python 3.12 with and without the OpenAI SDK; ruff and mypy.
- Live Ollama 0.40.16: integration test with `gemma4:e2b`; thinking streams;
  raw stream/complete; missing-model and refused-connection classification.
- End-to-end `modelito-serve` through real FastAPI against a fake upstream that
  completes, truncates, or emits an error event mid-stream, and with the
  upstream down (503 JSON error).

## Not changed

- No API exposes Ollama's separate reasoning channel. Retrieving `thinking` and
  response metadata would be a public API addition, not a defect repair.
- `modelito-benchmark-local` still treats EOF as stream end; it measures
  latency and does not claim response completeness.
