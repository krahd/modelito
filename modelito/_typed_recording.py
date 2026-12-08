"""Offline fixtures for explicitly selected typed inference."""

from __future__ import annotations

from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import os
from typing import Any, Iterable

from . import _strict_json
from .chat_stream import ChatEventStream
from .client import Client
from .exceptions import (
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoUnsupportedCapabilityError,
)
from .messages import (
    AnswerDelta,
    AnswerPart,
    ChatFinished,
    ChatOptions,
    ReasoningDelta,
    ReasoningPart,
    Response,
    validate_chat_messages,
    validate_typed_response,
)
from .provider_registry import supports_typed_chat, supports_typed_stream

_RESPONSE_FIELDS = (
    "text",
    "model",
    "finish_reason",
    "tokens_in",
    "tokens_out",
    "reasoning_status",
    "reasoning_tokens",
    "status",
    "provider",
    "api_family",
    "requested_model",
    "request_id",
    "adapter_version",
)


def _check_json(value: Any) -> None:
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError
            _check_json(item)
    elif type(value) is list:
        for item in value:
            _check_json(item)
    elif value is not None and type(value) not in (str, int, float, bool):
        raise ValueError


def _request(messages, settings, options, model):
    if not isinstance(options, ChatOptions):
        raise ModelitoConfigurationError("Typed cassettes require ChatOptions")
    if options.capture_raw or options.capture_continuation:
        raise ModelitoUnsupportedCapabilityError(
            "Typed cassettes do not capture raw payloads or continuation"
        )
    validated = validate_chat_messages(messages)
    if settings is not None and type(settings) is not dict:
        raise ModelitoConfigurationError(
            "Cassette settings must be a JSON object or None"
        )
    try:
        _check_json(settings)
        payload = json.dumps(
            [model, validated, settings, options.capture_reasoning],
            sort_keys=True,
            allow_nan=False,
        )
    except (ValueError, TypeError, RecursionError):
        raise ModelitoConfigurationError(
            "Cassette settings must be JSON values"
        ) from None
    return validated, sha256(payload.encode("ascii")).hexdigest()


def _encode_response(response: Response) -> dict[str, Any]:
    data = {name: getattr(response, name) for name in _RESPONSE_FIELDS}
    data["answer_parts"] = [asdict(part) for part in response.answer_parts]
    data["reasoning_parts"] = [asdict(part) for part in response.reasoning_parts]
    return data


def _decode_response(data: Any, options: ChatOptions) -> Response:
    if type(data) is not dict or data.keys() != {
        *_RESPONSE_FIELDS,
        "answer_parts",
        "reasoning_parts",
    }:
        raise ValueError
    for name in ("answer_parts", "reasoning_parts"):
        if type(data[name]) is not list:
            raise ValueError
    data["answer_parts"] = tuple(AnswerPart(**part) for part in data["answer_parts"])
    data["reasoning_parts"] = tuple(
        ReasoningPart(**part) for part in data["reasoning_parts"]
    )
    return validate_typed_response(Response(**data), options)


class _TypedCassette:
    def __init__(self, cassette: str | Path, model: str | None) -> None:
        self._cassette = Path(cassette).absolute()
        self.model = model

    def _save(self, kind: str, request: str, payload: dict) -> None:
        import sqlite3

        encoded = json.dumps(payload, ensure_ascii=True, allow_nan=False)
        self._cassette.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.close(
                os.open(self._cassette, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            )
        except FileExistsError:
            if self._cassette.is_symlink() or not self._cassette.is_file():
                raise ModelitoConfigurationError(
                    "Typed cassette requires a regular file"
                ) from None
        with closing(sqlite3.connect(self._cassette)) as database, database:
            database.execute(
                "CREATE TABLE IF NOT EXISTS typed_v1 "
                "(kind TEXT, request TEXT, payload TEXT, PRIMARY KEY (kind, request))"
            )
            database.execute(
                "INSERT OR REPLACE INTO typed_v1 VALUES (?, ?, ?)",
                (kind, request, encoded),
            )

    def _load(self, kind: str, request: str) -> Any:
        import sqlite3

        from .recording import ReplayMissError

        if not self._cassette.exists():
            raise ReplayMissError(kind, request)
        try:
            with closing(
                sqlite3.connect(self._cassette.as_uri() + "?mode=ro", uri=True)
            ) as database:
                row = database.execute(
                    "SELECT payload FROM typed_v1 WHERE kind = ? AND request = ?",
                    (kind, request),
                ).fetchone()
            if row is not None:
                return _strict_json.loads(row[0])
        except (sqlite3.Error, ValueError, TypeError, RecursionError):
            raise ModelitoBadResponseError("Invalid typed cassette") from None
        raise ReplayMissError(kind, request)

    def list_models(self) -> list[str]:
        return [] if self.model is None else [self.model]

    def summarize(self, messages, settings=None) -> str:
        raise ModelitoUnsupportedCapabilityError("Use typed chat with a typed cassette")


class TypedRecordingProvider(_TypedCassette):
    """Record verified typed responses and completed event streams to SQLite."""

    def __init__(self, wrapped: Client, cassette: str | Path) -> None:
        if not isinstance(wrapped, Client):
            raise ModelitoConfigurationError(
                "Typed recording requires a configured Client"
            )
        super().__init__(cassette, wrapped.model)
        self._wrapped = wrapped
        self.supports_typed_chat = supports_typed_chat(wrapped.provider)
        self.supports_typed_stream = supports_typed_stream(wrapped.provider)

    def chat_typed(self, messages, settings=None, *, options: ChatOptions) -> Response:
        messages, key = _request(messages, settings, options, self.model)
        response = self._wrapped.chat(messages, settings, options=options)
        self._save("chat", key, _encode_response(response))
        return response

    def stream_typed(
        self, messages, settings=None, *, options: ChatOptions
    ) -> ChatEventStream:
        messages, key = _request(messages, settings, options, self.model)
        source = self._wrapped.stream_events(messages, settings, options=options)
        deltas: list[dict] = []

        def events():
            for event in source:
                if not isinstance(event, ChatFinished):
                    deltas.append(asdict(event))
                yield event

        def commit(response: Response) -> None:
            self._save(
                "stream",
                key,
                {"deltas": deltas, "response": _encode_response(response)},
            )

        return ChatEventStream(
            events(), options=options, close=source.close, _commit=commit
        )


class TypedReplayProvider(_TypedCassette):
    """Replay typed fixtures offline with exact requests and capture options."""

    supports_typed_chat = True
    supports_typed_stream = True

    def __init__(self, cassette: str | Path, *, model: str | None = None) -> None:
        super().__init__(cassette, model)

    def chat_typed(self, messages, settings=None, *, options: ChatOptions) -> Response:
        _, key = _request(messages, settings, options, self.model)
        try:
            return _decode_response(self._load("chat", key), options)
        except (ValueError, TypeError):
            raise ModelitoBadResponseError("Invalid typed cassette response") from None

    def stream_typed(
        self, messages, settings=None, *, options: ChatOptions
    ) -> ChatEventStream:
        _, key = _request(messages, settings, options, self.model)
        payload = self._load("stream", key)

        def events() -> Iterable[AnswerDelta | ReasoningDelta | ChatFinished]:
            try:
                if type(payload["deltas"]) is not list:
                    raise ValueError
                for event in payload["deltas"]:
                    fields = dict(event)
                    kind = fields.pop("kind")
                    if kind == "answer_delta":
                        yield AnswerDelta(**fields)
                    elif kind == "reasoning_delta":
                        yield ReasoningDelta(**fields)
                    else:
                        raise ValueError
                yield ChatFinished(
                    len(payload["deltas"]),
                    _decode_response(payload["response"], options),
                )
            except (KeyError, ValueError, TypeError):
                raise ModelitoBadResponseError(
                    "Invalid typed cassette stream"
                ) from None

        return ChatEventStream(events(), options=options)
