"""Shared Server-Sent Events parsing and raw OpenAI-compatible validation.

Used by the urllib-based raw passthrough readers (``OllamaProvider`` and
``OpenAICompatibleHTTPProvider``) so stream termination, in-stream provider
errors, and response-shape checks follow one contract:

* Strict streams must end with ``data: [DONE]``; end-of-file before the marker
  raises ``ModelitoBadResponseError`` instead of looking like a complete reply.
* An event carrying an ``error`` member, or an SSE ``event: error`` frame,
  raises ``ModelitoProviderError``.
* SSE comments (``:`` lines), ``event``/``id``/``retry`` fields, CRLF line
  endings, and multi-line ``data`` fields are handled per the SSE format.
  Bare JSON lines (newline-delimited JSON without ``data:``) are still accepted
  for compatibility with lenient servers.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from .exceptions import ModelitoBadResponseError, ModelitoProviderError

DONE_MARKER = "[DONE]"


def iter_sse_data(
    readline: Callable[[], bytes], *, strict: bool
) -> Iterator[Tuple[Optional[str], str]]:
    """Yield ``(event_name, data)`` pairs from an SSE byte stream.

    ``readline`` must return one line of bytes (including its terminator) or
    ``b""`` at end-of-file. A pending event without a terminating blank line is
    dispatched at end-of-file. In strict mode undecodable UTF-8 raises
    ``ModelitoBadResponseError``; otherwise invalid bytes are replaced.

    Many OpenAI-compatible servers separate events with a single newline
    instead of a blank line. A new ``data`` line therefore first dispatches
    pending data that is already a complete JSON value or ``[DONE]``; genuine
    multi-line data, whose leading lines do not parse alone, is still joined.
    """
    data_lines: List[str] = []
    event_name: Optional[str] = None

    def dispatch() -> Optional[Tuple[Optional[str], str]]:
        nonlocal data_lines, event_name
        if not data_lines:
            event_name = None
            return None
        item = (event_name, "\n".join(data_lines))
        data_lines = []
        event_name = None
        return item

    def pending_is_complete() -> bool:
        pending = "\n".join(data_lines)
        if pending.strip() == DONE_MARKER:
            return True
        try:
            json.loads(pending)
        except ValueError:
            return False
        return True

    while True:
        raw_line = readline()
        if not raw_line:
            break
        if isinstance(raw_line, str):
            line = raw_line
        else:
            try:
                line = raw_line.decode("utf-8")
            except UnicodeDecodeError as exc:
                if strict:
                    raise ModelitoBadResponseError(
                        "stream is not valid UTF-8"
                    ) from exc
                line = raw_line.decode("utf-8", errors="replace")
        line = line.rstrip("\r\n")

        if not line.strip():
            item = dispatch()
            if item is not None:
                yield item
            continue
        if line.startswith(":"):
            continue  # SSE comment / keep-alive

        stripped = line.strip()
        if not data_lines and stripped[:1] in ("{", "["):
            # Newline-delimited JSON without an SSE field name.
            yield (event_name, stripped)
            event_name = None
            continue

        field, sep, value = line.partition(":")
        if not sep:
            value = ""
        elif value.startswith(" "):
            value = value[1:]
        if field == "data":
            if data_lines and pending_is_complete():
                item = dispatch()
                if item is not None:
                    yield item
            data_lines.append(value)
        elif field == "event":
            event_name = value or None
        # ``id``, ``retry`` and unknown fields carry no payload for us.

    item = dispatch()
    if item is not None:
        yield item


def _error_message(error: Any) -> str:
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str) and message:
            return message
    return str(error)


def raise_for_error_payload(data: Dict[str, Any], source: str) -> None:
    """Raise ``ModelitoProviderError`` when *data* reports a provider error."""
    if "error" in data and data["error"] is not None:
        raise ModelitoProviderError(f"{source}: {_error_message(data['error'])}")


def iter_raw_stream_events(
    readline: Callable[[], bytes], *, strict: bool, source: str = "raw_stream"
) -> Iterator[Dict[str, Any]]:
    """Yield validated OpenAI-compatible chunk dicts until ``[DONE]``.

    Strict mode raises on malformed events and on end-of-file before
    ``[DONE]``. Non-strict mode skips malformed events and accepts EOF as the
    end of the stream. Provider error events raise in both modes.
    """
    for event_name, data in iter_sse_data(readline, strict=strict):
        if data.strip() == DONE_MARKER:
            return
        try:
            event = json.loads(data)
        except json.JSONDecodeError as exc:
            if event_name == "error":
                raise ModelitoProviderError(f"{source}: {data}") from exc
            if strict:
                raise ModelitoBadResponseError(
                    f"{source}: unable to parse stream event: {data!r}"
                ) from exc
            continue
        if not isinstance(event, dict):
            if event_name == "error":
                raise ModelitoProviderError(f"{source}: {data}")
            if strict:
                raise ModelitoBadResponseError(
                    f"{source}: expected JSON object event, got {type(event).__name__}"
                )
            continue
        raise_for_error_payload(event, source)
        if event_name == "error":
            raise ModelitoProviderError(f"{source}: {data}")
        if strict and "choices" in event and not isinstance(event["choices"], list):
            raise ModelitoBadResponseError(f"{source}: stream event choices is not a list")
        yield event
    if strict:
        raise ModelitoBadResponseError(f"{source}: stream ended before [DONE]")


def validate_raw_completion(data: Any, *, source: str = "raw_complete") -> Dict[str, Any]:
    """Validate a strict raw OpenAI-compatible chat completion response."""
    if not isinstance(data, dict):
        raise ModelitoBadResponseError(f"{source}: server returned a non-dict JSON response")
    raise_for_error_payload(data, source)
    choices = data.get("choices")
    if "choices" not in data:
        raise ModelitoBadResponseError(f"{source}: server returned valid JSON but no choices")
    if not isinstance(choices, list) or not choices:
        raise ModelitoBadResponseError(f"{source}: choices must be a non-empty list")
    if not all(isinstance(choice, dict) for choice in choices):
        raise ModelitoBadResponseError(f"{source}: every choice must be a JSON object")
    return data
