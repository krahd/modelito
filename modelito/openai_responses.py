"""Explicit strict OpenAI Responses candidate, without legacy fallback."""

from __future__ import annotations

from typing import Any, Iterable

from ._responses_errors import responses_http_error_code as responses_http_error_code
from ._responses_transport import request_responses
from .exceptions import ModelitoConfigurationError, ModelitoUnsupportedCapabilityError
from .messages import ChatOptions, Response
from .provider import MessageInput


class OpenAIResponsesProvider:
    """One text-only Responses request per typed chat call.

    No ambient credentials, model discovery, streaming or legacy generation.
    The caller supplies a model, credential, deadline and per-call token budget.
    """

    supports_typed_chat = True

    def __init__(
        self, model: str | None = None, *, api_key: str | None = None,
        timeout: float | None = None,
    ):
        if not isinstance(model, str) or not model or model != model.strip():
            raise ModelitoConfigurationError("Responses requires an explicit model")
        if not isinstance(api_key, str) or not api_key:
            raise ModelitoConfigurationError("Responses requires an explicit API key")
        if timeout is None:
            raise ModelitoConfigurationError("Responses requires an explicit deadline")
        self.model = model
        self._api_key = api_key
        self.timeout = timeout

    def chat_typed(
        self, messages: Iterable[MessageInput], settings: dict[str, Any] | None = None,
        *, options: ChatOptions,
    ) -> Response:
        # Registry callers may invoke the adapter directly, rather than
        # through Client's configuration check. Do not drop their intent.
        if getattr(self, "_modelito_explicit_strict", True) is not True:
            raise ModelitoConfigurationError("Responses requires strict configuration")
        if getattr(self, "_modelito_ignored_constructor_kwargs", ()):
            raise ModelitoConfigurationError("Responses cannot honour unapplied configuration")
        return request_responses(
            messages, model=self.model, api_key=self._api_key,
            timeout=self.timeout, settings=settings, options=options,
        )

    def summarize(
        self, messages: Iterable[MessageInput], settings: dict[str, Any] | None = None,
    ) -> str:
        raise ModelitoUnsupportedCapabilityError(
            "Responses requires Client.chat with explicit ChatOptions"
        )

    def list_models(self) -> list[str]:
        raise ModelitoUnsupportedCapabilityError("Responses model discovery is not implemented")
