"""Internal bounded Responses request path; no registered provider yet."""

from __future__ import annotations

import http.client
import json
import math
import time
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.request import Request

from ._http_deadline import CancellationToken, urlopen
from ._responses_output import parse_responses_output
from ._strict_json import loads
from .exceptions import (
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoConnectionError,
    ModelitoProviderError,
    ModelitoTimeoutError,
    ModelitoUnsupportedCapabilityError,
)
from .messages import ChatOptions, Response, validate_chat_messages

_RESPONSES_URL = "https://api.openai.com/v1/responses"
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024


def _configuration() -> ModelitoConfigurationError:
    return ModelitoConfigurationError("Invalid or unsupported Responses request settings")


def build_responses_request(
    messages: Iterable[Any], *, model: str, settings: dict[str, Any] | None,
    options: ChatOptions,
) -> dict[str, Any]:
    """Preserve text-only history and restrict the native request surface.

    Capture never changes the generation request. The caller must supply a
    token budget explicitly; no model-specific effort mapping is inferred.
    """
    if not isinstance(options, ChatOptions):
        raise _configuration()
    if options.capture_continuation:
        raise ModelitoUnsupportedCapabilityError("Responses continuation is not implemented")
    if not isinstance(model, str) or not model or model != model.strip():
        raise _configuration()
    validated = validate_chat_messages(messages)
    if not validated or not isinstance(settings, dict):
        raise _configuration()
    if set(settings) - {"max_output_tokens", "store", "reasoning", "temperature", "top_p"}:
        raise _configuration()
    maximum = settings.get("max_output_tokens")
    if type(maximum) is not int or maximum <= 0:
        raise _configuration()
    store = settings.get("store", False)
    if type(store) is not bool:
        raise _configuration()
    result: dict[str, Any] = {
        "model": model, "input": validated, "max_output_tokens": maximum,
        "store": store, "stream": False, "background": False,
        "truncation": "disabled",
    }
    if "reasoning" in settings:
        reasoning = settings["reasoning"]
        if not isinstance(reasoning, dict) or not reasoning or set(reasoning) - {"effort", "summary"}:
            raise _configuration()
        for name, allowed in (
            ("effort", ("none", "minimal", "low", "medium", "high", "xhigh", "max")),
            ("summary", ("auto", "concise", "detailed")),
        ):
            if name in reasoning and reasoning[name] not in allowed:
                raise _configuration()
        result["reasoning"] = dict(reasoning)
    for name, upper in (("temperature", 2), ("top_p", 1)):
        if name in settings:
            value = settings[name]
            if type(value) not in (float, int) or not 0 <= value <= upper:
                raise _configuration()
            result[name] = value
    return result


def _http_failure(status: int) -> ModelitoProviderError:
    category = {
        400: "request rejected", 401: "authentication rejected",
        403: "permission denied", 404: "resource unavailable",
        429: "rate limit or quota", 402: "billing or payment required",
    }.get(status, "request failed")
    return ModelitoProviderError(f"Responses API {category} (HTTP {status})")


def request_responses(
    messages: Iterable[Any], *, model: str, api_key: str,
    settings: dict[str, Any] | None, options: ChatOptions, timeout: float,
) -> Response:
    """One explicit synchronous POST to the verified official HTTPS origin.

    No SDK retries, redirects, ambient proxies, fallback or implicit
    credentials. A timeout is ambiguous delivery, not server cancellation.
    This private path is not advertised by Client or the provider registry.
    """
    if (not isinstance(api_key, str) or not api_key
            or any(not 33 <= ord(c) <= 126 for c in api_key)):
        raise ModelitoConfigurationError("An explicit valid API key is required")
    if type(timeout) not in (int, float):
        raise ModelitoConfigurationError("Timeout must be finite and positive")
    try:
        valid_timeout = math.isfinite(timeout) and timeout > 0
    except OverflowError:
        valid_timeout = False
    if not valid_timeout:
        raise ModelitoConfigurationError("Timeout must be finite and positive")
    deadline = time.monotonic() + timeout

    def remaining() -> float:
        budget = deadline - time.monotonic()
        if budget <= 0:
            raise ModelitoTimeoutError("Responses request deadline exceeded")
        return budget

    payload = build_responses_request(
        messages, model=model, settings=settings, options=options
    )
    try:
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise _configuration() from None
    request = Request(
        _RESPONSES_URL, data=encoded, method="POST",
        headers={"Authorization": "Bearer " + api_key,
                 "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urlopen(
            request, timeout=remaining(), cancellation=CancellationToken(),
            follow_redirects=False, use_proxies=False,
        ) as response:
            if response.status != 200:
                raise _http_failure(response.status)
            if response.headers.get_content_type() != "application/json":
                raise ModelitoBadResponseError("Responses API returned a non-JSON response")
            body = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(body) > _MAX_RESPONSE_BYTES or response.length not in (None, 0):
                raise ModelitoBadResponseError("Responses API body exceeds limit or is incomplete")
    except HTTPError as exc:
        exc.close()
        raise _http_failure(exc.code) from None
    except TimeoutError:
        raise ModelitoTimeoutError("Responses request deadline exceeded") from None
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise ModelitoTimeoutError("Responses request deadline exceeded") from None
        raise ModelitoConnectionError("Responses connection failed") from None
    except http.client.HTTPException:
        raise ModelitoBadResponseError("Responses API transport returned an invalid response") from None
    except OSError:
        raise ModelitoConnectionError("Responses connection failed") from None
    remaining()
    try:
        decoded = loads(body.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ModelitoBadResponseError("Responses API returned invalid JSON") from None
    result = parse_responses_output(decoded, requested_model=model, options=options)
    remaining()
    return result
