# Strict typed inference: native chat, generate and event streams

Modelito provides strict typed native Ollama chat and generation, with
synchronous and streamed responses. The
[consolidation plan](IMPLEMENTATION-PLAN-2026-12-03.md) tracks the work.
The [compatibility inventory](audits/INFERENCE-COMPATIBILITY-2026-12-04.md)
identifies existing consumers and validation boundaries.

The explicit hosted routes provide synchronous typed chat. See the
[OpenAI Responses contract](RESPONSES-CLIENT-CANDIDATE.md) and the
Anthropic Messages and Gemini GenerateContent contracts below. Legacy
provider calls remain available.

## Selecting the contract

```python
from modelito import ChatOptions, Client, Message

client = Client(
    provider="ollama",
    model="installed-model:tag",  # Select an already installed model explicitly.
    host="http://127.0.0.1",
    port=11434,
    timeout=30.0,
    strict=True,
)
response = client.chat(
    [Message("user", "Your prompt")],
    settings={"num_predict": 64},
    options=ChatOptions(capture_reasoning=True),
)

if response.status == "completed":
    answer = response.text
else:
    outcome = response.status
```

The example requires Modelito 1.5.0 and an existing reachable
Ollama server/model. It does not install, start, download, or change the model.

The public synchronous signature is:

```python
def chat(self, messages, settings=None, *, options=None) -> Response: ...
```

| Invocation | Dispatch |
| --- | --- |
| `chat(messages)` or `chat(messages, settings)` | Existing provider `chat` or legacy `summarize` wrapper. |
| `chat(messages, options=None)` | Same legacy behaviour. |
| `chat(messages, options=ChatOptions())` | Strict typed adapter, with answer-only capture. |
| `chat(messages, options=ChatOptions(capture_reasoning=True))` | Same typed generation route, with readable native reasoning exposed when returned. |

`ChatOptions` is a frozen, dependency-free dataclass. Each field requires an
actual boolean and defaults to `False`:

| Option | Meaning |
| --- | --- |
| `capture_reasoning` | Expose separately returned readable reasoning parts. It does not request more computation, disable thinking, or guarantee a readable result. |
| `capture_raw` | Retain the native response payload in `Response.raw`. This may contain reasoning or other sensitive generated content even when `capture_reasoning=False`. |
| `capture_continuation` | Request an explicitly supported opaque continuation workflow. The initial Ollama adapter rejects this before inference. |

Capture, native generation controls, application display, and persistence are
independent decisions. Ordinary Client calls keep captured responses in memory.
A caller can explicitly wrap a Client to record typed test fixtures.

## Request fidelity

The typed text-only input accepts an iterable of:

- `Message(role="user", content="text")`, with `name=None` and `metadata=None`;
- mappings containing exactly `role` and `content`;
- strings, as the documented shorthand for a `user` message.

Explicit roles must be exactly `system`, `user`, or `assistant`. Content must
be a string. Role, message order, Unicode, whitespace, and text are preserved.
The input iterable is consumed once. Settings are copied before adapter use.

A missing role, extra mapping field, non-string content, tool-call history,
multimodal part, or populated `Message.name`/`metadata` fails before inference.
Even an empty `images`, `tool_calls`, or metadata field is not silently removed.
A `Message` subclass or a base instance carrying additional attributes is also
rejected: extension fields cannot disappear during text-only conversion.
A top-level string is not a message collection: use `["text"]`. Empty histories
explicitly select the native generate route described below.
`flatten_message_inputs()` retains its legacy behaviour and is not used as the
typed request validator.

### Native generate

An empty typed history selects `/api/generate`, preserving the legacy
empty-history routing rule. A nonempty history always selects `/api/chat` and
is never flattened into a prompt. Supply the native generate prompt explicitly:

```python
response = client.chat(
    [],
    settings={"prompt": "Continue this text", "num_predict": 64},
    options=ChatOptions(capture_reasoning=True),
)
```

The prompt defaults to the empty string. Generate also accepts string `system`
and `suffix` controls, and boolean `raw`; these controls are rejected on the
chat route. Native `raw` changes prompt templating and is independent of
`ChatOptions.capture_raw`, which controls response retention. Images, token
context continuation, and tool settings remain unsupported in this text-only
workflow. A load-only response with native reason `load` remains an unknown
terminal outcome; it is not promoted to an executable answer.

### Configuration and capabilities

```python
from modelito import get_provider_capabilities

assert get_provider_capabilities("ollama") == frozenset({
    "typed_chat", "typed_generate", "typed_stream",
})
assert get_provider_capabilities("openai-responses") == frozenset({"typed_chat"})
```

This is adapter capability inspection without provider construction or a
generation request. It does not certify a particular model, server version,
reasoning control or exposed channel. Hosted typed routes require explicit
provider selection, credentials, model, deadline and output-token budget.

Typed chat dispatch requires an explicitly declared `supports_typed_chat =
True` marker and a callable adapter method. Event streaming uses its separate
`supports_typed_stream = True` marker and `stream_typed` method. A proxy's `__getattr__` forwarding
does not opt the proxy in. Unsupported routes fail before generation, with no
legacy fallback or second generation.

An explicitly supplied `strict=False` conflicts with typed mode. Caller intent
is retained before registry filtering; a third-party provider's *omitted*
legacy default of `strict=False` does not by itself prevent an independently
strict typed implementation. The Ollama adapter requires its strict mode.
Constructor settings discarded by registry filtering, or unapplied settings
passed alongside an already constructed provider, also prevent typed use.
Legacy construction/filtering remains available for legacy calls. Constructors
accepting arbitrary `**kwargs` must themselves reject settings their typed
adapter cannot honour.

### Native Ollama controls

The synchronous adapter sends one generation request to the selected native
route with `stream: false`; event streaming sends `stream: true`.
It preserves an explicit model and the exact validated history. It does not
switch to `/v1/chat/completions`, the CLI, a mock provider, or a second model.

Supported native generation settings may be supplied flat or in
`settings["options"]`. Conflicting duplicate values and unsupported names fail
before inference; the typed path does not provide the legacy arbitrary-options
escape hatch. The established flat `max_tokens` alias maps to native
`num_predict`; disagreeing values supplied together fail before inference.
Native `format` is an explicit caller choice, never an implicit
command-grammar change. Tool requests are unsupported. The source of truth for
the accepted setting set and value checks is
[`OllamaProvider._typed_payload`](../modelito/ollama.py). An explicit `stream`
setting must match the selected method; it cannot switch contracts.

`settings["timeout"]` overrides the constructor timeout and must be a finite
positive number. The monotonic budget covers capability inspection when
requested, the generation transport, and terminal response validation. A lazy
stream starts this budget on first iteration and includes consumer pauses. No
automatic transport retry occurs within one typed call. Application retries
are separate, counted calls.

Reasoning capture alone does not add a `think` control. An explicit native
`think` setting triggers read-only `/api/show` inspection before generation.
Returned capability evidence is recorded in
`response.provider_metadata["thinking_control"]`. Missing capability metadata
is reported as unknown, not proof that the requested setting took effect.
Verified unsupported controls are rejected. A false or minimum-effort control
must not be described as disabling reasoning without model-specific evidence.

### Optional bounded native stream profile (candidate)

Consumers with independent local execution policies can pass
`OllamaStreamLimits(max_wire_bytes, max_event_bytes, max_events,
max_text_bytes, max_output_tokens)` directly to
`OllamaProvider.stream_typed(..., options=ChatOptions(...), limits=limits)`.
It is additive; the generic Client/legacy contract is unchanged. The existing
native transport and stream parser are reused, with proxies and redirects
disabled, bounded thinking inspection, a positive explicit `num_predict`,
exact reported model/assistant role, no remote or tool channels, a complete
newline-terminated record for every event, bounded HTTP body/record/text
counts (including uncaptured reasoning), no trailing body bytes, and
terminal stop/length plus observed usage within the requested budget.
Validated native terminal metrics are retained in provider metadata.
Provisional deltas never establish completion. Cancellation remains
client-side evidence only. This does not authenticate a listener, freeze
the model store, or replace an external operator policy or sandbox.

## Response fields

The existing `Response` remains the return type. Its first six positional fields
retain their order: `text`, `raw`, `model`, `finish_reason`, `tokens_in`, and
`tokens_out`. New fields are appended with compatibility defaults.

| Field | Typed meaning |
| --- | --- |
| `text` | Exact answer-channel text; no trimming, case conversion, regex splitting, or reasoning concatenation. |
| `answer_parts` | Ordered tuple of `AnswerPart(text, block_index=0, source_id=None)`. Concatenating part text without separators equals `text`. |
| `reasoning_parts` | Ordered tuple of `ReasoningPart(kind, text, block_index=0, source_id=None)`. Kinds are `trace`, `summary`, or `unclassified`. |
| `reasoning_text` | Read-only concatenation of captured nonempty reasoning parts without inserted characters; `None` when none is available. Use the parts when classification and boundaries matter. |
| `reasoning_status` | Capture/availability state from the table below; legacy default `unknown`. |
| `status` | Terminal outcome from the table below; legacy default `unknown`. |
| `finish_reason` | Unmodified native completion reason or `None`. |
| `model`, `requested_model` | Reported model and explicitly requested model. Ollama validates identity, allowing only omitted-tag versus `:latest` equivalence. |
| `tokens_in`, `tokens_out`, `reasoning_tokens` | Nonnegative provider-reported counts, or `None` when unreported. Zero is an observed value, not an unknown. |
| `provider`, `api_family`, `adapter_version` | Provider `ollama`; native chat uses `ollama-chat` / `ollama-native-chat-v1`, and native generate uses `ollama-generate` / `ollama-native-generate-v1`. |
| `request_id` | Safe provider request identifier when available; the initial Ollama mapping leaves it `None`. |
| `provider_metadata` | Adapter-specific structured evidence, currently including explicit thinking-control inspection when requested. |
| `raw` | `None` by default; opted-in native JSON payload for sync, or ordered native event payloads for a stream. Neither representation is wire bytes or HTTP headers. |
| `continuation` | `None` for this unsupported native-continuation workflow. |

Parts and options are frozen. `Response` remains mutable for compatibility.
The typed boundary validates the adapter result, including part/text agreement,
capture policy, statuses, metadata shapes, and usage counts. Ordinary answer
text remains visible in the legacy-style `Response` representation; raw,
reasoning, continuation, and provider metadata are excluded from that
representation. This is not a sanitiser for arbitrary logging or serialisation.
In particular, `dataclasses.asdict(response)` includes appended fields; export
code must choose its own explicit schema and retention policy.

### Outcomes

| Status | Application interpretation | Initial Ollama mapping |
| --- | --- | --- |
| `completed` | Eligible answer channel; an application still validates its own grammar. | `done=True`, reason `stop`, nonempty answer, no tool request. |
| `incomplete` | Provider declared an incomplete generation; not an executable command. | Reason `length`; this takes precedence over accompanying text or tool blocks. |
| `tool_call` | Provider requested a tool; no automatic execution. | Nonempty native tool-call list, unless the length rule applies. |
| `no_answer` | Verified terminal result without an answer. | Reason `stop`, empty answer, no tool request. |
| `refused` | Explicit, documented provider refusal signal. | No refusal-signal mapping is advertised in this adapter. |
| `unknown` | Terminal semantics are not sufficiently classified for normal execution. | Missing or unrecognised completion reason, unless the tool rule applies. |

A prose refusal in ordinary answer content remains ordinary answer content.
Likewise, a literal `<think>...</think>` string in the answer remains unchanged.
Missing terminal completion, malformed fields, model mismatch, invalid JSON,
transport failure, and deadline expiry raise errors; they are not converted
into successful `incomplete` responses.

| Reasoning status | Meaning |
| --- | --- |
| `not_requested` | Readable reasoning capture was not selected. It says nothing about computation. |
| `available` | At least one readable nonempty part was captured. |
| `not_returned` | Capture was selected, but no readable reasoning was returned. |
| `unsupported` | An adapter has verified that this exposure is unsupported. |
| `opaque_only` | Only opaque native reasoning state was observed. |
| `unknown` | Unclassified or legacy path; no support claim. |

Native chat `message.thinking`, or generate `thinking`, becomes an exposed
`trace`, not a reconstruction of private thought. Empty or absent thinking with capture enabled yields
`not_returned`. Ollama `prompt_eval_count` and `eval_count` populate input/output
counts; the adapter does not infer a separate reasoning-token count or add
estimated reasoning usage to output usage.

## Adapter extension and unsupported surfaces

A separately verified provider may implement the structural
`TypedChatProvider` contract:

```python
supports_typed_chat = True

def chat_typed(self, messages, settings=None, *, options: ChatOptions) -> Response:
    ...
```

The implementation must preserve supported semantics or reject the request
before inference, enforce its own strict policy, map provider outcomes
honestly, honour capture choices, and perform no hidden retry/fallback. The
shared validation does not turn a legacy shim into a verified typed adapter.

## Streaming and lifecycle

```python
from modelito import ChatFinished

response = None
with client.stream_events(
    [Message("user", "Your prompt")],
    options=ChatOptions(capture_reasoning=True),
) as events:
    for event in events:
        if isinstance(event, ChatFinished):
            response = event.response

if response is not None and response.status == "completed":
    answer = response.text
```

`Client.stream_events(messages, settings=None, *, options=None)` is always
strict typed streaming; `None` means default `ChatOptions`. It validates the
request and capability eagerly, but the native HTTP request starts only when
the returned `ChatEventStream` is advanced. Closing it before the first read
makes no request. Endpoint, requested model, messages and settings are captured
when the stream is prepared.

The stream is a single-use synchronous iterator and context manager. Use the
context manager, or call `close()` on every early exit. One consumer may advance
it; another thread may close it to interrupt a stalled connection, capability
inspection, or read. Client-side closure reports `server_cancellation="unknown"`;
it does not confirm that a remote server stopped processing.

The closed public `ChatEvent` union consists of:


| Frozen type | Fixed `kind` | Fields |
| --- | --- | --- |
| `AnswerDelta(sequence, text, block_index=0, source_id=None)` | `answer_delta` | Provisional exact answer text and logical block identity. |
| `ReasoningDelta(sequence, text, reasoning_kind, block_index=0, source_id=None)` | `reasoning_delta` | Provisional separately classified reasoning text and logical block identity. |
| `ChatFinished(sequence, response)` | `finished` | The assembled `Response` at a verified terminal boundary. |

All four names are exported from `modelito`. Sequence and block index require
nonnegative integers, excluding booleans; text, source ID and reasoning
classification are validated without coercion. Tags cannot be chosen by the
caller. Event representations omit text and the final response. The final
event requires a `Response`; freezing the event does not make that existing
mutable response deeply immutable.

The constructors validate data shape. `ChatEventStream` additionally validates
contiguous observable event sequence numbers beginning at zero, stable block
identity/classification, capture policy, and agreement between streamed parts
and the final response. Native Ollama has one answer field and one thinking
field; each channel uses logical block index zero. Fragment text is appended
exactly once. Repeated text is not guessed to be a cumulative snapshot. Within
one native object, observable fields follow their received field order; that
ordering makes no claim about internal reasoning chronology.

Only nonempty captured text produces a delta. Reasoning capture off emits no
reasoning deltas. Metadata-only native frames emit no text events, while terminal
usage and outcome still populate the final result. A final native frame may
contain the last text fragment; that fragment is processed before completion.
Raw capture, when enabled, retains all ordered native payload objects, including
metadata-only objects, but not blank framing lines or the separate inspection
response.

`finished` is delivered once, after native `done`, response validation,
transport/context cleanup and a final deadline check. `events.response` is
`None` until that point. A terminal result may have `incomplete`, `tool_call`,
`no_answer` or `unknown` status; receiving `finished` alone does not establish
command eligibility.

Answer/reasoning deltas are provisional. A caller that observes the last text
delta and then closes before `finished` has no completed result. Premature EOF,
malformed JSON/fields, duplicate keys, non-finite numbers, model mismatch,
transport failure and timeout raise typed errors and close the stream. Explicit
close stops iteration without manufacturing a successful final event. No
synchronous fallback, inference retry, or HTTP redirect occurs. The total
deadline includes pauses between calls to `next`; expired streams cannot become
successful merely because their remaining bytes were already buffered.
Cleanup preserves an already-active protocol/deadline/cancellation error. A
cleanup failure on an otherwise successful terminal prevents final delivery
and raises a content-free typed error.

The implementation accepts native NDJSON, including split UTF-8/network frames
and blank lines. It does not reinterpret SSE or compatible-server payloads as
native Ollama. Other protocol families require separately verified adapters.

### Third-party event adapters

`TypedStreamProvider.stream_typed(..., *, options)` must return a new
`ChatEventStream` with the requested capture options. The wrapper accepts a lazy
event iterable, optional nonblocking cancellation callback, and optional
deadline-check callback. Adapters remain responsible for native protocol
interpretation, one-attempt transport, bounded cleanup and the total deadline.
Final delivery waits for iterable cleanup as well as response validation.
Returning an unsupported object, different capture policy, or reused closed
stream is a contract error; invalid closeable returns are disposed best-effort.

## Legacy and unsupported surfaces

`Client.stream`, `chat_json`, `chat_parsed`, legacy connectors, serving, raw
passthrough, and asynchronous helpers retain their established contracts. They
do not automatically select typed inference. `RecordingProvider` and `ReplayProvider` do not
advertise typed support, so wrapping Ollama with them rejects typed dispatch
before generation. Old cassettes remain readable as legacy results with
unknown new statuses; they are not typed evidence.

## Verification boundary

The contract fixtures live in
[`test_typed_chat_contract.py`](../tests/test_typed_chat_contract.py), with
event-value checks in [`test_chat_events.py`](../tests/test_chat_events.py); native
mapping and transport fixtures live in
[`test_ollama_typed_chat.py`](../tests/test_ollama_typed_chat.py) and
[`test_ollama_typed_stream.py`](../tests/test_ollama_typed_stream.py). Generic
stream lifecycle/adapter checks live in
[`test_chat_event_stream.py`](../tests/test_chat_event_stream.py). BatLLM has a
separate paired integration test file that sends requests through the real
Modelito HTTP path to a disposable loopback fixture.

These checks establish deterministic request/response and application
semantics. They do not demonstrate an actual model's reasoning availability,
performance, cognitive faithfulness, or reproduction of the historical
classroom failure. Live native acceptance requires an existing authorised
model/server and a separately recorded endpoint, version, model identity,
settings, source revisions, and observed result. No model download is implied
by running this unit's tests. Consult [STATUS.md](../STATUS.md) for the current
verification and release state.

Protocol references checked for this implementation on 4 December 2026:
[Ollama streaming](https://docs.ollama.com/api/streaming),
[chat](https://docs.ollama.com/api/chat), and
[generate](https://docs.ollama.com/api/generate). These describe the native
framing/fields; fixtures remain distinct from acceptance on an installed model.

## Additional hosted text routes

| Provider name | Native API | Supported settings |
| --- | --- | --- |
| `anthropic-messages` | Anthropic Messages | `max_output_tokens` (required), `thinking` with `disabled`, `summarized` or `omitted` |
| `gemini-generate-content` | Gemini Developer API GenerateContent | `max_output_tokens` (required), boolean `include_thoughts` |

Pass the credential, exact provider model ID and timeout when constructing
the Client. A single optional leading system message is supported, followed
by user-led text history. Both routes make one synchronous HTTPS request to
their official API. Claude reports the selected model. Gemini returns the
provider's `modelVersion` separately from the requested model ID because
request IDs may be aliases. Gemini's `tokens_out` reports candidate tokens and
`reasoning_tokens` reports thought tokens where available.

The capture option exposes returned reasoning and never changes generation
settings. Anthropic thinking is classified as a summary when the request
explicitly selects summarised display. Signature and redaction data are opaque. These routes cover
synchronous text and normalised terminal status. Streaming, tool execution,
native continuation and multimodal inputs are outside their current scope.
The routes have offline contract evidence. Live acceptance is pending.

Native field references are the [Anthropic Messages API](https://platform.claude.com/docs/en/api/messages)
and the [Gemini GenerateContent API](https://ai.google.dev/api/generate-content).

## Typed offline recording and replay

```python
from modelito import ChatOptions, Client, Message
from modelito.recording import TypedRecordingProvider, TypedReplayProvider

messages = [Message("user", "Use a synthetic test prompt.")]
settings = {"num_predict": 32}
options = ChatOptions(capture_reasoning=True)
real = Client("ollama", model="installed-model:tag")
recording = Client(TypedRecordingProvider(real, "/tmp/typed-fixtures.sqlite3"))
recording.chat(messages, settings, options=options)

replay = Client(TypedReplayProvider("/tmp/typed-fixtures.sqlite3", model=real.model))
response = replay.chat(messages, settings, options=options)
```

Use one provider configuration per cassette. Replay matches the model,
validated messages, JSON settings and reasoning capture policy. Sync and
stream calls use distinct entries. Stream recording preserves delta order,
block identity and the verified terminal response. Closing or failing a
stream before its terminal event leaves no partial entry. A missing entry
raises `ReplayMissError` without provider or network activity.

The SQLite cassette stores normalised answer text, selected reasoning and
portable response metadata. Transcripts and settings contribute only to
the request hash, which is a matching key and provides no confidentiality
guarantee for guessable values. Use synthetic prompts and outputs in a
private directory. The cassette rejects raw payload and continuation
capture before inference and excludes provider-specific metadata.
Existing legacy JSONL recording and replay remain available through
`RecordingProvider` and `ReplayProvider`.
