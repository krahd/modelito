"""Explicit typed text adapters for Anthropic Messages and Gemini GenerateContent."""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.request import Request

from . import _strict_json
from ._http_deadline import CancellationToken, urlopen
from .exceptions import (
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoConnectionError,
    ModelitoProviderError,
    ModelitoTimeoutError,
    ModelitoUnsupportedCapabilityError,
)
from .messages import (
    AnswerPart,
    ChatOptions,
    ReasoningPart,
    ReasoningStatus,
    Response,
    ResponseStatus,
    validate_chat_messages,
    validate_typed_response,
)
from .provider import MessageInput

_MAX_RESPONSE = 16 * 1024 * 1024
_ANTHROPIC_OUTCOMES: dict[str, ResponseStatus] = {
    "end_turn": "completed",
    "stop_sequence": "completed",
    "max_tokens": "incomplete",
    "model_context_window_exceeded": "incomplete",
    "pause_turn": "incomplete",
    "refusal": "refused",
    "tool_use": "tool_call",
}
_GEMINI_OUTCOMES: dict[str, ResponseStatus] = {
    "STOP": "completed",
    "MAX_TOKENS": "incomplete",
    "SAFETY": "refused",
    "RECITATION": "refused",
    "BLOCKLIST": "refused",
    "PROHIBITED_CONTENT": "refused",
    "SPII": "refused",
    "LANGUAGE": "refused",
}


def _invalid() -> ModelitoBadResponseError:
    return ModelitoBadResponseError(
        "Hosted API returned an unsupported or malformed response"
    )


def _object(value: Any) -> dict:
    if not isinstance(value, dict):
        raise _invalid()
    return value


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise _invalid()
    return value


def _outcome(value: Any, mapping: dict[str, ResponseStatus]) -> ResponseStatus:
    reason = _text(value)
    if reason not in mapping:
        raise _invalid()
    return mapping[reason]


def _request_json(request: Request, timeout: float) -> dict:
    try:
        with urlopen(
            request,
            timeout=timeout,
            cancellation=CancellationToken(),
            follow_redirects=False,
            use_proxies=False,
            strict_ndjson=True,
        ) as response:
            if response.status != 200:
                raise ModelitoProviderError(
                    f"Hosted API request failed (HTTP {response.status})"
                )
            if (
                response.headers.get_content_type() != "application/json"
                or response.headers.get("Content-Encoding") not in (None, "identity")
            ):
                raise _invalid()
            body = response.read(_MAX_RESPONSE + 1)
            if len(body) > _MAX_RESPONSE or response.length not in (None, 0):
                raise _invalid()
    except HTTPError as exc:
        exc.close()
        raise ModelitoProviderError(
            f"Hosted API request failed (HTTP {exc.code})"
        ) from None
    except TimeoutError:
        raise ModelitoTimeoutError("Hosted API deadline exceeded") from None
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise ModelitoTimeoutError("Hosted API deadline exceeded") from None
        raise ModelitoConnectionError("Hosted API connection failed") from None
    except http.client.HTTPException:
        raise _invalid() from None
    except OSError:
        raise ModelitoConnectionError("Hosted API connection failed") from None
    try:
        return _object(_strict_json.loads(body.decode("utf-8")))
    except (ValueError, RecursionError, OverflowError):
        raise _invalid() from None


def _conversation(
    messages: Iterable[MessageInput],
) -> tuple[str | None, list[dict[str, str]]]:
    validated = validate_chat_messages(messages)
    system = (
        validated.pop(0)["content"]
        if validated and validated[0]["role"] == "system"
        else None
    )
    if (
        not validated
        or validated[0]["role"] != "user"
        or any(msg["role"] == "system" for msg in validated)
    ):
        raise ModelitoConfigurationError(
            "Use one optional leading system message and user-led history"
        )
    return system, validated


def _controls(settings: dict[str, Any] | None, extra: str) -> dict[str, Any]:
    if not isinstance(settings, dict) or settings.keys() - {"max_output_tokens", extra}:
        raise ModelitoConfigurationError("Invalid or unsupported hosted chat settings")
    limit = settings.get("max_output_tokens")
    if type(limit) is not int or limit <= 0:
        raise ModelitoConfigurationError("Supply a positive max_output_tokens")
    return settings


def _reasoning_status(
    options: ChatOptions,
    parts: list[ReasoningPart],
    opaque: bool,
) -> ReasoningStatus:
    if not options.capture_reasoning:
        return "not_requested"
    if parts:
        return "available"
    return "opaque_only" if opaque else "not_returned"


class _HostedTextProvider:
    supports_typed_chat = True
    provider: str
    api_family: str
    key_header: str

    def __init__(
        self,
        model: str | None = None,
        *,
        api_key: str | None = None,
        timeout: float | None = None,
    ) -> None:
        if not isinstance(model, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", model
        ):
            raise ModelitoConfigurationError(
                "Hosted chat requires an explicit model ID"
            )
        if not isinstance(api_key, str) or not re.fullmatch(r"[!-~]+", api_key):
            raise ModelitoConfigurationError("Hosted chat requires an explicit API key")
        if (
            timeout is None
            or type(timeout) not in (int, float)
            or not 0 < timeout <= threading.TIMEOUT_MAX
        ):
            raise ModelitoConfigurationError(
                "Hosted chat requires a finite positive timeout"
            )
        self.model = model
        self._api_key = api_key
        self._timeout = timeout

    def chat_typed(
        self,
        messages: Iterable[MessageInput],
        settings: dict[str, Any] | None = None,
        *,
        options: ChatOptions,
    ) -> Response:
        if not isinstance(options, ChatOptions):
            raise ModelitoConfigurationError("Hosted chat requires ChatOptions")
        if options.capture_continuation:
            raise ModelitoUnsupportedCapabilityError(
                "Hosted text chat has no continuation"
            )
        if getattr(self, "_modelito_explicit_strict", True) is not True or getattr(
            self,
            "_modelito_ignored_constructor_kwargs",
            False,
        ):
            raise ModelitoConfigurationError(
                "Hosted chat cannot honour unapplied configuration"
            )
        deadline = time.monotonic() + self._timeout
        url, payload, extra_headers = self._request(messages, settings)
        try:
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode(
                "utf-8"
            )
        except (ValueError, TypeError, RecursionError):
            raise ModelitoConfigurationError("Invalid hosted request data") from None
        request = Request(
            url,
            data=encoded,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                self.key_header: self._api_key,
                **extra_headers,
            },
        )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ModelitoTimeoutError("Hosted API deadline exceeded")
        body = _request_json(request, remaining)
        result = self._parse(body, options, payload)
        result.provider = self.provider
        result.api_family = self.api_family
        result.requested_model = self.model
        result.adapter_version = self.api_family + "-http-v1"
        result.raw = body if options.capture_raw else None
        validate_typed_response(result, options)
        if time.monotonic() >= deadline:
            raise ModelitoTimeoutError("Hosted API deadline exceeded")
        return result

    def _request(self, messages, settings) -> tuple[str, dict, dict[str, str]]:
        raise NotImplementedError

    def _parse(self, body: dict, options: ChatOptions, payload: dict) -> Response:
        raise NotImplementedError

    def list_models(self) -> list[str]:
        raise ModelitoUnsupportedCapabilityError(
            "Hosted discovery is unavailable on this route"
        )

    def summarize(self, messages, settings=None) -> str:
        raise ModelitoUnsupportedCapabilityError(
            "Use Client.chat with explicit ChatOptions"
        )


class AnthropicMessagesProvider(_HostedTextProvider):
    """Text-only synchronous Anthropic Messages with explicit capture policy."""

    provider = "anthropic"
    api_family = "messages"
    key_header = "x-api-key"

    def _request(self, messages, settings):
        controls = _controls(settings, "thinking")
        system, history = _conversation(messages)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": history,
            "max_tokens": controls["max_output_tokens"],
            "stream": False,
        }
        if system is not None:
            payload["system"] = system
        if "thinking" in controls:
            policy = controls["thinking"]
            if policy == "disabled":
                payload["thinking"] = {"type": "disabled"}
            elif policy in ("summarized", "omitted"):
                payload["thinking"] = {"type": "adaptive", "display": policy}
            else:
                raise ModelitoConfigurationError(
                    "Unsupported Anthropic thinking policy"
                )
        return (
            "https://api.anthropic.com/v1/messages",
            payload,
            {"anthropic-version": "2023-06-01"},
        )

    def _parse(self, body, options, payload):
        if (
            body.get("type") != "message"
            or body.get("role") != "assistant"
            or body.get("model") != self.model
        ):
            raise _invalid()
        reason = body.get("stop_reason")
        status = _outcome(reason, _ANTHROPIC_OUTCOMES)
        if not isinstance(body.get("content"), list):
            raise _invalid()
        answers: list[AnswerPart] = []
        reasoning: list[ReasoningPart] = []
        opaque = tools = False
        for index, raw in enumerate(body["content"]):
            item = _object(raw)
            kind = item.get("type")
            if kind == "text":
                text = _text(item.get("text"))
                if text and status != "refused":
                    answers.append(AnswerPart(text, index))
            elif kind == "thinking":
                text = _text(item.get("thinking"))
                opaque |= bool(_text(item.get("signature")))
                if text and options.capture_reasoning:
                    kind = (
                        "summary"
                        if payload.get("thinking", {}).get("display") == "summarized"
                        else "unclassified"
                    )
                    reasoning.append(ReasoningPart(kind, text, index))
            elif kind == "redacted_thinking":
                opaque |= bool(_text(item.get("data")))
            elif kind == "tool_use":
                _text(item.get("id"))
                _text(item.get("name"))
                _object(item.get("input"))
                tools = True
            else:
                raise _invalid()
        if tools != (status == "tool_call"):
            raise _invalid()
        usage = _object(body.get("usage"))
        return Response(
            "".join(part.text for part in answers),
            model=self.model,
            status="no_answer" if status == "completed" and not answers else status,
            finish_reason=reason,
            tokens_in=usage.get("input_tokens"),
            tokens_out=usage.get("output_tokens"),
            reasoning_tokens=usage.get("thinking_tokens"),
            answer_parts=tuple(answers),
            reasoning_parts=tuple(reasoning),
            reasoning_status=_reasoning_status(options, reasoning, opaque),
        )


class GeminiGenerateContentProvider(_HostedTextProvider):
    """Text-only Gemini Developer API GenerateContent with one candidate."""

    provider = "google"
    api_family = "generate-content"
    key_header = "x-goog-api-key"

    def _request(self, messages, settings):
        controls = _controls(settings, "include_thoughts")
        system, history = _conversation(messages)
        contents = [
            {
                "role": "model" if msg["role"] == "assistant" else "user",
                "parts": [{"text": msg["content"]}],
            }
            for msg in history
        ]
        config: dict[str, Any] = {
            "maxOutputTokens": controls["max_output_tokens"],
            "candidateCount": 1,
        }
        if "include_thoughts" in controls:
            include = controls["include_thoughts"]
            if type(include) is not bool:
                raise ModelitoConfigurationError("include_thoughts must be a boolean")
            config["thinkingConfig"] = {"includeThoughts": include}
        payload: dict[str, Any] = {"contents": contents, "generationConfig": config}
        if system is not None:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        return (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            payload,
            {},
        )

    def _parse(self, body, options, _payload):
        if "error" in body:
            raise _invalid()
        candidates = body.get("candidates", [])
        if not isinstance(candidates, list) or len(candidates) > 1:
            raise _invalid()
        model = body.get("modelVersion")
        usage = _object(body.get("usageMetadata", {}))
        answers: list[AnswerPart] = []
        reasoning: list[ReasoningPart] = []
        opaque = False
        if candidates:
            candidate = _object(candidates[0])
            if "index" in candidate and (
                type(candidate["index"]) is not int or candidate["index"] != 0
            ):
                raise _invalid()
            reason = _text(candidate.get("finishReason"))
            status = _outcome(reason, _GEMINI_OUTCOMES)
            model = _text(model)
            if not model:
                raise _invalid()
            content = _object(candidate.get("content", {}))
            if content.get("role", "model") != "model":
                raise _invalid()
            parts = content.get("parts", [])
            if not isinstance(parts, list):
                raise _invalid()
            for index, raw in enumerate(parts):
                item = _object(raw)
                if item.keys() - {"text", "thought", "thoughtSignature"}:
                    raise _invalid()
                thought = item.get("thought", False)
                if type(thought) is not bool:
                    raise _invalid()
                if "thoughtSignature" in item:
                    opaque |= bool(_text(item["thoughtSignature"]))
                text = _text(item.get("text", ""))
                if text and thought and options.capture_reasoning:
                    reasoning.append(ReasoningPart("summary", text, index))
                elif text and not thought and status != "refused":
                    answers.append(AnswerPart(text, index))
        else:
            reason = _text(_object(body.get("promptFeedback")).get("blockReason"))
            status = _outcome(reason, _GEMINI_OUTCOMES)
            if status != "refused":
                raise _invalid()
        return Response(
            "".join(part.text for part in answers),
            model=model,
            status="no_answer" if status == "completed" and not answers else status,
            finish_reason=reason,
            tokens_in=usage.get("promptTokenCount"),
            tokens_out=usage.get("candidatesTokenCount"),
            reasoning_tokens=usage.get("thoughtsTokenCount"),
            answer_parts=tuple(answers),
            reasoning_parts=tuple(reasoning),
            reasoning_status=_reasoning_status(options, reasoning, opaque),
        )
