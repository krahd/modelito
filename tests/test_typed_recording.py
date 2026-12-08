import sqlite3

import pytest

from modelito import ChatEventStream, ChatOptions, Client
from modelito.exceptions import (
    ModelitoBadResponseError,
    ModelitoUnsupportedCapabilityError,
)
from modelito.messages import (
    AnswerDelta,
    AnswerPart,
    ChatFinished,
    ReasoningDelta,
    ReasoningPart,
    Response,
)
from modelito.recording import (
    ReplayMissError,
    TypedRecordingProvider,
    TypedReplayProvider,
)


class Provider:
    model = "fixture"
    supports_typed_chat = True
    supports_typed_stream = True

    def response(self, options):
        return Response(
            "answer",
            model=self.model,
            status="completed",
            finish_reason="stop",
            answer_parts=(AnswerPart("answer", 1, "answer-1"),),
            reasoning_parts=(
                (ReasoningPart("summary", "reason", 0, "reason-1"),)
                if options.capture_reasoning
                else ()
            ),
            reasoning_status=(
                "available" if options.capture_reasoning else "not_requested"
            ),
            tokens_in=3,
            tokens_out=4,
            reasoning_tokens=2,
            provider="fixture",
            provider_metadata={"private": "hidden-metadata"},
        )

    def chat_typed(self, messages, settings, *, options):
        return self.response(options)

    def stream_typed(self, messages, settings, *, options):
        return ChatEventStream(
            iter(
                (
                    ReasoningDelta(0, "reason", "summary", 0, "reason-1"),
                    AnswerDelta(1, "answer", 1, "answer-1"),
                    ChatFinished(2, self.response(options)),
                )
            ),
            options=options,
        )


@pytest.fixture
def clients(tmp_path):
    path = tmp_path / "test.sqlite"
    recording = Client(TypedRecordingProvider(Client(Provider()), path))
    replay = Client(TypedReplayProvider(path, model="fixture"))
    return path, recording, replay


def test_records_normalised_text_and_provenance_without_requests(clients):
    path, recording, replay = clients
    options = ChatOptions(capture_reasoning=True)
    expected = recording.chat(
        ["hidden-prompt"], {"model_option": "hidden-setting"}, options=options
    )
    observed = replay.chat(
        [{"role": "user", "content": "hidden-prompt"}],
        {"model_option": "hidden-setting"},
        options=options,
    )
    assert observed.text == expected.text
    assert observed.answer_parts == expected.answer_parts
    assert observed.reasoning_parts == expected.reasoning_parts
    assert observed.reasoning_tokens == 2 and observed.provider == "fixture"
    assert not observed.provider_metadata
    for secret in (b"hidden-prompt", b"hidden-setting", b"hidden-metadata"):
        assert secret not in path.read_bytes()
    with pytest.raises(ReplayMissError):
        replay.chat(
            ["hidden-prompt"], {"model_option": "hidden-setting"}, options=ChatOptions()
        )


def test_stream_keeps_delta_order_and_fidelity(clients):
    _, recording, replay = clients
    options = ChatOptions(capture_reasoning=True)
    with recording.stream_events(["prompt"], options=options) as stream:
        expected = list(stream)
    with replay.stream_events(["prompt"], options=options) as stream:
        observed = list(stream)
        assert stream.response is observed[-1].response
    assert observed[:2] == expected[:2]
    assert (
        observed[-1].response.reasoning_parts == expected[-1].response.reasoning_parts
    )


def test_early_close_never_writes_partial_stream(clients):
    path, recording, replay = clients
    options = ChatOptions(capture_reasoning=True)
    with recording.stream_events(["prompt"], options=options) as stream:
        assert isinstance(next(stream), ReasoningDelta)
    assert not path.exists()
    with pytest.raises(ReplayMissError):
        replay.stream_events(["prompt"], options=options)


@pytest.mark.parametrize(
    "options",
    [
        ChatOptions(capture_raw=True),
        ChatOptions(capture_continuation=True),
    ],
)
def test_rejects_raw_and_continuation_before_inference(clients, options):
    path, recording, _ = clients
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        recording.chat(["prompt"], options=options)
    assert not path.exists()


def test_replay_rejects_malformed_payload(clients):
    path, recording, replay = clients
    recording.chat(["prompt"], options=ChatOptions())
    with sqlite3.connect(path) as database:
        database.execute(
            "UPDATE typed_v1 SET payload = ?", ('{"text":"","text":"duplicate"}',)
        )
    with pytest.raises(ModelitoBadResponseError):
        replay.chat(["prompt"], options=ChatOptions())
