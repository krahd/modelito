"""Lifecycle, fidelity and explicit dispatch for closeable typed event streams."""

from copy import deepcopy
import threading
import traceback

import pytest

from modelito import (
    AnswerDelta,
    AnswerPart,
    ChatEventStream,
    ChatFinished,
    ChatOptions,
    Client,
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoTimeoutError,
    ModelitoUnsupportedCapabilityError,
    ReasoningDelta,
    ReasoningPart,
    Response,
    get_provider_capabilities,
)
from modelito.provider_registry import PROVIDER_REGISTRY
from modelito.recording import RecordingProvider


def response(text="M", *, reasoning=()):
    return Response(
        text,
        answer_parts=(AnswerPart(text),) if text else (),
        reasoning_parts=reasoning,
        reasoning_status="available" if reasoning else "not_requested",
        status="completed" if text else "no_answer",
    )


class EventProvider:
    supports_typed_stream = True
    model = "test"

    def __init__(self):
        self.calls = 0
        self.generated = 0
        self.received = None

    def stream_typed(self, messages, settings=None, *, options):
        self.calls += 1
        self.received = (messages, settings, options)

        def produce():
            self.generated += 1
            yield AnswerDelta(0, "M")
            final = response()
            if options.capture_reasoning:
                final.reasoning_status = "not_returned"
            yield ChatFinished(1, final)

        return ChatEventStream(produce(), options=options)


def test_stream_dispatch_is_eagerly_validated_but_generation_is_lazy():
    provider = EventProvider()
    messages = [{"role": "user", "content": "  razón\n"}]
    settings = {"options": {"seed": 3}}
    original = deepcopy(settings)
    stream = Client(provider).stream_events(iter(messages), settings)
    assert provider.calls == 1 and provider.generated == 0
    assert provider.received[0] == messages
    assert provider.received[1] == original and provider.received[1] is not settings
    settings["options"]["seed"] = 4
    assert provider.received[1] == original
    assert provider.received[2] == ChatOptions()
    with stream as events:
        assert next(events) == AnswerDelta(0, "M")
        assert events.response is None
        final = next(events)
        assert final.response is events.response
        assert events.closed
        with pytest.raises(StopIteration):
            next(events)
    assert provider.generated == 1
    assert stream.server_cancellation == "unknown"


def test_close_before_first_iteration_never_generates():
    provider = EventProvider()
    stream = Client(provider).stream_events(["M"])
    stream.close()
    stream.close()
    assert list(stream) == []
    assert stream.response is None and provider.generated == 0
    with pytest.raises(RuntimeError):
        with stream:
            pass


def test_context_exit_closes_partial_stream_without_manufacturing_finished():
    closed = []

    def produce():
        try:
            yield AnswerDelta(0, "M")
            yield ChatFinished(1, response())
        finally:
            closed.append("iterator")

    with ChatEventStream(produce(), close=lambda: closed.append("transport")) as stream:
        assert next(stream).text == "M"
    assert closed == ["transport", "iterator"]
    assert stream.response is None and list(stream) == []


def test_finished_is_visible_only_after_generator_cleanup():
    closed = []

    def produce():
        try:
            yield ChatFinished(0, response(""))
        finally:
            closed.append(True)

    stream = ChatEventStream(produce())
    event = next(stream)
    assert closed == [True]
    assert event.response is stream.response and stream.closed


def test_deadline_failure_after_cleanup_is_not_silenced_as_normal_close():
    expired = []

    def check():
        if expired:
            raise ModelitoTimeoutError("deadline")

    stream = ChatEventStream(
        iter([ChatFinished(0, response(""))]),
        close=lambda: expired.append(True),
        deadline_check=check,
    )
    with pytest.raises(ModelitoTimeoutError):
        next(stream)
    assert stream.closed and stream.response is None


def test_close_during_final_cleanup_prevents_finished_delivery():
    cleaning = threading.Event()
    release = threading.Event()

    def cleanup():
        cleaning.set()
        assert release.wait(1)

    stream = ChatEventStream(iter([ChatFinished(0, response(""))]), close=cleanup)
    received = []
    reader = threading.Thread(target=lambda: received.extend(stream))
    reader.start()
    assert cleaning.wait(1)
    stream.close()
    release.set()
    reader.join(timeout=1)
    assert not reader.is_alive() and received == [] and stream.response is None


def test_cleanup_failure_preserves_primary_protocol_error_without_leaking_content():
    def produce():
        try:
            yield object()
        finally:
            raise RuntimeError("cleanup-private-sentinel")

    stream = ChatEventStream(produce())
    with pytest.raises(
        ModelitoBadResponseError, match="Unsupported typed stream event"
    ) as caught:
        next(stream)
    assert "cleanup-private-sentinel" not in "".join(
        traceback.format_exception(caught.value)
    )
    assert stream.closed and stream.response is None


def test_cleanup_failure_preserves_primary_deadline_error():
    expired = []

    def produce():
        try:
            yield AnswerDelta(0, "M")
        finally:
            raise RuntimeError("cleanup-private-sentinel")

    def check():
        if expired:
            raise ModelitoTimeoutError("original deadline")

    stream = ChatEventStream(produce(), deadline_check=check)
    assert next(stream).text == "M"
    expired.append(True)
    with pytest.raises(ModelitoTimeoutError, match="original deadline") as caught:
        next(stream)
    assert "cleanup-private-sentinel" not in "".join(
        traceback.format_exception(caught.value)
    )
    assert stream.response is None


def test_failed_cleanup_of_an_otherwise_successful_terminal_prevents_success():
    def produce():
        try:
            yield ChatFinished(0, response(""))
        finally:
            raise RuntimeError("cleanup-private-sentinel")

    stream = ChatEventStream(produce())
    with pytest.raises(ModelitoBadResponseError, match="cleanup failed") as caught:
        next(stream)
    assert "cleanup-private-sentinel" not in "".join(
        traceback.format_exception(caught.value)
    )
    assert stream.closed and stream.response is None


def test_close_during_a_read_preserves_cancellation_when_cleanup_fails():
    reading, release = threading.Event(), threading.Event()

    def produce():
        try:
            reading.set()
            assert release.wait(1)
            yield AnswerDelta(0, "M")
        finally:
            raise RuntimeError("cleanup-private-sentinel")

    stream = ChatEventStream(produce(), close=release.set)
    received, failures = [], []

    def consume():
        try:
            received.extend(stream)
        except Exception as exc:
            failures.append(exc)

    reader = threading.Thread(target=consume)
    reader.start()
    assert reading.wait(1)
    stream.close()
    reader.join(timeout=1)
    assert not reader.is_alive() and failures == [] and received == []
    assert stream.response is None


def test_interleaved_logical_parts_keep_source_identity_and_classification():
    answer_parts = (AnswerPart("AC", 3, "a"), AnswerPart("B", 7, "b"))
    reasoning_parts = (ReasoningPart("summary", "xy", 2, "s"),)
    final = Response(
        "ACB",
        answer_parts=answer_parts,
        reasoning_parts=reasoning_parts,
        reasoning_status="available",
        status="completed",
    )
    events = [
        AnswerDelta(0, "A", 3, "a"),
        ReasoningDelta(1, "x", "summary", 2, "s"),
        AnswerDelta(2, "B", 7, "b"),
        AnswerDelta(3, "C", 3, "a"),
        ReasoningDelta(4, "y", "summary", 2, "s"),
        ChatFinished(5, final),
    ]
    assert (
        list(ChatEventStream(events, options=ChatOptions(capture_reasoning=True)))
        == events
    )


@pytest.mark.parametrize(
    "events",
    [
        [],
        [AnswerDelta(1, "M")],
        [AnswerDelta(0, "M")],
        ["private-invalid-event"],
        [ReasoningDelta(0, "private-reasoning", "trace")],
        [AnswerDelta(0, "M"), ChatFinished(1, response("B"))],
        [AnswerDelta(0, "M", source_id="one"), AnswerDelta(1, "B", source_id="two")],
    ],
)
def test_invalid_events_or_missing_finished_fail_and_close(events):
    closed = []
    stream = ChatEventStream(events, close=lambda: closed.append(True))
    with pytest.raises(ModelitoBadResponseError) as error:
        list(stream)
    assert "private" not in str(error.value)
    assert closed == [True] and stream.closed and stream.response is None


def test_reasoning_identity_cannot_change_within_a_block():
    stream = ChatEventStream(
        [
            ReasoningDelta(0, "x", "trace"),
            ReasoningDelta(1, "y", "summary"),
        ],
        options=ChatOptions(capture_reasoning=True),
    )
    with pytest.raises(ModelitoBadResponseError, match="identity"):
        list(stream)


@pytest.mark.parametrize("options", [False, True, {}, "capture"])
def test_stream_options_are_not_coerced(options):
    provider = EventProvider()
    with pytest.raises(ModelitoConfigurationError):
        Client(provider).stream_events(["M"], options=options)
    assert provider.calls == 0


def test_registered_stream_only_provider_retains_strict_provenance(monkeypatch):
    monkeypatch.setitem(PROVIDER_REGISTRY, "events-test", EventProvider)
    assert get_provider_capabilities("events-test") == frozenset({"typed_stream"})
    client = Client("events-test", strict=False)
    with pytest.raises(ModelitoConfigurationError):
        client.stream_events(["M"])
    assert client.provider.calls == 0


def test_real_recording_wrapper_does_not_advertise_forwarded_stream_capability(
    tmp_path,
):
    provider = EventProvider()
    wrapped = RecordingProvider(provider, cassette=tmp_path / "cassette.jsonl")
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        Client(wrapped).stream_events(["M"])
    assert provider.calls == provider.generated == 0


def test_typed_stream_never_falls_back_to_legacy_stream_or_summary():
    class Legacy:
        def stream(self, *args, **kwargs):
            pytest.fail("legacy stream")

        def summarize(self, *args, **kwargs):
            pytest.fail("legacy summary")

    with pytest.raises(ModelitoUnsupportedCapabilityError):
        Client(Legacy()).stream_events(["M"])


def test_invalid_request_is_rejected_before_third_party_dispatch():
    provider = EventProvider()
    with pytest.raises(ModelitoConfigurationError):
        Client(provider).stream_events([{"role": "user", "content": "M", "images": []}])
    assert provider.calls == 0


def test_provider_cannot_replace_stream_type_or_capture_policy():
    provider = EventProvider()
    provider.stream_typed = lambda *args, **kwargs: iter([AnswerDelta(0, "M")])
    with pytest.raises(ModelitoBadResponseError):
        Client(provider).stream_events(["M"])
    stream = ChatEventStream([], options=ChatOptions(capture_raw=True))
    provider.stream_typed = lambda *args, **kwargs: stream
    with pytest.raises(ModelitoBadResponseError):
        Client(provider).stream_events(["M"])
    assert stream.closed


@pytest.mark.parametrize("close_fails", [False, True])
def test_rejected_closeable_provider_return_is_disposed_without_masking_error(
    close_fails,
):
    closed = []

    class WrongStream:
        def close(self):
            closed.append(True)
            if close_fails:
                raise RuntimeError("private-cleanup-detail")

    provider = EventProvider()
    provider.stream_typed = lambda *args, **kwargs: WrongStream()
    with pytest.raises(ModelitoBadResponseError) as error:
        Client(provider).stream_events(["M"])
    assert closed == [True]
    assert "private" not in str(error.value)


def test_provider_cannot_reuse_a_closed_or_already_completed_stream():
    provider = EventProvider()
    previous = Client(provider).stream_events(["earlier"])
    list(previous)
    provider.stream_typed = lambda *args, **kwargs: previous
    with pytest.raises(ModelitoBadResponseError, match="already closed"):
        Client(provider).stream_events(["different request"])
