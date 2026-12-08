"""Strict, transport-independent Responses API output mapping (internal).

No provider advertises this parser as a callable API. The caller must establish
the transport deadline, request fidelity, credential and storage policy first.
"""
from __future__ import annotations

import json
from typing import Any

from ._responses_errors import responses_error_code, responses_failure
from .exceptions import (
    ModelitoBadResponseError,
    ModelitoModelMismatchError,
    ModelitoUnsupportedCapabilityError,
)
from .messages import (
    AnswerPart,
    ChatOptions,
    ReasoningPart,
    ReasoningStatus,
    Response,
    ResponseStatus,
    validate_typed_response,
)


def _bad() -> ModelitoBadResponseError:
    # Never include generated text, opaque state or provider error bodies.
    return ModelitoBadResponseError("Invalid or unsupported Responses API output")


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _bad()
    return value


def _array(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise _bad()
    return value


def _text(value: Any, *, nonempty: bool = False) -> str:
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise _bad()
    return value


def _count(value: Any) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise _bad()
    return value


def parse_responses_output(
    payload: dict[str, Any], *, requested_model: str, options: ChatOptions
) -> Response:
    """Map one terminal native response, without guessing answer boundaries.

    Exact model identity only; alias-to-snapshot policy is future adapter work.
    A single unphased assistant item is the bounded legacy text-only mapping.
    Mixed/multiple unphased assistant items are ambiguous and rejected.
    """
    if options.capture_continuation:
        raise ModelitoUnsupportedCapabilityError("Responses continuation is not implemented")
    body = _object(payload)
    if body.get("object") != "response":
        raise _bad()
    _text(body.get("id"), nonempty=True)
    native_status = _text(body.get("status"), nonempty=True)
    if native_status == "failed" or body.get("error") is not None:
        raise responses_failure("Responses API reported a failure", responses_error_code(body.get("error")), 200)
    if native_status not in {"completed", "incomplete", "cancelled"}:
        raise _bad()
    model = _text(body.get("model"), nonempty=True)
    if model != requested_model:
        raise ModelitoModelMismatchError("Responses API returned a different model ID")
    output = [_object(item) for item in _array(body.get("output"))]
    messages = [item for item in output if item.get("type") == "message"]
    unphased = [item for item in messages if item.get("phase") is None]
    if unphased and len(messages) != 1:
        raise _bad()

    answers: list[AnswerPart] = []
    commentary: list[AnswerPart] = []
    reasoning: list[ReasoningPart] = []
    seen_ids: set[str] = set()
    index = 0
    opaque = refused = tool_call = False
    item_incomplete = False

    for item in output:
        kind = _text(item.get("type"), nonempty=True)
        source_id = _text(item.get("id"), nonempty=True)
        if source_id in seen_ids:
            raise _bad()
        seen_ids.add(source_id)
        item_status = item.get("status")
        if item_status is not None and item_status not in (
            "completed", "incomplete", "in_progress"
        ):
            raise _bad()
        if item_status in ("incomplete", "in_progress"):
            item_incomplete = True
        if kind == "message":
            if item.get("role") != "assistant" or item_status is None:
                raise _bad()
            phase = item.get("phase")
            if phase not in (None, "commentary", "final_answer"):
                raise _bad()
            for part in _array(item.get("content")):
                part = _object(part)
                if part.get("type") == "output_text":
                    text = _text(part.get("text"))
                    target = commentary if phase == "commentary" else answers
                    target.append(AnswerPart(text, index, source_id))
                elif part.get("type") == "refusal":
                    _text(part.get("refusal"))
                    refused = True
                else:
                    raise _bad()
                index += 1
        elif kind == "reasoning":
            summary = _array(item.get("summary"))
            native_content = item.get("content")
            content = [] if native_content is None else _array(native_content)
            # There is no specified shared order between the two representations.
            # Do not concatenate summary and exposed reasoning as one chronology.
            if summary and content:
                raise _bad()
            encrypted = item.get("encrypted_content")
            if encrypted is not None:
                opaque |= bool(_text(encrypted, nonempty=True))
            for part in summary or content:
                part = _object(part)
                expected = "summary_text" if summary else "reasoning_text"
                if part.get("type") != expected:
                    raise _bad()
                text = _text(part.get("text"))
                if options.capture_reasoning:
                    reasoning.append(
                        ReasoningPart(
                            "summary" if summary else "unclassified",
                            text, index, source_id,
                        )
                    )
                index += 1
        elif kind == "function_call":
            _text(item.get("call_id"), nonempty=True)
            _text(item.get("name"), nonempty=True)
            _text(item.get("arguments"))
            tool_call = True
        else:
            # No generic interpretation of other tools or opaque item types.
            raise _bad()

    if native_status == "completed" and item_incomplete:
        raise _bad()
    if unphased and tool_call:
        # An unlabelled preamble in a tool-using response is not a final answer.
        raise _bad()
    text = "".join(part.text for part in answers)
    status: ResponseStatus
    if native_status != "completed":
        status = "incomplete"
    elif refused:
        status = "refused"
    elif tool_call:
        status = "tool_call"
    elif not text:
        status = "no_answer"
    else:
        status = "completed"

    reasoning_status: ReasoningStatus
    if not options.capture_reasoning:
        reasoning_status = "not_requested"
    elif any(part.text for part in reasoning):
        reasoning_status = "available"
    elif opaque:
        reasoning_status = "opaque_only"
    else:
        reasoning_status = "not_returned"

    raw_usage = body.get("usage")
    usage = {} if raw_usage is None else _object(raw_usage)
    raw_details = usage.get("output_tokens_details")
    details = {} if raw_details is None else _object(raw_details)
    tokens_in = _count(usage.get("input_tokens"))
    tokens_out = _count(usage.get("output_tokens"))
    reasoning_tokens = _count(details.get("reasoning_tokens"))
    total = _count(usage.get("total_tokens"))
    if (tokens_out is not None and reasoning_tokens is not None
            and reasoning_tokens > tokens_out):
        raise _bad()
    if (total is not None and tokens_in is not None and tokens_out is not None
            and total != tokens_in + tokens_out):
        raise _bad()

    metadata: dict[str, Any] = {
        "native_status": native_status,
        "commentary_parts": tuple(commentary),
    }
    incomplete_details = body.get("incomplete_details")
    if incomplete_details is not None:
        if native_status != "incomplete":
            raise _bad()
        reason = _text(_object(incomplete_details).get("reason"), nonempty=True)
        # Only expose the documented categorical reasons, not arbitrary text.
        metadata["incomplete_reason"] = (
            reason if reason in {"max_output_tokens", "content_filter"} else "unknown"
        )
    raw = None
    if options.capture_raw:
        try:
            raw = json.loads(json.dumps(body, allow_nan=False))
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise _bad() from None
    response = Response(
        text=text,
        raw=raw,
        model=model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        answer_parts=tuple(answers),
        reasoning_parts=tuple(reasoning),
        reasoning_status=reasoning_status,
        reasoning_tokens=reasoning_tokens,
        status=status,
        provider="openai",
        api_family="responses",
        requested_model=requested_model,
        adapter_version="responses-output-v1",
        provider_metadata=metadata,
    )
    return validate_typed_response(response, options)
