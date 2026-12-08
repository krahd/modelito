"""Internal bounded Responses request path; no registered provider yet."""

from __future__ import annotations

import http.client
import json
import math
import re
import threading
import time
from typing import Any, Iterable
from urllib.error import URLError
from urllib.request import Request

from ._http_deadline import CancellationToken, urlopen
from ._responses_errors import responses_failure, responses_http_error_code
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


def _http_failure(response) -> ModelitoProviderError:
    status = response.status
    code = None
    if status >= 400 and response.headers.get_content_type() == "application/json":
        limit = 8192
        data = response.read(limit + 1)
        length = response.headers.get("Content-Length")
        if length is None or length.strip() == str(len(data)):
            code = responses_http_error_code(data)
    category = {
        400: "request rejected", 401: "authentication rejected",
        403: "permission denied", 404: "resource unavailable",
        429: "rate limit or quota", 402: "billing or payment required",
    }.get(status, "request failed")
    return responses_failure(f"Responses API {category} (HTTP {status})", code, status)


def _control_evidence(payload: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """Report requested versus provider-reported controls without inference.

    Contradictions of fixed safety controls or an increased output budget
    invalidate the result. Missing/null evidence is not a verified setting.
    """
    names = ("store", "background", "stream", "truncation", "max_output_tokens",
             "temperature", "top_p", "reasoning")
    requested = {name: payload[name] for name in names if name in payload}
    reported: dict[str, Any] = {}
    for name in names:
        if name not in body:
            continue
        value = body[name]
        if value is None:
            reported[name] = None
            continue
        if name in ("store", "background", "stream"):
            valid = type(value) is bool and value is payload[name]
        elif name == "truncation":
            valid = value == "disabled"
        elif name == "max_output_tokens":
            valid = type(value) is int and 0 < value <= payload[name]
        elif name in ("temperature", "top_p"):
            valid = type(value) in (int, float) and 0 <= value <= (2 if name == "temperature" else 1)
        else:
            valid = isinstance(value, dict)
            if valid:
                selected = {}
                for field, allowed in (
                    ("effort", ("none", "minimal", "low", "medium", "high", "xhigh", "max")),
                    ("summary", ("auto", "concise", "detailed")),
                    ("mode", ("standard", "pro")),
                ):
                    if field in value:
                        if value[field] is not None and value[field] not in allowed:
                            raise ModelitoBadResponseError("Responses API reported unsupported control evidence")
                        selected[field] = value[field]
                value = selected
        if not valid:
            raise ModelitoBadResponseError("Responses API reported invalid or conflicting controls")
        reported[name] = value
    return {"requested_controls": requested, "reported_controls": reported}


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
        valid_timeout = math.isfinite(timeout) and 0 < timeout <= threading.TIMEOUT_MAX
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
    failure_status = None
    try:
        with urlopen(
            request, timeout=remaining(), cancellation=CancellationToken(),
            follow_redirects=False, use_proxies=False, return_http_errors=True,
        ) as response:
            if response.status != 200:
                failure_status = response.status
                raise _http_failure(response)
            if response.headers.get_content_type() != "application/json":
                raise ModelitoBadResponseError("Responses API returned a non-JSON response")
            request_ids = response.headers.get_all("x-request-id", [])
            body = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(body) > _MAX_RESPONSE_BYTES or response.length not in (None, 0):
                raise ModelitoBadResponseError("Responses API body exceeds limit or is incomplete")
    except (OSError, http.client.HTTPException) as exc:
        if failure_status is not None:
            raise responses_failure(f"Responses API request failed (HTTP {failure_status})",
                                    None, failure_status) from None
        if isinstance(exc, TimeoutError) or (isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)):
            raise ModelitoTimeoutError("Responses request deadline exceeded") from None
        if isinstance(exc, http.client.HTTPException):
            raise ModelitoBadResponseError("Responses API transport returned an invalid response") from None
        raise ModelitoConnectionError("Responses connection failed") from None
    remaining()
    try:
        decoded = loads(body.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ModelitoBadResponseError("Responses API returned invalid JSON") from None
    result = parse_responses_output(decoded, requested_model=model, options=options)
    result.provider_metadata.update(_control_evidence(payload, decoded))
    if len(request_ids) == 1:
        candidate = request_ids[0]
        # Do not copy arbitrary header text or an echoed credential.
        if candidate != api_key and re.fullmatch(r"req_[A-Za-z0-9_-]{1,128}", candidate):
            result.request_id = candidate
    result.adapter_version = "responses-http-v1"
    remaining()
    return result
