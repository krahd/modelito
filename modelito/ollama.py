"""Ollama provider and local runtime helpers.

The provider exposes the standard modelito provider surface for listing models,
summarising messages, streaming text, and embeddings. It also implements raw
OpenAI-compatible chat passthrough through Ollama's `/v1/chat/completions`
endpoint so `modelito-serve` can preserve tool-call metadata and other raw
OpenAI-compatible fields.
"""

from __future__ import annotations

import json as _json
import math
import time
import uuid
import warnings
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, List, NoReturn, Optional
from urllib.parse import urlsplit
from urllib.request import Request
from ._http_deadline import CancellationToken, HTTPCallCancelled, read_ndjson_tail, urlopen
from ._strict_json import loads as strict_json_loads
from .chat_stream import ChatEventStream

from .exceptions import (
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoConnectionError,
    ModelitoProviderError,
    ModelitoTimeoutError,
    ModelitoUnsupportedCapabilityError,
)
from ._sse import iter_raw_stream_events, validate_raw_completion
from .messages import (
    AnswerDelta,
    AnswerPart,
    ChatEvent,
    ChatFinished,
    ChatOptions,
    ReasoningDelta,
    ReasoningPart,
    Response,
    ResponseStatus,
    flatten_message_inputs,
    validate_chat_messages,
    validate_typed_response,
)
from .provider import MessageInput
from .plumbing import TransportPolicy
from .ollama_service import (
    endpoint_url,
    server_is_up,
    json_post,
    list_local_models,
    ollama_installed,
    run_ollama_command,
)

_OLLAMA_CHAT_TOP_LEVEL_SETTINGS = frozenset(
    {
        "format",
        "keep_alive",
        "logprobs",
        "think",
        "tools",
        "top_logprobs",
    }
)
_OLLAMA_GENERATE_TOP_LEVEL_SETTINGS = frozenset(
    {
        "format",
        "images",
        "keep_alive",
        "logprobs",
        "raw",
        "suffix",
        "system",
        "think",
        "top_logprobs",
    }
)
_OLLAMA_GENERATION_OPTIONS = frozenset(
    {
        "draft_num_predict",
        "frequency_penalty",
        "main_gpu",
        "min_p",
        "num_batch",
        "num_ctx",
        "num_gpu",
        "num_keep",
        "num_predict",
        "num_thread",
        "presence_penalty",
        "repeat_last_n",
        "repeat_penalty",
        "seed",
        "stop",
        "temperature",
        "top_k",
        "top_p",
        "typical_p",
        "use_mmap",
    }
)


def _apply_ollama_settings(
    payload: dict[str, Any],
    settings: Optional[dict[str, Any]],
    endpoint: str,
) -> None:
    """Merge recognised settings without guessing where unknown keys belong.

    ``settings["options"]`` is the explicit escape hatch for model-specific
    Ollama options that Modelito does not yet recognise.
    """
    if not isinstance(settings, dict):
        return

    if endpoint == "/api/chat":
        top_level_settings = _OLLAMA_CHAT_TOP_LEVEL_SETTINGS
    elif endpoint == "/api/generate":
        top_level_settings = _OLLAMA_GENERATE_TOP_LEVEL_SETTINGS
    else:
        top_level_settings = frozenset()
    nested_options = settings.get("options")
    options = dict(nested_options) if isinstance(nested_options, dict) else {}

    for key, value in settings.items():
        if key == "options" or key in {"chunk_size", "stream"}:
            continue
        if key in top_level_settings:
            payload[key] = value
            continue
        if key == "response_format":
            if isinstance(value, dict) and value.get("type") == "json_object":
                payload["format"] = "json"
            elif isinstance(value, dict) and value.get("type") == "json_schema":
                json_schema = value.get("json_schema")
                if isinstance(json_schema, dict) and isinstance(
                    json_schema.get("schema"), dict
                ):
                    payload["format"] = json_schema["schema"]
            continue
        if key == "max_tokens":
            if "num_predict" not in settings and "num_predict" not in options:
                options["num_predict"] = value
            continue
        if key in _OLLAMA_GENERATION_OPTIONS:
            options[key] = value

    if options:
        payload["options"] = options


@dataclass(frozen=True)
class OllamaStreamLimits:
    """Opt-in strict native chat bounds; not an endpoint trust or access policy.

    Bounds apply to HTTP body bytes, native newline-terminated records and
    combined UTF-8 answer/reasoning bytes. The caller still owns authentication,
    service/model identity, OS isolation and server-side cancellation evidence.
    """

    max_wire_bytes: int
    max_event_bytes: int
    max_events: int
    max_text_bytes: int
    max_output_tokens: int

    def __post_init__(self) -> None:
        values = (
            (self.max_wire_bytes, 64 * 1024 * 1024),
            (self.max_event_bytes, 1024 * 1024),
            (self.max_events, 100_000),
            (self.max_text_bytes, 16 * 1024 * 1024),
            (self.max_output_tokens, 1_000_000),
        )
        if any(type(value) is not int or not 1 <= value <= ceiling for value, ceiling in values):
            raise ModelitoConfigurationError("Invalid native stream limits")
        if max(self.max_event_bytes, self.max_text_bytes) > self.max_wire_bytes:
            raise ModelitoConfigurationError("Native event/text bound exceeds body bound")


class OllamaProvider:
    """Provider for local Ollama runtimes.

    `OllamaProvider` supports native HTTP requests, explicit opt-in CLI/offline
    fallbacks, embeddings, and raw OpenAI-compatible chat passthrough via
    Ollama's `/v1/chat/completions` endpoint.
    """

    supports_typed_chat = True
    supports_typed_generate = True
    supports_typed_stream = True

    def __init__(
        self,
        host: Optional[str] = None,
        port: int = 11434,
        model: Optional[str] = None,
        timeout: float = 20.0,
        strict: bool = True,
        **_: Any,
    ):
        """Initialize the provider.

        When an Ollama HTTP API is reachable at ``host:port`` the provider
        will attempt to use it for `list_models()` and `summarize()` calls.
        With ``strict=False``, failures may fall back through the Ollama CLI to
        a deterministic offline-friendly shim. With ``strict=True``, summary
        and streaming calls use the direct native HTTP transport and
        propagate failures without changing transport.
        """
        # Accept host with or without scheme; endpoint_url will normalize it.
        self.host = host or "http://127.0.0.1"
        self.port = int(port or 11434)
        self._typed_host = self.host if host is None else host
        self._typed_port = port
        self.model = model
        from .ollama_service import _timeout

        self.timeout = _timeout(timeout)
        self.strict = bool(strict)
        self._typed_strict = strict
        self._typed_timeout = timeout
        self._typed_constructor_options = dict(_)

    def chat_typed(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[dict[str, Any]] = None,
        *,
        options: ChatOptions,
    ) -> Response:
        """Return one strict native chat/generate response without fallbacks."""
        path, payload, timeout = self._prepare_typed_request(messages, settings, options)
        url = endpoint_url(self.host, self.port, path)
        show_url = endpoint_url(self.host, self.port, "/api/show")
        deadline = time.monotonic() + timeout

        def remaining() -> float:
            budget = deadline - time.monotonic()
            if budget <= 0:
                raise ModelitoTimeoutError("Ollama request deadline exceeded")
            return budget

        control: dict[str, Any] = {}
        if "think" in payload:
            control = self._typed_thinking_control(
                payload["think"], remaining(), model=payload["model"], url=show_url
            )
        native = self._typed_post(path, payload, remaining(), url=url)
        result = self._typed_native_response(
            native, options, control, endpoint=path, requested_model=payload["model"]
        )
        validate_typed_response(result, options)
        remaining()
        return result

    def stream_typed(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[dict[str, Any]] = None,
        *,
        options: ChatOptions,
        limits: Optional[OllamaStreamLimits] = None,
    ) -> ChatEventStream:
        """Prepare a single lazy native event stream with explicit cleanup.

        Validation is eager. The total deadline starts on first iteration and
        includes pauses between consumer reads. Empty histories select native
        generate, never a flattened chat history or a synchronous fallback.
        """
        path, payload, timeout = self._prepare_typed_request(
            messages, settings, options, stream=True
        )
        if limits is not None:
            if type(limits) is not OllamaStreamLimits or path != "/api/chat":
                raise ModelitoConfigurationError("Bounded native stream requires explicit chat")
            tokens = payload.get("options", {}).get("num_predict")
            if type(tokens) is not int or not 1 <= tokens <= limits.max_output_tokens:
                raise ModelitoConfigurationError("Explicit bounded output-token budget required")
        url = endpoint_url(self.host, self.port, path)
        show_url = endpoint_url(self.host, self.port, "/api/show")
        cancellation = CancellationToken()
        deadline: Optional[float] = None

        def remaining() -> float:
            nonlocal deadline
            if deadline is None:
                deadline = time.monotonic() + timeout
            budget = deadline - time.monotonic()
            if budget <= 0:
                raise ModelitoTimeoutError("Ollama request deadline exceeded")
            return budget

        def check_deadline() -> None:
            if deadline is not None:
                remaining()

        return ChatEventStream(
            self._typed_events(path, url, show_url, payload, options, remaining, cancellation, limits),
            options=options,
            close=cancellation.cancel,
            deadline_check=check_deadline,
        )

    def _prepare_typed_request(
        self, messages, settings, options, *, stream=False
    ) -> tuple[str, dict[str, Any], float]:
        if not isinstance(options, ChatOptions):
            raise ModelitoConfigurationError("options must be ChatOptions")
        if self._typed_strict is not True:
            raise ModelitoConfigurationError("Typed Ollama chat requires strict mode")
        if self._typed_constructor_options:
            raise ModelitoConfigurationError("Unsupported typed Ollama constructor settings")
        if options.capture_continuation:
            raise ModelitoUnsupportedCapabilityError(
                "Native continuation is not supported by typed Ollama chat"
            )
        if not isinstance(self.model, str) or not self.model.strip():
            raise ModelitoConfigurationError("Typed Ollama chat requires an explicit model")
        self._validate_typed_endpoint()
        history = validate_chat_messages(messages)
        path = "/api/chat" if history else "/api/generate"
        payload, timeout = self._typed_payload(history, settings, stream=stream)
        return path, payload, timeout

    def _validate_typed_endpoint(self) -> None:
        # The legacy URL helper omits credentials/query/fragment and normalises
        # falsy ports. The strict surface must not silently lose those inputs.
        if (
            not isinstance(self._typed_host, str) or not self._typed_host
            or not isinstance(self.host, str) or any(c.isspace() for c in self.host)
            or type(self._typed_port) is not int or not 1 <= self._typed_port <= 65535
            or type(self.port) is not int or not 1 <= self.port <= 65535
        ):
            raise ModelitoConfigurationError("Invalid typed Ollama endpoint")
        try:
            parsed = urlsplit(self.host if "://" in self.host else f"http://{self.host}")
            valid = (
                parsed.scheme in {"http", "https"} and parsed.hostname
                and parsed.username is None and parsed.password is None
                and not parsed.query and not parsed.fragment
                and not parsed.netloc.endswith(":")
                and (parsed.port is None or 1 <= parsed.port <= 65535)
            )
        except ValueError:
            valid = False
        if not valid:
            raise ModelitoConfigurationError("Invalid typed Ollama endpoint")

    def _typed_payload(
        self, history: list[dict[str, str]], settings: Optional[dict[str, Any]],
        *, stream: bool = False,
    ) -> tuple[dict[str, Any], float]:
        if settings is not None and not isinstance(settings, dict):
            raise ModelitoConfigurationError("settings must be a dictionary")
        settings = deepcopy(settings or {})
        top_level = (
            _OLLAMA_CHAT_TOP_LEVEL_SETTINGS - {"tools"} if history
            else (_OLLAMA_GENERATE_TOP_LEVEL_SETTINGS - {"images"}) | {"prompt"}
        )
        allowed = top_level | _OLLAMA_GENERATION_OPTIONS
        if set(settings) - allowed - {"options", "timeout", "stream", "max_tokens"}:
            raise ModelitoConfigurationError("Unsupported native Ollama chat setting")
        if "stream" in settings and settings["stream"] is not stream:
            raise ModelitoConfigurationError("stream setting conflicts with the selected typed route")
        value = settings.get("timeout", self._typed_timeout)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ModelitoConfigurationError("timeout must be a finite positive number")
        try:
            timeout = float(value)
        except (OverflowError, ValueError):
            raise ModelitoConfigurationError("timeout must be a finite positive number") from None
        if not math.isfinite(timeout) or timeout <= 0:
            raise ModelitoConfigurationError("timeout must be a finite positive number")
        native_options = settings.get("options", {})
        if not isinstance(native_options, dict):
            raise ModelitoConfigurationError("options must be a dictionary")
        if set(native_options) - _OLLAMA_GENERATION_OPTIONS:
            raise ModelitoConfigurationError("Unsupported native Ollama generation option")
        native_options = dict(native_options)
        # Preserve the established Modelito alias used by BatLLM's configured
        # token limit. Reject conflicting controls instead of silently choosing.
        if "max_tokens" in settings:
            value = settings["max_tokens"]
            if type(value) is not int:
                raise ModelitoConfigurationError("max_tokens must be an integer")
            for existing in (native_options, settings):
                if "num_predict" in existing and (
                    type(existing["num_predict"]) is not int
                    or existing["num_predict"] != value
                ):
                    raise ModelitoConfigurationError("Conflicting generation token limits")
            native_options["num_predict"] = value
        for name in _OLLAMA_GENERATION_OPTIONS & settings.keys():
            if name in native_options and (
                type(native_options[name]) is not type(settings[name])
                or native_options[name] != settings[name]
            ):
                raise ModelitoConfigurationError("Conflicting native Ollama generation option")
            native_options[name] = settings[name]
        integers = {
            "draft_num_predict", "main_gpu", "num_batch", "num_ctx", "num_gpu",
            "num_keep", "num_predict", "num_thread", "repeat_last_n", "seed", "top_k",
        }
        for name, option in native_options.items():
            if name == "stop":
                valid = isinstance(option, str) or (
                    isinstance(option, list) and all(isinstance(x, str) for x in option)
                )
            elif name == "use_mmap":
                valid = type(option) is bool
            elif name in integers:
                valid = type(option) is int
            else:
                try:
                    valid = type(option) in (int, float) and math.isfinite(option)
                except OverflowError:
                    valid = False
            if not valid:
                raise ModelitoConfigurationError("Invalid native Ollama generation option")
        payload: dict[str, Any] = {"model": self.model, "stream": stream}
        if history:
            payload["messages"] = history
        else:
            payload["prompt"] = ""
        for name in top_level:
            if name in settings:
                payload[name] = settings[name]
        if "think" in payload and not (
            payload["think"] is None or type(payload["think"]) is bool
            or (isinstance(payload["think"], str) and payload["think"])
        ):
            raise ModelitoConfigurationError("think must be a boolean, named level or None")
        if "format" in payload and not (
            payload["format"] == "json" or isinstance(payload["format"], dict)
        ):
            raise ModelitoConfigurationError("format must be json or a native JSON schema")
        if "keep_alive" in payload and (
            isinstance(payload["keep_alive"], bool)
            or not isinstance(payload["keep_alive"], (str, int, float))
        ):
            raise ModelitoConfigurationError("Invalid keep_alive setting")
        if "logprobs" in payload and type(payload["logprobs"]) is not bool:
            raise ModelitoConfigurationError("logprobs must be a boolean")
        if "top_logprobs" in payload and (
            type(payload["top_logprobs"]) is not int or payload["top_logprobs"] < 0
        ):
            raise ModelitoConfigurationError("top_logprobs must be a nonnegative integer")
        for name in ("prompt", "suffix", "system"):
            if name in payload and not isinstance(payload[name], str):
                raise ModelitoConfigurationError("Native generate text settings must be strings")
        if "raw" in payload and type(payload["raw"]) is not bool:
            raise ModelitoConfigurationError("Native raw generation setting must be a boolean")
        if native_options:
            payload["options"] = native_options
        try:
            _json.dumps(payload, allow_nan=False)
        except (TypeError, ValueError):
            raise ModelitoConfigurationError("Typed request must contain finite JSON data") from None
        return payload, timeout

    def _typed_post(
        self, path: str, payload: dict[str, Any], timeout: float, *,
        url: Optional[str] = None, cancellation: Optional[CancellationToken] = None,
        max_response_bytes: Optional[int] = None,
    ) -> Any:
        """One bounded request; error messages do not echo provider/user content."""
        try:
            extra: dict[str, Any] = {"cancellation": cancellation} if cancellation is not None else {}
            if max_response_bytes is not None:
                extra.update(max_response_bytes=max_response_bytes, use_proxies=False)
            return json_post(
                url or endpoint_url(self.host, self.port, path), payload, timeout=timeout,
                policy=TransportPolicy(timeout=timeout, max_attempts=1),
                follow_redirects=False, strict_json=True,
                **extra,
            )
        except Exception as exc:
            if cancellation is not None and cancellation.cancelled:
                raise HTTPCallCancelled("Ollama request cancelled by client") from None
            self._raise_typed_transport_error(exc)

    def _raise_typed_transport_error(self, exc: Exception) -> NoReturn:
        from urllib.error import HTTPError

        cause = exc.__cause__ or exc
        if isinstance(cause, HTTPError):
            cause.close()
        try:
            self._raise_request_error(exc)
        except ModelitoTimeoutError:
            raise ModelitoTimeoutError("Ollama request deadline exceeded") from None
        except ModelitoConnectionError:
            raise ModelitoConnectionError("Ollama endpoint is unreachable") from None
        except ModelitoBadResponseError:
            raise ModelitoBadResponseError("Ollama returned invalid JSON") from None
        except ModelitoProviderError:
            raise ModelitoProviderError("Ollama request failed") from None

    def _typed_thinking_control(
        self, requested: Any, timeout: float, *, model: Optional[str] = None,
        url: Optional[str] = None, cancellation: Optional[CancellationToken] = None,
        max_response_bytes: Optional[int] = None,
    ) -> dict[str, Any]:
        extra = {} if max_response_bytes is None else {"max_response_bytes": max_response_bytes}
        native = self._typed_post(
            "/api/show", {"model": self.model if model is None else model}, timeout,
            url=url, cancellation=cancellation, **extra,
        )
        if not isinstance(native, dict) or "error" in native:
            raise ModelitoBadResponseError("Ollama model inspection failed")
        evidence: dict[str, Any] = {"requested": requested, "capability": "unknown"}
        metadata = native.get("thinking")
        if metadata is None:
            return evidence
        if not isinstance(metadata, dict):
            raise ModelitoBadResponseError("Ollama returned invalid thinking metadata")
        values = metadata.get("values")
        if not isinstance(values, list) or not values or any(
            not (type(x) is bool or isinstance(x, str) and x) for x in values
        ):
            raise ModelitoBadResponseError("Ollama returned invalid thinking controls")
        if isinstance(requested, str) and requested not in values:
            raise ModelitoConfigurationError("Requested thinking level is unsupported")
        if requested is True and values == [False]:
            raise ModelitoConfigurationError("This model does not support thinking")
        evidence.update(capability="known", supported_values=values)
        if requested is False and False not in values:
            evidence["effect"] = "provider_minimum; thinking cannot be assumed disabled"
        # Omitted/default controls and effective computation are not inferred.
        return evidence

    def _typed_fields(
        self, native: Any, endpoint: str, requested_model: str, *,
        terminal: bool = False, allow_metadata: bool = False,
    ) -> tuple[dict[str, Any], str, str, list[dict[str, Any]]]:
        if not isinstance(native, dict):
            raise ModelitoBadResponseError("Ollama returned a non-object response")
        if "error" in native:
            raise ModelitoProviderError("Ollama reported a provider error")
        if terminal and native.get("done") is not True:
            raise ModelitoBadResponseError("Ollama response has no verified terminal completion")
        if type(native.get("done")) is not bool:
            raise ModelitoBadResponseError("Ollama returned an invalid done flag")
        self._validate_response_model(native, expected_model=requested_model)
        if "choices" in native or "candidates" in native:
            raise ModelitoBadResponseError("Native Ollama response contains unsupported alternatives")
        if endpoint == "/api/chat":
            if {"response", "thinking", "tool_calls", "images"} & native.keys():
                raise ModelitoBadResponseError("Ollama returned fields from another native route")
            carrier = native.get("message")
            if carrier is None and "message" not in native and allow_metadata:
                carrier = {}
            if not isinstance(carrier, dict):
                raise ModelitoBadResponseError("Ollama returned no assistant message")
            if carrier.get("role", "assistant") != "assistant":
                raise ModelitoBadResponseError("Ollama returned an unexpected message role")
            text = carrier.get("content", "")
        else:
            if "message" in native or "tool_calls" in native or "images" in native:
                raise ModelitoBadResponseError("Native generate returned unsupported channels")
            carrier = native
            text = carrier.get("response", "")
        thinking = carrier.get("thinking", "")
        if not isinstance(text, str) or not isinstance(thinking, str):
            raise ModelitoBadResponseError("Ollama answer and thinking must be strings")
        tools = carrier.get("tool_calls", [])
        if not isinstance(tools, list) or any(not isinstance(x, dict) for x in tools):
            raise ModelitoBadResponseError("Ollama returned invalid tool-call blocks")
        if carrier.get("images"):
            raise ModelitoBadResponseError("Typed chat does not support image outputs")
        reason = native.get("done_reason")
        if reason is not None and not isinstance(reason, str):
            raise ModelitoBadResponseError("Ollama returned an invalid completion reason")
        if not native["done"] and reason not in (None, ""):
            raise ModelitoBadResponseError("Ollama reported a completion reason before done")
        for key in ("prompt_eval_count", "eval_count"):
            count = native.get(key)
            if count is not None and (type(count) is not int or count < 0):
                raise ModelitoBadResponseError("Ollama returned invalid usage counts")
        return carrier, text, thinking, tools

    def _typed_native_response(
        self, native: Any, options: ChatOptions, control: dict[str, Any], *,
        endpoint: str, requested_model: str, raw_payload: Any = None,
    ) -> Response:
        _, text, thinking, tools = self._typed_fields(
            native, endpoint, requested_model, terminal=True
        )
        reason = native.get("done_reason")
        status: ResponseStatus
        if reason == "length":
            status = "incomplete"
        elif tools:
            status = "tool_call"
        elif reason == "stop":
            status = "completed" if text else "no_answer"
        else:
            status = "unknown"
        parts = (
            (ReasoningPart(kind="trace", text=thinking),)
            if options.capture_reasoning and thinking else ()
        )
        return Response(
            text=text,
            raw=deepcopy(native if raw_payload is None else raw_payload) if options.capture_raw else None,
            model=native["model"],
            finish_reason=reason,
            tokens_in=native.get("prompt_eval_count"), tokens_out=native.get("eval_count"),
            answer_parts=(AnswerPart(text),) if text else (),
            reasoning_parts=parts,
            reasoning_status=(
                "available" if parts else "not_returned"
            ) if options.capture_reasoning else "not_requested",
            status=status,
            provider="ollama",
            api_family="ollama-chat" if endpoint == "/api/chat" else "ollama-generate",
            requested_model=requested_model,
            adapter_version=(
                "ollama-native-chat-v1" if endpoint == "/api/chat"
                else "ollama-native-generate-v1"
            ),
            provider_metadata={"thinking_control": control} if control else {},
        )

    def _typed_events(
        self, path: str, url: str, show_url: str, payload: dict[str, Any],
        options: ChatOptions, remaining: Callable[[], float], cancellation: CancellationToken,
        limits: Optional[OllamaStreamLimits] = None,
    ) -> Iterator[ChatEvent]:
        remaining()  # Start the total budget on first iteration, not construction.
        sequence = 0
        answers: list[str] = []
        reasoning: list[str] = []
        tools: list[dict[str, Any]] = []
        raw: list[dict[str, Any]] = []
        control: dict[str, Any] = {}
        wire_bytes = record_count = text_bytes = 0
        try:
            if "think" in payload:
                control = self._typed_thinking_control(
                    payload["think"], remaining(), model=payload["model"],
                    url=show_url, cancellation=cancellation,
                    **({} if limits is None else {"max_response_bytes": limits.max_wire_bytes}),
                )
            request = Request(
                url, data=_json.dumps(payload, allow_nan=False).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urlopen(
                request, timeout=remaining(), cancellation=cancellation, follow_redirects=False,
                strict_ndjson=True, **({} if limits is None else {"use_proxies": False}),
            ) as transport:
                if limits is not None and transport.status != 200:
                    raise ModelitoBadResponseError("Bounded native stream requires HTTP 200")
                while True:
                    remaining()
                    line = transport.readline() if limits is None else transport.readline(
                        min(limits.max_event_bytes, limits.max_wire_bytes - wire_bytes) + 1
                    )
                    if not line:
                        raise ModelitoBadResponseError("Ollama stream ended before done")
                    if limits is not None:
                        wire_bytes += len(line)
                        record_count += 1
                        if (len(line) > limits.max_event_bytes or wire_bytes > limits.max_wire_bytes
                                or record_count > limits.max_events or not line.endswith(b"\n")
                                or not line.strip()):
                            raise ModelitoBadResponseError("Bounded native stream record exceeds contract")
                    if not line.strip():
                        continue
                    native = strict_json_loads(line.decode("utf-8"))
                    carrier, text, thinking, native_tools = self._typed_fields(
                        native, path, payload["model"], allow_metadata=limits is None
                    )
                    if limits is not None:
                        if (native["model"] != payload["model"] or carrier.get("role") != "assistant"
                                or type(carrier.get("content")) is not str or native_tools
                                or any(record.get(key) not in (None, "")
                                       for record in (native, carrier)
                                       for key in ("remote_model", "remote_host"))):
                            raise ModelitoBadResponseError("Bounded native stream identity or channels differ")
                        text_bytes += len(text.encode("utf-8")) + len(thinking.encode("utf-8"))
                        if text_bytes > limits.max_text_bytes:
                            raise ModelitoBadResponseError("Bounded native stream text exceeds limit")
                        if native["done"] and (
                            native.get("done_reason") not in ("stop", "length")
                            or type(native.get("eval_count")) is not int
                            or not 0 <= native["eval_count"] <= payload["options"]["num_predict"]
                        ):
                            raise ModelitoBadResponseError("Bounded native stream terminal budget is unverified")
                    if options.capture_raw:
                        raw.append(deepcopy(native))
                    tools.extend(native_tools)
                    answer_key = "content" if path == "/api/chat" else "response"
                    # JSON object field order is observed wire order, not a claim
                    # about the causal order of the model's internal processes.
                    for key in carrier:
                        remaining()
                        if key == answer_key and text:
                            answers.append(text)
                            yield AnswerDelta(sequence, text)
                            sequence += 1
                        elif key == "thinking" and thinking and options.capture_reasoning:
                            reasoning.append(thinking)
                            yield ReasoningDelta(sequence, thinking, "trace")
                            sequence += 1
                    if native["done"]:
                        terminal = dict(native)
                        if path == "/api/chat":
                            terminal["message"] = {
                                "role": "assistant", "content": "".join(answers),
                                "thinking": "".join(reasoning), "tool_calls": tools,
                            }
                        else:
                            terminal["response"] = "".join(answers)
                            terminal["thinking"] = "".join(reasoning)
                        response = self._typed_native_response(
                            terminal, options, control, endpoint=path,
                            requested_model=payload["model"], raw_payload=raw,
                        )
                        if limits is not None:
                            response.provider_metadata["native_terminal_metrics"] = {
                                key: native[key]
                                for key in ("total_duration", "load_duration", "prompt_eval_count",
                                            "prompt_eval_duration", "eval_count", "eval_duration")
                                if type(native.get(key)) is int and 0 <= native[key] <= 2**63 - 1
                            }
                        validate_typed_response(response, options)
                        trailing = read_ndjson_tail(
                            transport, remaining, **({} if limits is None else {"max_bytes": 0})
                        )
                        if trailing is not None:
                            extra = strict_json_loads(trailing.decode("utf-8"))
                            if isinstance(extra, dict) and "error" in extra:
                                raise ModelitoProviderError("Ollama reported a provider error")
                            raise ModelitoBadResponseError("Ollama returned a record after done")
                        remaining()
                        break
            # A consumer receives finished only after the transport context and
            # deadline timer have closed. A last-frame delta alone is provisional.
            remaining()
            if cancellation.cancelled:
                raise HTTPCallCancelled("Ollama stream cancelled by client")
            yield ChatFinished(sequence, response)
        except (
            ModelitoBadResponseError, ModelitoConfigurationError, ModelitoProviderError,
            ModelitoTimeoutError, HTTPCallCancelled,
        ):
            raise
        except Exception as exc:
            self._raise_typed_transport_error(exc)

    def list_models(self) -> List[str]:
        """Return installed models from this provider's explicit endpoint."""
        try:
            return list_local_models(
                host=self.host, port=self.port, timeout=self.timeout
            )
        except Exception:
            return []

    @staticmethod
    def _raise_request_error(exc: Exception) -> NoReturn:
        """Preserve transport causes while exposing the provider error contract."""
        import socket
        from urllib.error import HTTPError, URLError

        cause = exc.__cause__ or exc
        if isinstance(
            exc,
            (
                ModelitoBadResponseError,
                ModelitoConnectionError,
                ModelitoTimeoutError,
                ModelitoProviderError,
            ),
        ):
            raise exc
        if isinstance(cause, HTTPError):
            raise ModelitoProviderError(f"HTTP {cause.code}: {exc}") from exc
        if isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(
            cause, (TimeoutError, socket.timeout)
        ):
            raise ModelitoTimeoutError(str(exc)) from exc
        if isinstance(cause, URLError):
            if "timed out" in str(cause.reason).lower():
                raise ModelitoTimeoutError(str(exc)) from exc
            raise ModelitoConnectionError(str(exc)) from exc
        if isinstance(cause, ConnectionError):
            # Reset/aborted/refused sockets, including mid-stream resets that
            # urllib does not wrap in URLError.
            raise ModelitoConnectionError(str(exc)) from exc
        if isinstance(cause, (ValueError, UnicodeError)):
            raise ModelitoBadResponseError(str(exc)) from exc
        raise ModelitoProviderError(str(exc)) from exc

    def _request_timeout(self, settings: Optional[dict[str, Any]]) -> float:
        from .ollama_service import _timeout

        value = (
            settings["timeout"] if settings and "timeout" in settings else self.timeout
        )
        return _timeout(value)

    def _validate_response_model(
        self, response: dict[str, Any], *, expected_model: Optional[str] = None
    ) -> None:
        # Ollama expands an omitted tag to :latest. No other alias is inferred.
        def canonical(name: str) -> str:
            return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"

        expected = self.model if expected_model is None else expected_model
        actual = response.get("model")
        if expected and (
            not isinstance(actual, str) or canonical(actual) != canonical(expected)
        ):
            raise ModelitoBadResponseError(
                "Ollama response model does not match requested model"
            )

    def _strict_summarize(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[dict[str, Any]],
    ) -> str:
        flattened = flatten_message_inputs(messages)
        endpoint = "/api/chat" if flattened else "/api/generate"
        payload: dict[str, Any] = {"stream": False}
        if self.model:
            payload["model"] = self.model
        if flattened:
            payload["messages"] = flattened
        else:
            payload["prompt"] = ""
        _apply_ollama_settings(payload, settings, endpoint)
        request_timeout = self._request_timeout(settings)
        try:
            response = json_post(
                endpoint_url(self.host, self.port, endpoint),
                payload,
                timeout=request_timeout,
                policy=TransportPolicy(timeout=request_timeout, max_attempts=1),
            )
            if not isinstance(response, dict):
                raise ModelitoBadResponseError("Ollama returned a non-object response")
            if "error" in response:
                raise ModelitoProviderError(str(response["error"]))
            if response.get("done") is not True:
                raise ModelitoBadResponseError(
                    "Ollama returned an incomplete completion"
                )
            self._validate_response_model(response)
            message = response.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if not flattened:
                content = response.get("response")
            if not isinstance(content, str):
                raise ModelitoBadResponseError("Ollama returned no textual completion")
            return content
        except Exception as exc:
            self._raise_request_error(exc)

    def summarize(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[dict[str, Any]] = None,
    ) -> str:
        """Return assistant text from Ollama or the configured fallback path.

        Strict mode (the default) uses native HTTP and propagates failures.
        Explicit strict=False retains the legacy fallback chain with a warning.

        Args:
            messages: Iterable of message dicts (containing ``content``) or
                plain strings.
            settings: Optional generation settings. Ollama model parameters are
                sent in the native API's ``options`` object; request controls
                such as ``format`` and ``keep_alive`` remain top-level.

        Returns:
            The assistant response text.
        """
        if self.strict:
            return self._strict_summarize(messages, settings)

        warnings.warn(
            "Ollama strict=False enables legacy CLI/offline fallbacks; roles and "
            "settings may be lost and returned text may not be model output.",
            RuntimeWarning,
            stacklevel=2,
        )
        flattened = flatten_message_inputs(messages)
        prompt = "\n".join(
            str(item.get("content") or "")
            for item in flattened
            if isinstance(item, dict)
        )

        # If an Ollama HTTP API is available try to call it and return the
        # service output. Use the bundled `json_post` helper to avoid adding
        # extra runtime dependencies. Fall back to the deterministic join
        # behavior when the service is not reachable or the call fails.
        # First attempt: HTTP API
        try:
            if server_is_up(self.host, self.port):
                payload: dict[str, Any] = {"stream": False}
                if self.model:
                    payload["model"] = self.model
                # Determine if we have structured messages or a prompt
                has_messages = bool(flattened)
                if has_messages:
                    payload["messages"] = flattened
                    endpoint = "/api/chat"
                else:
                    payload["prompt"] = prompt
                    endpoint = "/api/generate"
                _apply_ollama_settings(payload, settings, endpoint)

                try:
                    url = endpoint_url(self.host, self.port, endpoint)
                    res = json_post(url, payload, timeout=30.0)
                except Exception:
                    res = {}

                # Extract response based on which endpoint was used
                if isinstance(res, dict):
                    # /api/chat returns message.content
                    if (
                        has_messages
                        and "message" in res
                        and isinstance(res["message"], dict)
                    ):
                        content = res["message"].get("content")
                        if content:
                            return str(content)
                    # /api/generate returns response field
                    if "response" in res:
                        return str(res.get("response") or "")
                    # Fallback to common alternative field names
                    if "text" in res:
                        return str(res.get("text") or "")
                    if "output" in res:
                        return str(res.get("output") or "")
                    if "result" in res:
                        return str(res.get("result") or "")
                    choices = (
                        res.get("choices")
                        if isinstance(res.get("choices"), list)
                        else None
                    )
                    if choices:
                        first = choices[0]
                        if isinstance(first, dict) and "text" in first:
                            return str(first.get("text") or "")
                        return str(first)
        except Exception:
            # best-effort; fall through to CLI and deterministic fallback
            pass

        # Second attempt: invoke Ollama CLI (best-effort). Try several
        # command shapes and return the first successful textual result.
        try:
            host_env = f"{self.host.replace('http://', '').replace('https://', '')}:{self.port}"
            if ollama_installed():
                cmd_variants = []
                if self.model:
                    cmd_variants = [
                        ["run", self.model, "--prompt", prompt],
                        ["generate", self.model, "--prompt", prompt],
                        ["run", self.model, prompt],
                        ["generate", self.model, prompt],
                    ]
                else:
                    cmd_variants = [
                        ["run", "--prompt", prompt],
                        ["generate", "--prompt", prompt],
                        ["run", prompt],
                        ["generate", prompt],
                    ]

                for cmd in cmd_variants:
                    try:
                        proc = run_ollama_command(*cmd, host=host_env)
                    except FileNotFoundError:
                        break
                    except Exception:
                        continue

                    if proc and proc.returncode == 0:
                        out = (proc.stdout or "").strip() or (proc.stderr or "").strip()
                        if not out:
                            continue
                        # attempt to parse JSON first
                        try:
                            import json as _json

                            parsed = _json.loads(out)
                            if isinstance(parsed, dict):
                                for k in ("text", "output", "result"):
                                    if k in parsed:
                                        return str(parsed.get(k) or "")
                                if "choices" in parsed and parsed["choices"]:
                                    first = parsed["choices"][0]
                                    if isinstance(first, dict):
                                        return str(
                                            first.get("text")
                                            or first.get("content")
                                            or ""
                                        )
                                    return str(first)
                            return str(parsed)
                        except Exception:
                            return out
        except Exception:
            pass

        # deterministic fallback
        return prompt

    def stream(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[dict[str, Any]] = None,
    ) -> Iterable[str]:
        """Streaming implementation for Ollama via the local HTTP API.

        Attempts to call the Ollama `/api/chat` endpoint for structured messages
        or `/api/generate` endpoint for prompts, yielding incremental text pieces
        as they arrive. Falls back to the deterministic `summarize()` chunking
        when streaming isn't available and strict=False was explicitly selected.
        """
        if not self.strict:
            warnings.warn(
                "Ollama strict=False enables legacy streaming/offline fallbacks; "
                "returned text may not be model output.",
                RuntimeWarning,
                stacklevel=2,
            )
        import json
        from urllib.request import Request

        # Build payload and determine endpoint
        payload: dict[str, Any] = {"stream": True}
        if self.model:
            payload["model"] = self.model

        flattened = flatten_message_inputs(messages)
        has_messages = bool(flattened)
        if has_messages:
            payload["messages"] = flattened
            endpoint = "/api/chat"
        else:
            # flatten
            payload["prompt"] = "\n".join(
                str(item.get("content") or "")
                for item in flattened
                if isinstance(item, dict)
            )
            endpoint = "/api/generate"
        _apply_ollama_settings(payload, settings, endpoint)

        url = endpoint_url(self.host, self.port, endpoint)

        req = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        request_timeout = self._request_timeout(settings)
        yielded = False
        try:
            with urlopen(req, timeout=request_timeout) as resp:
                # iterate lines as they arrive
                while True:
                    chunk = resp.readline()
                    if not chunk:
                        break
                    try:
                        s = chunk.decode("utf-8").strip()
                    except Exception:
                        if self.strict:
                            raise ModelitoBadResponseError("Ollama stream is not UTF-8")
                        try:
                            s = str(chunk)
                        except Exception:
                            continue
                    if not s:
                        continue
                    # Some servers prefix SSE lines with 'data: '
                    if s.startswith("data: "):
                        s2 = s[6:]
                    else:
                        s2 = s
                    # Try JSON parse
                    try:
                        obj = json.loads(s2)
                    except Exception as exc:
                        if self.strict:
                            raise ModelitoBadResponseError(
                                "Invalid Ollama stream JSON"
                            ) from exc
                        yielded = True
                        yield s2
                        continue
                    # Extract plausible text fields based on endpoint
                    if isinstance(obj, dict):
                        if "error" in obj:
                            raise ModelitoProviderError(str(obj["error"]))
                        if self.strict:
                            self._validate_response_model(obj)
                            message = obj.get("message")
                            content = (
                                message.get("content")
                                if isinstance(message, dict)
                                else obj.get("response")
                            )
                            # Reasoning and tool-call chunks may carry no
                            # answer text. Current Ollama sends content "",
                            # but an omitted field is not malformed when the
                            # chunk carries another documented channel.
                            if content is None:
                                carrier = (
                                    message if isinstance(message, dict) else obj
                                )
                                if "thinking" in carrier or "tool_calls" in carrier:
                                    content = ""
                            if "message" in obj and (
                                not isinstance(message, dict)
                                or (
                                    "content" in message
                                    and not isinstance(message["content"], str)
                                )
                            ):
                                raise ModelitoBadResponseError(
                                    "Malformed Ollama stream message"
                                )
                            if "response" in obj and not isinstance(
                                obj["response"], str
                            ):
                                raise ModelitoBadResponseError(
                                    "Malformed Ollama stream text"
                                )
                            if isinstance(content, str) and content:
                                yielded = True
                                yield content
                            if obj.get("done") is True:
                                return
                            if not isinstance(content, str):
                                raise ModelitoBadResponseError(
                                    "Ollama stream has no text"
                                )
                            continue
                        # /api/chat returns message.content in streaming mode
                        if (
                            has_messages
                            and "message" in obj
                            and isinstance(obj["message"], dict)
                        ):
                            content = obj["message"].get("content")
                            if content:
                                yielded = True
                                yield str(content)
                                continue
                        # common shapes for /api/generate and other endpoints
                        if "token" in obj and isinstance(obj.get("token"), str):
                            yielded = True
                            yield str(obj.get("token") or "")
                            continue
                        if "text" in obj and isinstance(obj.get("text"), str):
                            yielded = True
                            yield str(obj.get("text") or "")
                            continue
                        if "output" in obj:
                            out = obj.get("output")
                            if isinstance(out, str):
                                yielded = True
                                yield out
                                continue
                            if isinstance(out, list) and out:
                                first = out[0]
                                if isinstance(first, dict):
                                    yielded = True
                                    yield str(
                                        first.get("content") or first.get("text") or ""
                                    )
                                    continue
                                yielded = True
                                yield str(first)
                                continue
                        choices = obj.get("choices")
                        if isinstance(choices, list) and choices:
                            first = choices[0]
                            if isinstance(first, dict):
                                delta = first.get("delta") or first.get("message") or {}
                                if isinstance(delta, dict) and "content" in delta:
                                    yielded = True
                                    yield str(delta.get("content") or "")
                                    continue
                                if "text" in first:
                                    yielded = True
                                    yield str(first.get("text") or "")
                                    continue
                    if self.strict:
                        raise ModelitoBadResponseError(
                            "Ollama stream event is not an object"
                        )
                    # Fallback: yield the raw string
                    yielded = True
                    yield s2
                if self.strict:
                    raise ModelitoBadResponseError("Ollama stream ended before done")
                return
        except Exception as exc:
            if self.strict or yielded:
                # Never append fallback text after real streamed output.
                self._raise_request_error(exc)
            # fallback deterministic chunked output
            text = self.summarize(flattened, settings=settings)
            if not text:
                return
            for i in range(0, len(text), 64):
                yield text[i : i + 64]
            return

    def embed(self, texts: Iterable[str], **kwargs: Any) -> List[List[float]]:
        """Embedding surface for tests: delegate to the embeddings helper."""
        try:
            from .embeddings import embed_texts
        except Exception:
            from modelito.embeddings import embed_texts

        texts_list = [str(t) for t in (texts or [])]
        dim = int(kwargs.get("dim", 8))
        return embed_texts(texts_list, dim=dim)

    def _fallback_raw_response(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Generate a deterministic OpenAI-compatible fallback completion."""
        created = int(time.time())
        model = payload.get("model", self.model or "unknown")
        messages = payload.get("messages", [])
        parts: List[str] = []
        if isinstance(messages, list):
            for item in messages:
                if isinstance(item, dict):
                    content = item.get("content")
                    if isinstance(content, str) and content:
                        parts.append(content)
                elif isinstance(item, str):
                    parts.append(item)
        text = "\n".join(parts) or "fallback"
        return {
            "id": f"chatcmpl-modelito-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            },
        }

    def raw_complete(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send raw OpenAI-compatible chat completion payload to Ollama's /v1/chat/completions.

        Args:
            payload: OpenAI-compatible chat completion request payload.

        Returns:
            The parsed JSON response as a dict, preserving all fields.
            In non-strict mode, returns a deterministic fallback on errors.

        Raises:
            ModelitoBadResponseError: In strict mode, if the response is not a
                completion object with a non-empty ``choices`` list.
            ModelitoConnectionError: In strict mode, if the endpoint is unreachable.
            ModelitoTimeoutError: In strict mode, if the request times out.
            ModelitoProviderError: In strict mode, for HTTP errors, ``error``
                response bodies, and other provider errors.
        """
        # Shallow copy only: raw_complete only adds/overrides top-level transport
        # keys ("model").  Nested OpenAI-compatible structures such as messages,
        # tools, tool_choice, and response_format are intentionally not deep-copied
        # so callers can pass large payloads without unnecessary allocation.
        request_payload = dict(payload or {})
        request_payload["stream"] = False

        # Set model if absent, but don't overwrite an explicit model.
        if "model" not in request_payload and self.model:
            request_payload["model"] = self.model

        try:
            url = endpoint_url(self.host, self.port, "/v1/chat/completions")
            # Strict completions are single-attempt, like strict summaries: a
            # retried POST after a timeout can run the generation twice.
            if self.strict:
                data = json_post(
                    url,
                    request_payload,
                    timeout=self.timeout,
                    policy=TransportPolicy(timeout=self.timeout, max_attempts=1),
                )
            else:
                data = json_post(url, request_payload, timeout=self.timeout)
            if self.strict:
                return validate_raw_completion(data)
            if isinstance(data, dict):
                return data
        except Exception as exc:
            if self.strict:
                self._raise_request_error(exc)

        # Non-strict fallback.
        return self._fallback_raw_response(request_payload)

    def raw_stream(self, payload: dict[str, Any]) -> Iterable[dict[str, Any]]:
        """Stream raw OpenAI-compatible chat completion events from Ollama's /v1/chat/completions.

        Args:
            payload: OpenAI-compatible chat completion request payload.

        Yields:
            Parsed JSON dictionaries from Server-Sent Events, one per event.
            Does not yield the [DONE] marker.

        Raises:
            ModelitoBadResponseError: In strict mode, if event parsing fails or
                the stream ends before the ``[DONE]`` marker.
            ModelitoConnectionError: In strict mode, if the endpoint is unreachable.
            ModelitoTimeoutError: In strict mode, if the request times out.
            ModelitoProviderError: In strict mode, for HTTP errors and error
                events delivered inside the stream.

        Non-strict mode substitutes deterministic fallback events only when the
        request fails before any event was yielded; a failure after real events
        were yielded is always raised, never padded with fallback output.
        """
        # Shallow copy only: raw_stream only adds/overrides top-level transport
        # keys ("model", "stream").  Nested OpenAI-compatible structures such as
        # messages, tools, tool_choice, and response_format are intentionally not
        # deep-copied so callers can pass large payloads without unnecessary
        # allocation.
        request_payload = dict(payload or {})

        # Set model if absent, but don't overwrite an explicit model.
        if "model" not in request_payload and self.model:
            request_payload["model"] = self.model

        # Force streaming.
        request_payload["stream"] = True

        # raw_stream uses urlopen directly instead of json_post because it needs
        # access to the response iterator to parse SSE data: frames incrementally.
        # json_post reads the full response body before returning, which is
        # incompatible with a streaming response.
        yielded = False
        try:
            url = endpoint_url(self.host, self.port, "/v1/chat/completions")
            req = Request(
                url,
                data=_json.dumps(request_payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )

            with urlopen(req, timeout=self.timeout) as resp:
                for event in iter_raw_stream_events(
                    resp.readline, strict=self.strict
                ):
                    yielded = True
                    yield event
            return
        except ModelitoProviderError:
            # An explicit error event is a server response, not an unavailable
            # transport. Never replace it with a fabricated successful reply.
            raise
        except Exception as exc:
            if self.strict or yielded:
                self._raise_request_error(exc)

        # Non-strict fallback: yield deterministic stream events.
        created = int(time.time())
        model = request_payload.get("model", self.model or "unknown")
        event_id = f"chatcmpl-modelito-{uuid.uuid4().hex}"

        # Initial role chunk
        yield {
            "id": event_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant"},
                    "finish_reason": None,
                }
            ],
        }

        # Content chunk(s)
        messages = request_payload.get("messages", [])
        parts: List[str] = []
        if isinstance(messages, list):
            for item in messages:
                if isinstance(item, dict):
                    content = item.get("content")
                    if isinstance(content, str) and content:
                        parts.append(content)
                elif isinstance(item, str):
                    parts.append(item)

        text = "\n".join(parts) or "fallback"
        chunk_size = 64
        if isinstance(request_payload, dict) and "chunk_size" in request_payload:
            try:
                chunk_size = max(
                    1, int(request_payload.get("chunk_size") or chunk_size)
                )
            except Exception:
                chunk_size = 64

        for start in range(0, len(text), chunk_size):
            chunk = text[start : start + chunk_size]
            if not chunk:
                continue

            yield {
                "id": event_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": chunk},
                        "finish_reason": None,
                    }
                ],
            }

        # Final stop chunk
        yield {
            "id": event_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {},
                    "finish_reason": "stop",
                }
            ],
        }
