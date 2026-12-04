# Strict typed chat: candidate synchronous contract

This page describes the **unreleased candidate** for units 1 and 2a of the
[consolidation plan](IMPLEMENTATION-PLAN-2026-12-03.md). The first supported
adapter is native, non-streaming Ollama chat. The published `modelito==1.4.9`
and ordinary BatLLM installation do not acquire this API from a documentation
change. Candidate source still carries the existing package version; record
the source revision as well as the installed version when testing it.

Legacy calls remain available. Typed streaming, typed native generate, hosted
typed adapters, and typed recording/replay are not part of this synchronous
candidate. Their proposed interfaces in the implementation plan are future
work, not current capability claims. The
[compatibility inventory](audits/INFERENCE-COMPATIBILITY-2026-12-04.md) identifies
the consumers and validation boundaries.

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

The example requires a candidate installation and an existing reachable
Ollama server/model. It does not install, start, download, or change the model.

The public signature is:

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
independent decisions. Modelito does not write captured responses to disk or
append reasoning to conversation history.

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
are rejected by this native chat adapter; legacy generate remains separate.
`flatten_message_inputs()` retains its legacy behaviour and is not used as the
typed request validator.

### Configuration and capabilities

```python
from modelito import get_provider_capabilities

assert get_provider_capabilities("ollama") == frozenset({"typed_chat"})
```

This is adapter capability inspection without provider construction or a
generation request. It does not certify a particular model, server version,
reasoning control, or exposed channel. Other currently registered providers
do not advertise this typed contract.

Typed dispatch requires both an explicitly declared `supports_typed_chat =
True` marker and a callable adapter method. A proxy's `__getattr__` forwarding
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

The candidate sends one generation request to `/api/chat` with `stream: false`.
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
[`OllamaProvider._typed_chat_payload`](../modelito/ollama.py).

`settings["timeout"]` overrides the constructor timeout and must be a finite
positive number. The monotonic budget covers capability inspection when
requested, the generation transport, and terminal response validation. No
automatic transport retry occurs within one typed call. Application retries
are separate, counted calls.

Reasoning capture alone does not add a `think` control. An explicit native
`think` setting triggers read-only `/api/show` inspection before generation.
Returned capability evidence is recorded in
`response.provider_metadata["thinking_control"]`. Missing capability metadata
is reported as unknown, not proof that the requested setting took effect.
Verified unsupported controls are rejected. A false or minimum-effort control
must not be described as disabling reasoning without model-specific evidence.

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
| `provider`, `api_family`, `adapter_version` | For this adapter: `ollama`, `ollama-chat`, `ollama-native-chat-v1`. |
| `request_id` | Safe provider request identifier when available; the initial Ollama mapping leaves it `None`. |
| `provider_metadata` | Adapter-specific structured evidence, currently including explicit thinking-control inspection when requested. |
| `raw` | `None` by default; opted-in native JSON payload, not wire bytes or HTTP headers. |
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

Native `message.thinking` becomes an exposed `trace`, not a reconstruction of
private thought. Empty or absent thinking with capture enabled yields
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

### Event data types; streaming implementation deferred

Unit 1 defines a closed public `ChatEvent` union independently of a transport:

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

These constructors validate data shape, not a stream's lifecycle. A future
adapter must enforce sequence/order, capture policy, assembly, terminal
validation, one final event, deadline and cleanup. Deltas are provisional and
cannot authorise a game action. The event values alone do not establish that
any provider streams them.

`Client.stream`, `chat_json`, `chat_parsed`, legacy connectors, serving, raw
passthrough, and asynchronous helpers retain their established contracts. They
do not automatically select typed inference. `Client.stream_events` is not yet
implemented by this candidate. `RecordingProvider` and `ReplayProvider` do not
advertise typed support, so wrapping Ollama with them rejects typed dispatch
before generation. Old cassettes remain readable as legacy results with
unknown new statuses; they are not typed evidence.

## Verification boundary

The contract fixtures live in
[`test_typed_chat_contract.py`](../tests/test_typed_chat_contract.py), with
event-value checks in [`test_chat_events.py`](../tests/test_chat_events.py); native
mapping and transport fixtures live in
[`test_ollama_typed_chat.py`](../tests/test_ollama_typed_chat.py). BatLLM has a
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
