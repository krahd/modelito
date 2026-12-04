"""Typed event values exist independently of deferred streaming transports."""

from dataclasses import FrozenInstanceError
from typing import get_args

import pytest

from modelito import (
    AnswerDelta,
    AnswerPart,
    ChatEvent,
    ChatFinished,
    Client,
    ModelitoConfigurationError,
    ReasoningDelta,
    Response,
)


def test_public_event_union_preserves_closed_tags_and_exact_content():
    response = Response(
        " M\n",
        answer_parts=(AnswerPart(" M\n"),),
        status="completed",
        reasoning_status="not_requested",
    )
    answer = AnswerDelta(0, " M\n", block_index=2, source_id="answer-item")
    reasoning = ReasoningDelta(
        1, "理由\n", "summary", block_index=4, source_id="reasoning-item"
    )
    finished = ChatFinished(2, response)
    assert get_args(ChatEvent) == (AnswerDelta, ReasoningDelta, ChatFinished)
    assert [event.kind for event in (answer, reasoning, finished)] == [
        "answer_delta",
        "reasoning_delta",
        "finished",
    ]
    assert answer.text == response.text == " M\n"
    assert answer.block_index == 2 and answer.source_id == "answer-item"
    assert reasoning.text == "理由\n" and reasoning.reasoning_kind == "summary"
    assert reasoning.block_index == 4 and reasoning.source_id == "reasoning-item"
    assert finished.response is response
    # Declaring event values does not advertise a route that is not implemented.
    assert not hasattr(Client, "stream_events")


@pytest.mark.parametrize(
    "event",
    [
        AnswerDelta(0, "answer-sensitive"),
        ReasoningDelta(1, "reasoning-sensitive", "trace"),
        ChatFinished(2, Response("answer-sensitive", raw={"private": "raw-sensitive"})),
    ],
)
def test_events_are_frozen_and_repr_omits_captured_text(event):
    with pytest.raises(FrozenInstanceError):
        event.sequence = 99
    with pytest.raises(FrozenInstanceError):
        event.kind = "invented"
    assert "sensitive" not in repr(event)


@pytest.mark.parametrize("sequence", [-1, True, 1.5, "0"])
@pytest.mark.parametrize("event_type", [AnswerDelta, ReasoningDelta, ChatFinished])
def test_event_sequences_are_actual_nonnegative_integers(event_type, sequence):
    arguments = {"sequence": sequence}
    if event_type is ChatFinished:
        arguments["response"] = Response("")
    else:
        arguments["text"] = "M"
        if event_type is ReasoningDelta:
            arguments["reasoning_kind"] = "trace"
    with pytest.raises(ModelitoConfigurationError):
        event_type(**arguments)


@pytest.mark.parametrize(
    "arguments",
    [
        {"text": None},
        {"text": []},
        {"block_index": True},
        {"block_index": -1},
        {"source_id": 123},
    ],
)
@pytest.mark.parametrize("event_type", [AnswerDelta, ReasoningDelta])
def test_delta_fields_are_validated_without_coercion(event_type, arguments):
    values = {"sequence": 0, "text": "M", **arguments}
    if event_type is ReasoningDelta:
        values["reasoning_kind"] = "trace"
    with pytest.raises(ModelitoConfigurationError):
        event_type(**values)


@pytest.mark.parametrize("kind", [None, [], "private-kind"])
def test_reasoning_delta_requires_documented_classification(kind):
    with pytest.raises(ModelitoConfigurationError) as error:
        ReasoningDelta(0, "private-text", kind)
    assert "private" not in str(error.value)


def test_event_tags_and_finished_response_type_cannot_be_replaced():
    with pytest.raises(TypeError):
        AnswerDelta(0, "M", kind="reasoning_delta")
    with pytest.raises(ModelitoConfigurationError):
        ChatFinished(0, {"text": "M", "status": "completed"})
