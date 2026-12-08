"""Closeable strict event streams, independent of a provider's transport."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
import threading
from typing import Any, Optional

from .exceptions import ModelitoBadResponseError, ModelitoConfigurationError
from .messages import (
    AnswerDelta,
    AnswerPart,
    ChatEvent,
    ChatFinished,
    ChatOptions,
    ReasoningDelta,
    ReasoningKind,
    ReasoningPart,
    Response,
    validate_typed_response,
)


class ChatEventStream(Iterator[ChatEvent]):
    """A single-use, context-managed iterator of provisional typed events.

    Adapters supply a lazy iterator plus an optional nonblocking cancellation
    callback and deadline check. Calls to close stop future iteration and
    interrupt an active read through that callback. Exactly one consumer may
    advance the iterator; another thread may close it. Client-side closure does
    not confirm server-side cancellation.
    """

    def __init__(
        self,
        events: Iterable[ChatEvent],
        *,
        options: Optional[ChatOptions] = None,
        close: Optional[Callable[[], None]] = None,
        deadline_check: Optional[Callable[[], Any]] = None,
        _commit: Optional[Callable[[Response], None]] = None,
    ):
        if options is not None and not isinstance(options, ChatOptions):
            raise ModelitoConfigurationError("options must be ChatOptions or None")
        self._options = ChatOptions() if options is None else options
        self._iterator: Optional[Iterator[ChatEvent]] = iter(events)
        self._close_callback = close
        self._deadline_check = deadline_check
        self._commit = _commit
        self._lock = threading.Lock()
        self._active = False
        self._closed = False
        self._close_requested = False
        self._response: Optional[Response] = None
        self._sequence = 0
        self._answers: dict[int, tuple[Optional[str], list[str]]] = {}
        self._reasoning: dict[int, tuple[ReasoningKind, Optional[str], list[str]]] = {}

    @property
    def options(self) -> ChatOptions:
        return self._options

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def response(self) -> Optional[Response]:
        """The verified result, available only after finished was delivered."""
        with self._lock:
            return self._response

    @property
    def server_cancellation(self) -> str:
        """No server cancellation acknowledgement is inferred from closure."""
        return "unknown"

    def __enter__(self) -> ChatEventStream:
        if self.closed:
            raise RuntimeError("A closed chat stream cannot be entered")
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def __iter__(self) -> ChatEventStream:
        return self

    @staticmethod
    def _dispose(iterator, callback) -> None:
        failed = False
        try:
            if callback is not None:
                callback()
        except Exception:
            failed = True
        try:
            closer = getattr(iterator, "close", None)
            if callable(closer):
                closer()
        except Exception:
            failed = True
        if failed:
            raise ModelitoBadResponseError("Typed stream cleanup failed") from None

    def close(self) -> None:
        """Stop iteration and promptly interrupt any registered transport."""
        with self._lock:
            self._closed = True
            self._close_requested = True
            callback, self._close_callback = self._close_callback, None
            iterator = None
            if not self._active:
                iterator, self._iterator = self._iterator, None
                self._answers.clear()
                self._reasoning.clear()
        self._dispose(iterator, callback)

    def _check_event(self, event: ChatEvent) -> None:
        if type(event) not in (AnswerDelta, ReasoningDelta, ChatFinished):
            raise ModelitoBadResponseError("Unsupported typed stream event")
        if type(event.sequence) is not int or event.sequence != self._sequence:
            raise ModelitoBadResponseError("Typed stream sequence is not contiguous")
        self._sequence += 1
        if isinstance(event, AnswerDelta):
            previous = self._answers.setdefault(
                event.block_index, (event.source_id, [])
            )
            if previous[0] != event.source_id:
                raise ModelitoBadResponseError("Answer block identity changed")
            previous[1].append(event.text)
        elif isinstance(event, ReasoningDelta):
            if not self._options.capture_reasoning:
                raise ModelitoBadResponseError(
                    "Typed stream violated reasoning capture policy"
                )
            previous_reasoning = self._reasoning.setdefault(
                event.block_index, (event.reasoning_kind, event.source_id, [])
            )
            if previous_reasoning[:2] != (event.reasoning_kind, event.source_id):
                raise ModelitoBadResponseError("Reasoning block identity changed")
            previous_reasoning[2].append(event.text)
        else:
            response = validate_typed_response(event.response, self._options)
            answers = tuple(
                AnswerPart("".join(parts), index, source_id)
                for index, (source_id, parts) in self._answers.items()
            )
            reasoning = tuple(
                ReasoningPart(kind, "".join(parts), index, source_id)
                for index, (kind, source_id, parts) in self._reasoning.items()
            )
            if (
                answers != response.answer_parts
                or reasoning != response.reasoning_parts
            ):
                raise ModelitoBadResponseError(
                    "Finished response differs from streamed parts"
                )

    def __next__(self) -> ChatEvent:
        with self._lock:
            if self._closed:
                raise StopIteration
            if self._active:
                raise RuntimeError("Only one consumer may advance a chat stream")
            self._active = True
            iterator = self._iterator
        assert iterator is not None
        failed = False
        try:
            if self._deadline_check is not None:
                self._deadline_check()
            try:
                event = next(iterator)
            except StopIteration:
                raise ModelitoBadResponseError(
                    "Typed stream ended before finished"
                ) from None
            self._check_event(event)
            if self._deadline_check is not None:
                self._deadline_check()
            with self._lock:
                if self._closed:
                    raise StopIteration
                if isinstance(event, ChatFinished):
                    # Linearise completion before cleanup, then expose the
                    # result only after cleanup and the final deadline check.
                    self._closed = True
                    self._active = False
                    self._iterator = None
                    callback, self._close_callback = self._close_callback, None
                else:
                    callback = None
            if isinstance(event, ChatFinished):
                self._dispose(iterator, callback)
                if self._deadline_check is not None:
                    self._deadline_check()
                with self._lock:
                    if self._close_requested:
                        raise StopIteration
                    if self._commit is not None:
                        self._commit(event.response)
                    self._response = event.response
            return event
        except BaseException as exc:
            failed = True
            with self._lock:
                close_requested = self._close_requested
            try:
                self.close()
            except Exception:
                # Cleanup cannot replace the primary protocol/deadline error.
                pass
            if (
                close_requested
                and self._response is None
                and isinstance(exc, Exception)
            ):
                # Explicit close during a read must not manufacture a result.
                # Deadline/validation failures raised before closure propagate.
                raise StopIteration from None
            raise
        finally:
            with self._lock:
                self._active = False
                cleanup = self._iterator if self._closed else None
                if self._closed:
                    self._iterator = None
                    self._answers.clear()
                    self._reasoning.clear()
            try:
                self._dispose(cleanup, None)
            except Exception:
                if not failed:
                    raise
