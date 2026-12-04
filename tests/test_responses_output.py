"""Deterministic native Responses payload fixtures; no SDK or paid calls."""
from copy import deepcopy

import pytest

from modelito._responses_output import parse_responses_output
from modelito.exceptions import (
    ModelitoBadResponseError,
    ModelitoProviderError,
    ModelitoUnsupportedCapabilityError,
)
from modelito.messages import ChatOptions


def message(identifier="msg_1", text=" M \n", phase="final_answer"):
    return {
        "type": "message", "id": identifier, "role": "assistant",
        "status": "completed", "phase": phase,
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def thought(summary="B", encrypted="opaque-secret"):
    return {
        "type": "reasoning", "id": "rs_1", "summary": [
            {"type": "summary_text", "text": summary}
        ], "encrypted_content": encrypted,
    }


def payload(*items, status="completed"):
    return {
        "id": "resp_1", "object": "response", "status": status,
        "model": "fixture-2026-12-04", "output": list(items),
        "usage": {"input_tokens": 5, "output_tokens": 10, "total_tokens": 15,
                  "output_tokens_details": {"reasoning_tokens": 7}},
    }


def parse(body, **kwargs):
    return parse_responses_output(
        body, requested_model="fixture-2026-12-04", options=ChatOptions(**kwargs)
    )


def test_exact_answer_parts_and_separate_summary_commentary():
    body = payload(
        message("msg_0", "B", "commentary"), thought(),
        message("msg_1", " M "), message("msg_2", "\n"),
    )
    original = deepcopy(body)
    response = parse(body, capture_reasoning=True)
    assert response.text == " M \n" and response.status == "completed"
    assert [p.source_id for p in response.answer_parts] == ["msg_1", "msg_2"]
    assert [p.block_index for p in response.answer_parts] == [2, 3]
    assert response.reasoning_text == "B"
    assert response.reasoning_parts[0].kind == "summary"
    assert response.reasoning_parts[0].source_id == "rs_1"
    assert response.provider_metadata["commentary_parts"][0].text == "B"
    assert response.tokens_out == 10 and response.reasoning_tokens == 7
    assert response.raw is None and response.continuation is None
    assert "opaque-secret" not in repr(response)
    assert body == original


def test_capture_independent_of_raw_and_reasoning():
    body = payload(thought(), message())
    default = parse(body)
    assert default.reasoning_status == "not_requested"
    assert default.reasoning_parts == () and default.raw is None
    raw = parse(body, capture_raw=True)
    assert raw.raw == body and raw.raw is not body
    assert raw.reasoning_parts == ()
    raw.raw["output"][0]["summary"].clear()
    assert body["output"][0]["summary"]


def test_opaque_absent_and_unclassified_reasoning_are_distinct():
    opaque = thought()
    opaque["summary"] = []
    assert parse(payload(opaque, message()), capture_reasoning=True).reasoning_status == "opaque_only"
    assert parse(payload(message()), capture_reasoning=True).reasoning_status == "not_returned"
    opaque["content"] = [{"type": "reasoning_text", "text": "native"}]
    response = parse(payload(opaque, message()), capture_reasoning=True)
    assert response.reasoning_parts[0].kind == "unclassified"


def test_unphased_single_message_is_supported_but_ambiguous_messages_fail():
    assert parse(payload(message(phase=None))).text == " M \n"
    with pytest.raises(ModelitoBadResponseError):
        parse(payload(message("a", phase=None), message("b")))
    with pytest.raises(ModelitoBadResponseError):
        parse(payload(message("a", phase=None), message("b", phase=None)))


def test_commentary_and_reasoning_cannot_become_answer():
    response = parse(payload(message(text="M", phase="commentary"), thought()),
                     capture_reasoning=True)
    assert response.text == "" and response.status == "no_answer"
    assert response.reasoning_text == "B"


@pytest.mark.parametrize("status", ["incomplete", "cancelled"])
def test_noncompleted_native_status_cannot_be_promoted(status):
    body = payload(message(text="M"), status=status)
    if status == "incomplete":
        body["incomplete_details"] = {"reason": "max_output_tokens"}
    response = parse(body)
    assert response.status == "incomplete" and response.text == "M"


def test_explicit_refusal_and_tool_call_are_not_completed_answers():
    refused = message()
    refused["content"].append({"type": "refusal", "refusal": "private refusal"})
    response = parse(payload(refused))
    assert response.status == "refused"
    assert "private refusal" not in repr(response.provider_metadata)
    call = {"type": "function_call", "id": "fc_1", "call_id": "call_1",
            "name": "tool", "arguments": '{"private":true}', "status": "completed"}
    response = parse(payload(message(), call))
    assert response.status == "tool_call"
    assert "private" not in repr(response.provider_metadata)
    with pytest.raises(ModelitoBadResponseError):
        parse(payload(message(phase=None), call))


@pytest.mark.parametrize("case", [
    "missing_status", "queued", "wrong_model", "missing_output", "duplicate_id",
    "unknown_item", "wrong_role", "wrong_phase", "in_progress_item",
    "missing_message_status", "null_text", "unknown_part", "malformed_summary",
    "dual_reasoning", "bad_encrypted", "bool_count", "bad_total", "reasoning_over_output",
    "bad_usage", "contradictory_incomplete_details",
])
def test_malformed_or_ambiguous_payloads_fail_without_leaking_content(case):
    body = payload(thought(), message())
    item, answer = body["output"]
    if case == "missing_status":
        del body["status"]
    elif case == "queued":
        body["status"] = "queued"
    elif case == "wrong_model":
        body["model"] = "secret-model"
    elif case == "missing_output":
        del body["output"]
    elif case == "duplicate_id":
        answer["id"] = item["id"]
    elif case == "unknown_item":
        item["type"] = "unknown"
    elif case == "wrong_role":
        answer["role"] = "user"
    elif case == "wrong_phase":
        answer["phase"] = "secret-phase"
    elif case == "in_progress_item":
        answer["status"] = "in_progress"
    elif case == "missing_message_status":
        del answer["status"]
    elif case == "null_text":
        answer["content"][0]["text"] = None
    elif case == "unknown_part":
        answer["content"][0]["type"] = "unknown"
    elif case == "malformed_summary":
        item["summary"] = {"text": "secret"}
    elif case == "dual_reasoning":
        item["content"] = [{"type": "reasoning_text", "text": "secret"}]
    elif case == "bad_encrypted":
        item["encrypted_content"] = {}
    elif case == "bool_count":
        body["usage"]["input_tokens"] = True
    elif case == "bad_total":
        body["usage"]["total_tokens"] = 19
    elif case == "reasoning_over_output":
        body["usage"]["output_tokens_details"]["reasoning_tokens"] = 11
    elif case == "bad_usage":
        body["usage"] = []
    elif case == "contradictory_incomplete_details":
        body["incomplete_details"] = {"reason": "secret"}
    with pytest.raises(ModelitoBadResponseError) as error:
        parse(body)
    assert "secret" not in str(error.value)


def test_failed_response_is_sanitised_and_continuation_is_unsupported():
    body = payload(status="failed")
    body["error"] = {"message": "private provider diagnostic"}
    with pytest.raises(ModelitoProviderError) as caught:
        parse(body)
    assert "private" not in str(caught.value)
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        parse(payload(message()), capture_continuation=True)


def test_missing_usage_does_not_become_zero():
    body = payload(message())
    del body["usage"]
    response = parse(body)
    assert response.tokens_in is None
    assert response.tokens_out is None and response.reasoning_tokens is None


def test_wrong_envelope_and_missing_identity_are_rejected():
    for key, value in (("object", "chat.completion"), ("id", None)):
        body = payload(message())
        body[key] = value
        with pytest.raises(ModelitoBadResponseError):
            parse(body)


def test_literal_tags_and_zero_usage_preserved():
    body = payload(message(text="<think>M</think>"))
    body["usage"] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                     "output_tokens_details": {"reasoning_tokens": 0}}
    response = parse(body)
    assert response.text == "<think>M</think>"
    assert (response.tokens_in, response.tokens_out, response.reasoning_tokens) == (0, 0, 0)
