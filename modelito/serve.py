"""OpenAI-compatible HTTP server for Modelito.

The server is intentionally optional: importing :mod:`modelito` does not pull
in FastAPI or Uvicorn.  Those dependencies are only required when running the
server entrypoint.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Optional

from . import __version__
from .client import Client
from .exceptions import (
    ModelitoBadResponseError,
    ModelitoConnectionError,
    ModelitoModelNotFoundError,
    ModelitoProviderError,
    ModelitoTimeoutError,
)
from .messages import Response
from .provider import RawChatProvider


LOGGER = logging.getLogger(__name__)


@dataclass
class ServeConfig:
    provider: str = "auto"
    model: Optional[str] = None
    host: str = "127.0.0.1"
    port: int = 11436
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    strict: bool = True
    profile: Optional[str] = None
    profile_path: Optional[str] = None
    timeout: float = 20.0
    log_level: str = "info"
    prefer: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class ServeRuntime:
    config: ServeConfig
    client: Client
    provider: Any
    raw_provider: Optional[RawChatProvider]


@dataclass(frozen=True)
class ChatCompletionResult:
    payload: Dict[str, Any]
    headers: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class EmbeddingResult:
    payload: Dict[str, Any]
    headers: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class StreamResult:
    events: Iterable[Dict[str, Any]]
    headers: Dict[str, str] = field(default_factory=dict)


def _require_server_dependencies():
    try:
        from fastapi import FastAPI, HTTPException, Request
        from fastapi.responses import JSONResponse, StreamingResponse
        import uvicorn
    except Exception as exc:  # pragma: no cover - exercised via tests
        raise RuntimeError(
            "modelito-serve requires optional dependencies. Install them with "
            'pip install "modelito[serve]"'
        ) from exc
    return FastAPI, HTTPException, Request, JSONResponse, StreamingResponse, uvicorn


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="modelito-serve",
        description="Serve an OpenAI-compatible API backed by Modelito providers",
    )
    parser.add_argument("--provider", default="auto", help="Provider name to use")
    parser.add_argument("--model", default=None, help="Requested model name")
    parser.add_argument(
        "--host", default="127.0.0.1", help="Bind host for the HTTP server"
    )
    parser.add_argument(
        "--port", type=int, default=11436, help="Bind port for the HTTP server"
    )
    parser.add_argument(
        "--base-url", default=None, help="OpenAI-compatible provider base URL"
    )
    parser.add_argument("--api-key", default=None, help="Provider API key")
    parser.add_argument(
        "--profile", default=None, help="Profile file for provider selection"
    )
    parser.add_argument(
        "--profile-path", default=None, help="Explicit provider profile path"
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="Provider request timeout in seconds",
    )
    parser.add_argument("--log-level", default="info", help="Python logging level")
    parser.add_argument(
        "--prefer", nargs="*", default=None, help="Preferred providers for auto mode"
    )
    strict_group = parser.add_mutually_exclusive_group()
    strict_group.add_argument(
        "--strict",
        dest="strict",
        action="store_true",
        help="Fail on tool requests without raw passthrough",
    )
    strict_group.add_argument(
        "--no-strict",
        dest="strict",
        action="store_false",
        help="Allow text-only fallback when raw passthrough is unavailable",
    )
    parser.set_defaults(strict=True)
    return parser


def build_config(args: argparse.Namespace) -> ServeConfig:
    profile_path = getattr(args, "profile_path", None) or getattr(args, "profile", None)
    prefer = list(getattr(args, "prefer", None) or [])
    return ServeConfig(
        provider=str(getattr(args, "provider", "auto") or "auto"),
        model=getattr(args, "model", None),
        host=str(getattr(args, "host", "127.0.0.1") or "127.0.0.1"),
        port=int(getattr(args, "port", 11436) or 11436),
        base_url=getattr(args, "base_url", None),
        api_key=getattr(args, "api_key", None),
        strict=bool(getattr(args, "strict", True)),
        profile=getattr(args, "profile", None),
        profile_path=profile_path,
        timeout=float(getattr(args, "timeout", 20.0) or 20.0),
        log_level=str(getattr(args, "log_level", "info") or "info"),
        prefer=prefer,
    )


def build_runtime(config: ServeConfig) -> ServeRuntime:
    client_kwargs: Dict[str, Any] = {
        "base_url": config.base_url,
        "api_key": config.api_key,
        "timeout": config.timeout,
        "strict": config.strict,
        "profile_path": config.profile_path or config.profile,
    }
    client = Client(
        provider=config.provider,
        model=config.model,
        prefer=config.prefer,
        **client_kwargs,
    )
    provider = client.provider
    raw_provider = provider if isinstance(provider, RawChatProvider) else None
    return ServeRuntime(
        config=config, client=client, provider=provider, raw_provider=raw_provider
    )


def _payload_model(runtime: ServeRuntime, payload: Dict[str, Any]) -> str:
    model = payload.get("model")
    if isinstance(model, str) and model.strip():
        return model
    if runtime.client.model:
        return str(runtime.client.model)
    return "modelito"


def _chat_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    excluded = {"model", "messages", "stream"}
    return {key: value for key, value in payload.items() if key not in excluded}


def _requires_raw_tool_support(payload: Dict[str, Any]) -> bool:
    return "tools" in payload or "tool_choice" in payload


def _fallback_warning(reason: str) -> Dict[str, str]:
    return {"X-Modelito-Warning": reason}


def _fallback_headers_for_payload(
    payload: Dict[str, Any], message: str
) -> Dict[str, str]:
    if _requires_raw_tool_support(payload):
        return _fallback_warning(message)
    return {}


def _http_status_for_exception(exc: Exception) -> int:
    if isinstance(exc, (ValueError, TypeError)):
        return 400
    if isinstance(exc, ModelitoBadResponseError):
        return 502
    if isinstance(exc, ModelitoModelNotFoundError):
        return 404
    if isinstance(exc, (ModelitoTimeoutError, TimeoutError)):
        return 504
    if isinstance(exc, ModelitoConnectionError):
        return 503
    if isinstance(exc, ModelitoProviderError):
        return 502
    return 500


def _error_kind_for_exception(exc: Exception) -> str:
    if isinstance(exc, (ValueError, TypeError)):
        return "modelito_bad_request"
    if isinstance(exc, ModelitoBadResponseError):
        return "modelito_bad_response"
    if isinstance(exc, ModelitoModelNotFoundError):
        return "modelito_model_not_found"
    if isinstance(exc, (ModelitoTimeoutError, TimeoutError)):
        return "modelito_timeout_error"
    if isinstance(exc, ModelitoConnectionError):
        return "modelito_connection_error"
    if isinstance(exc, ModelitoProviderError):
        return "modelito_provider_error"
    return "modelito_internal_error"


def _error_payload(exc: Exception) -> Dict[str, Any]:
    message = str(exc) or "internal server error"
    kind = _error_kind_for_exception(exc)
    return {
        "error": {
            "message": message,
            "type": kind,
            "code": kind,
        }
    }


def _json_error_response(exc: Exception, JSONResponse: Any) -> Any:
    return JSONResponse(
        _error_payload(exc), status_code=_http_status_for_exception(exc)
    )


async def _read_json_payload(request: Any) -> Dict[str, Any]:
    try:
        payload = await request.json()
    except Exception as exc:
        raise ValueError("request body must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("request body must be a JSON object")
    return payload


def _messages_from_payload(payload: Dict[str, Any]) -> List[Any]:
    if "messages" not in payload:
        raise ValueError("chat completions payload must include messages")
    messages = payload.get("messages")
    if isinstance(messages, list):
        return list(messages)
    if isinstance(messages, str):
        return [messages]
    raise ValueError("messages must be a list or string")


def _chat_completion_response(
    runtime: ServeRuntime, payload: Dict[str, Any]
) -> ChatCompletionResult:
    request_payload = dict(payload or {})
    model = _payload_model(runtime, request_payload)
    request_payload.setdefault("model", model)

    if runtime.raw_provider is not None:
        raw = runtime.raw_provider.raw_complete(request_payload)
        if not isinstance(raw, dict):
            raise ModelitoBadResponseError("raw_complete must return a JSON object")
        return ChatCompletionResult(payload=raw)

    if _requires_raw_tool_support(request_payload) and runtime.config.strict:
        raise ValueError(
            "tools require raw passthrough support; run with --no-strict to allow text-only fallback"
        )

    settings = _chat_settings(request_payload)
    response = runtime.client.chat(
        _messages_from_payload(request_payload), settings=settings
    )
    if not isinstance(response, Response):
        raise ValueError("client.chat() did not return a Response")

    finish_reason = response.finish_reason or "stop"
    completion = {
        "id": f"chatcmpl-modelito-{int(time.time() * 1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": response.model or model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": response.text},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": response.tokens_in or 0,
            "completion_tokens": response.tokens_out or 0,
            "total_tokens": (response.tokens_in or 0) + (response.tokens_out or 0),
        },
    }
    return ChatCompletionResult(
        payload=completion,
        headers=_fallback_headers_for_payload(
            request_payload, "modelito fallback response; tool calls are not supported"
        ),
    )


def _stream_delta_text(delta: Dict[str, Any]) -> Optional[str]:
    content = delta.get("content")
    if isinstance(content, str) and content:
        return content
    return None


def _stream_completion_events(
    runtime: ServeRuntime, payload: Dict[str, Any]
) -> StreamResult:
    request_payload = dict(payload or {})
    model = _payload_model(runtime, request_payload)
    request_payload.setdefault("model", model)
    request_payload["stream"] = True

    if runtime.raw_provider is not None:
        return StreamResult(events=runtime.raw_provider.raw_stream(request_payload))

    if _requires_raw_tool_support(request_payload) and runtime.config.strict:
        raise ValueError(
            "tools require raw passthrough support; run with --no-strict to allow text-only fallback"
        )

    settings = _chat_settings(request_payload)
    created = int(time.time())
    event_id = f"chatcmpl-modelito-{int(time.time() * 1000)}"

    def _fallback_stream_events() -> Iterable[Dict[str, Any]]:
        yield {
            "id": event_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}
            ],
        }
        for chunk in runtime.client.stream(
            _messages_from_payload(request_payload), settings=settings
        ):
            if not chunk:
                continue
            yield {
                "id": event_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [
                    {"index": 0, "delta": {"content": chunk}, "finish_reason": None}
                ],
            }
        yield {
            "id": event_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }

    return StreamResult(
        events=_fallback_stream_events(),
        headers=_fallback_headers_for_payload(
            request_payload, "modelito fallback stream; tool calls are not supported"
        ),
    )


def _embedding_response(
    runtime: ServeRuntime, payload: Dict[str, Any]
) -> EmbeddingResult:
    request_payload = dict(payload or {})
    model = _payload_model(runtime, request_payload)
    raw_input = request_payload.get("input")
    if isinstance(raw_input, str):
        inputs = [raw_input]
    elif isinstance(raw_input, list) and all(
        isinstance(item, str) for item in raw_input
    ):
        inputs = list(raw_input)
    else:
        raise ValueError("embeddings input must be a string or list of strings")

    vectors = runtime.client.embed(inputs, model=model)
    if not isinstance(vectors, list):
        raise ModelitoBadResponseError(
            "embeddings provider returned a non-list response"
        )
    if len(vectors) != len(inputs):
        raise ModelitoBadResponseError(
            "embeddings provider returned the wrong number of vectors"
        )

    normalized_vectors: List[List[float]] = []
    for vector in vectors:
        if not isinstance(vector, (list, tuple)) or isinstance(vector, (str, bytes)):
            raise ModelitoBadResponseError(
                "embedding vector must be a list or tuple of numbers"
            )
        normalized: List[float] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ModelitoBadResponseError(
                    "embedding vector contains a non-numeric value"
                )
            normalized.append(float(value))
        normalized_vectors.append(normalized)

    data = [
        {"object": "embedding", "embedding": vector, "index": index}
        for index, vector in enumerate(normalized_vectors)
    ]
    response = {
        "object": "list",
        "data": data,
        "model": model,
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }
    return EmbeddingResult(payload=response)


def _models_response(runtime: ServeRuntime) -> Dict[str, Any]:
    models = runtime.client.list_models()
    return {
        "object": "list",
        "data": [
            {"id": model, "object": "model", "created": 0, "owned_by": "modelito"}
            for model in models
        ],
    }


def _sse_frame(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, separators=(',', ':'), ensure_ascii=False)}\n\n"


def _sse_done() -> str:
    return "data: [DONE]\n\n"


_NO_EVENT = object()


def _close_stream(iterator: Any) -> None:
    close = getattr(iterator, "close", None)
    if callable(close):
        close()


class _PrimedStream(Iterator[Dict[str, Any]]):
    """A primed iterator that can close even before its first consumer read."""

    def __init__(self, iterator: Iterator[Dict[str, Any]]) -> None:
        self._iterator = iterator
        self._closed = False
        self._reading = False
        self._upstream_closed = False
        self._lock = threading.Lock()
        self._first: Any = _NO_EVENT
        try:
            self._first = next(iterator, _NO_EVENT)
        except BaseException:
            self.close()
            raise

    def __next__(self) -> Dict[str, Any]:
        with self._lock:
            if self._closed:
                raise StopIteration
            if self._first is not _NO_EVENT:
                first = self._first
                self._first = _NO_EVENT
                return first
            if self._reading:
                raise RuntimeError("Concurrent reads of one stream are not supported")
            self._reading = True
        try:
            return next(self._iterator)
        except BaseException:
            self.close()
            raise
        finally:
            # A response cancellation can request closure while Starlette's
            # worker is reading. The worker owns the eventual close; the event
            # loop must neither wait for it nor close an executing generator.
            with self._lock:
                self._reading = False
                close_upstream = self._closed and not self._upstream_closed
                if close_upstream:
                    self._upstream_closed = True
            if close_upstream:
                _close_stream(self._iterator)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._first = _NO_EVENT
            close_upstream = not self._reading and not self._upstream_closed
            if close_upstream:
                self._upstream_closed = True
        if close_upstream:
            _close_stream(self._iterator)


def _prime_stream(events: Iterable[Dict[str, Any]]) -> _PrimedStream:
    """Pull the first event eagerly so pre-stream failures surface as errors.

    The returned iterator yields that first event followed by the rest. Errors
    raised before the first event propagate to the caller, which can still
    answer with a JSON error and a matching HTTP status instead of a 200
    response that breaks immediately.
    """
    return _PrimedStream(iter(events))


def _stream_response_body(events: Iterable[Dict[str, Any]]) -> Iterator[str]:
    """Serialise events as SSE, ending with ``[DONE]`` only on success.

    A failure after streaming started is reported as an OpenAI-style error
    event and the ``[DONE]`` marker is withheld, so clients can distinguish a
    complete response from an interrupted one.
    """
    iterator = iter(events)
    try:
        for event in iterator:
            yield _sse_frame(event)
    except Exception as exc:
        LOGGER.warning("upstream stream failed after it started: %s", exc)
        yield _sse_frame(_error_payload(exc))
        return
    finally:
        _close_stream(iterator)
    yield _sse_done()


def create_app(runtime: ServeRuntime):
    FastAPI, _HTTPException, Request, JSONResponse, StreamingResponse, _uvicorn = (
        _require_server_dependencies()
    )
    app = FastAPI(title="Modelito", version=__version__)

    @app.get("/v1/models")
    async def list_models() -> Any:
        try:
            return JSONResponse(_models_response(runtime))
        except Exception as exc:
            return _json_error_response(exc, JSONResponse)

    def _post(path: str):
        """Register a POST route whose ``request`` parameter is the raw request.

        This module uses postponed annotations and imports FastAPI lazily, so
        a ``request: Request`` annotation would be an unresolvable string.
        FastAPI would then treat an untyped ``request`` as a required query
        parameter and answer every POST with 422. Bind the real class first.
        """

        def register(handler: Any) -> Any:
            handler.__annotations__["request"] = Request
            return app.post(path)(handler)

        return register

    @_post("/v1/chat/completions")
    async def chat_completions(request: Any) -> Any:
        try:
            payload = await _read_json_payload(request)
        except Exception as exc:
            return _json_error_response(exc, JSONResponse)
        if payload.get("stream"):
            try:
                stream_result = _stream_completion_events(runtime, payload)
                events = await asyncio.to_thread(_prime_stream, stream_result.events)
            except Exception as exc:
                return _json_error_response(exc, JSONResponse)
            headers = dict(stream_result.headers)

            # The optional base class is loaded lazily with the server extras.
            class ClosingStreamingResponse(StreamingResponse):  # type: ignore[valid-type,misc]
                async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
                    try:
                        await super().__call__(scope, receive, send)
                    finally:
                        # Starlette does not close synchronous body iterators
                        # on disconnect, including one before the first chunk.
                        events.close()

            return ClosingStreamingResponse(
                _stream_response_body(events),
                media_type="text/event-stream",
                headers=headers,
            )
        try:
            result = _chat_completion_response(runtime, payload)
        except Exception as exc:
            return _json_error_response(exc, JSONResponse)
        return JSONResponse(result.payload, headers=result.headers)

    @_post("/v1/embeddings")
    async def embeddings(request: Any) -> Any:
        try:
            payload = await _read_json_payload(request)
        except Exception as exc:
            return _json_error_response(exc, JSONResponse)
        try:
            result = _embedding_response(runtime, payload)
        except Exception as exc:
            return _json_error_response(exc, JSONResponse)
        return JSONResponse(result.payload, headers=result.headers)

    return app


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO)
    )
    config = build_config(args)
    runtime = build_runtime(config)

    try:
        (
            _FastAPI,
            _HTTPException,
            _Request,
            _JSONResponse,
            _StreamingResponse,
            uvicorn,
        ) = _require_server_dependencies()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    app = create_app(runtime)
    uvicorn.run(
        app, host=config.host, port=config.port, log_level=str(config.log_level).lower()
    )
    return 0


__all__ = [
    "ServeConfig",
    "ServeRuntime",
    "ChatCompletionResult",
    "EmbeddingResult",
    "StreamResult",
    "build_parser",
    "build_config",
    "build_runtime",
    "create_app",
    "main",
]
