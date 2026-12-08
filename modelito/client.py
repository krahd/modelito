"""
modelito.client

Unified Client interface for all providers.

- Abstract base class: Client
- Factory logic: Client(provider=..., model=...)
- Unified interface: summarize, stream, list_models, etc.
- Provider-specific features accessible via .provider
"""

from __future__ import annotations
from dataclasses import is_dataclass
from copy import deepcopy
from inspect import getattr_static
import json
import os
import platform
from typing import Any, Dict, Iterable, List, Optional, Sequence, Type, Union, cast
from .config import load_config
from .provider_registry import (
    EXPLICIT_HOSTED_PROVIDERS,
    get_provider,
    list_embedders,
    list_providers,
    supports_typed_chat,
    supports_typed_stream,
)
from .chat_stream import ChatEventStream
from .provider import MessageInput, Provider
from .messages import (
    ChatOptions,
    Response,
    validate_chat_messages,
    validate_typed_response,
)
from .exceptions import (
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoUnsupportedCapabilityError,
)
from .model_metadata import get_model_metadata
from .normalization import normalize_metadata
from .probes import probe_ollama_status, probe_omlx_status


_UNSET = object()


class Client:
    """
    Unified LLM Client interface for all providers.
    Use Client(provider="openai", model="gpt-3.5-turbo") for runtime selection.
    """

    def __init__(
        self,
        provider: Union[str, Provider] = "openai",
        model: Optional[str] = None,
        prefer: Optional[Iterable[str]] = None,
        **kwargs,
    ):
        # Retain caller intent before registry filtering or legacy defaults.
        self._has_explicit_strict = "strict" in kwargs
        self._explicit_strict = kwargs.get("strict")
        self._unapplied_provider_configuration = False
        profile_path = kwargs.pop("profile_path", None)
        provider_env_var = str(kwargs.pop("provider_env_var", "MODELITO_PROVIDER"))
        remote_provider_env_var = str(
            kwargs.pop("remote_provider_env_var", "MODELITO_REMOTE_PROVIDER")
        )
        default_provider = str(kwargs.pop("default_provider", "openai"))
        auto_probe_timeout = float(kwargs.pop("auto_probe_timeout", 1.5))
        prefer_list = list(prefer or [])

        if isinstance(provider, str):
            provider_name = self._resolve_provider_name(
                provider=provider,
                model=model,
                prefer=prefer_list,
                profile_path=profile_path,
                provider_env_var=provider_env_var,
                remote_provider_env_var=remote_provider_env_var,
                default_provider=default_provider,
                auto_probe_timeout=auto_probe_timeout,
                provider_kwargs=kwargs,
            )
            if provider_name in EXPLICIT_HOSTED_PROVIDERS and self._normalize_provider_name(provider) != provider_name:
                raise ModelitoConfigurationError(
                    "Hosted typed chat requires explicit provider selection; auto is not consent"
                )
            resolved_provider = get_provider(provider_name, model=model, **kwargs)
            if resolved_provider is None:
                raise ValueError(f"Unknown provider: {provider_name}")
            self.provider = resolved_provider
        else:
            self.provider = provider
            self._unapplied_provider_configuration = bool(set(kwargs) - {"strict"}) or (
                model is not None and model != getattr(provider, "model", None)
            )
        self.model = model or getattr(self.provider, "model", None)

    @staticmethod
    def _normalize_provider_name(name: str) -> str:
        value = str(name or "").strip().lower()
        if value == "om":
            return "omlx"
        return value

    @classmethod
    def _ensure_known_provider(cls, name: str, source: str) -> str:
        normalized = cls._normalize_provider_name(name)
        if normalized not in set(list_providers()) and normalized != "auto":
            raise ValueError(f"Unknown provider in {source}: {name}")
        return normalized

    @staticmethod
    def _extract_provider_from_profile(config: Dict[str, Any]) -> Optional[str]:
        if not isinstance(config, dict):
            return None
        provider = config.get("provider")
        if isinstance(provider, str) and provider.strip():
            return provider.strip()
        profile = config.get("profile")
        if isinstance(profile, dict):
            provider = profile.get("provider")
            if isinstance(provider, str) and provider.strip():
                return provider.strip()
        modelito = config.get("modelito")
        if isinstance(modelito, dict):
            provider = modelito.get("provider")
            if isinstance(provider, str) and provider.strip():
                return provider.strip()
        return None

    @classmethod
    def _provider_from_project_profile(
        cls, profile_path: Optional[str] = None
    ) -> Optional[str]:
        candidates: List[str] = []
        if profile_path:
            candidates.append(str(profile_path))
        env_profile = os.getenv("MODELITO_PROFILE")
        if env_profile:
            candidates.append(env_profile)
        candidates.extend([".modelito.json", ".modelito.yaml", ".modelito.yml"])

        for path in candidates:
            config = load_config(path)
            if not config:
                continue
            found = cls._extract_provider_from_profile(config)
            if isinstance(found, str) and found.strip():
                return cls._ensure_known_provider(found, f"project profile {path}")
        return None

    @staticmethod
    def _is_macos_apple_silicon() -> bool:
        return platform.system() == "Darwin" and platform.machine().lower() in {
            "arm64",
            "aarch64",
        }

    @staticmethod
    def _omlx_probe(
        model: Optional[str], provider_kwargs: Dict[str, Any], timeout: float
    ) -> Dict[str, Any]:
        status = probe_omlx_status(
            model=model,
            base_url=provider_kwargs.get("base_url"),
            api_key=provider_kwargs.get("api_key"),
            probe_timeout=float(provider_kwargs.get("timeout") or timeout),
        )
        return {
            "provider": status.provider,
            "available": status.ready,
            "models": status.models,
            "endpoint": status.endpoint,
            "reason": status.reason or None,
            "setup_hint": status.setup_hint,
        }

    @staticmethod
    def _ollama_probe(
        model: Optional[str], provider_kwargs: Dict[str, Any], timeout: float
    ) -> Dict[str, Any]:
        status = probe_ollama_status(
            model=model,
            host=provider_kwargs.get("host"),
            port=provider_kwargs.get("port"),
            probe_timeout=timeout,
        )
        return {
            "provider": status.provider,
            "available": status.ready,
            "models": status.models,
            "endpoint": status.endpoint,
            "reason": status.reason or None,
            "setup_hint": status.setup_hint,
        }

    @staticmethod
    def _probe_summary(probe: Dict[str, Any]) -> str:
        status = "ready" if probe.get("available") else "not ready"
        endpoint = probe.get("endpoint") or "unknown endpoint"
        reason = probe.get("reason") or "ok"
        models = probe.get("models") or []
        model_part = f", models={models}" if models else ""
        return f"{probe.get('provider')}: {status} at {endpoint} ({reason}{model_part})"

    @classmethod
    def _auto_select_provider(
        cls,
        model: Optional[str],
        provider_kwargs: Dict[str, Any],
        remote_provider_env_var: str,
        prefer: Sequence[str],
        auto_probe_timeout: float,
    ) -> Optional[str]:
        probe_results: List[Dict[str, Any]] = []

        def try_preferred(name: str) -> Optional[str]:
            normalized = cls._normalize_provider_name(name)
            if normalized == "omlx":
                probe = cls._omlx_probe(model, provider_kwargs, auto_probe_timeout)
                probe_results.append(probe)
                return "omlx" if probe.get("available") else None
            if normalized == "ollama":
                probe = cls._ollama_probe(model, provider_kwargs, auto_probe_timeout)
                probe_results.append(probe)
                return "ollama" if probe.get("available") else None
            if normalized in set(list_providers()):
                return normalized
            return None

        for candidate in prefer:
            selected = try_preferred(candidate)
            if selected:
                return selected

        if cls._is_macos_apple_silicon():
            omx_probe = cls._omlx_probe(model, provider_kwargs, auto_probe_timeout)
            probe_results.append(omx_probe)
            if omx_probe.get("available"):
                return "omlx"
            ollama_probe = cls._ollama_probe(model, provider_kwargs, auto_probe_timeout)
            probe_results.append(ollama_probe)
            if ollama_probe.get("available"):
                return "ollama"
            raise ValueError(
                "Auto provider could not find a usable local backend on macOS "
                "Apple Silicon. "
                + "; ".join(cls._probe_summary(p) for p in probe_results)
                + ". Install/start one backend and ensure the requested model is "
                "available (for Ollama: `ollama pull <model>`)."
            )

        ollama_probe = cls._ollama_probe(model, provider_kwargs, auto_probe_timeout)
        probe_results.append(ollama_probe)
        if ollama_probe.get("available"):
            return "ollama"

        remote_provider = os.getenv(remote_provider_env_var)
        if isinstance(remote_provider, str) and remote_provider.strip():
            normalized = cls._ensure_known_provider(
                remote_provider, remote_provider_env_var
            )
            if normalized != "auto":
                return normalized

        return None

    @classmethod
    def _resolve_provider_name(
        cls,
        provider: str,
        model: Optional[str],
        prefer: Sequence[str],
        profile_path: Optional[str],
        provider_env_var: str,
        remote_provider_env_var: str,
        default_provider: str,
        auto_probe_timeout: float,
        provider_kwargs: Dict[str, Any],
    ) -> str:
        requested = cls._ensure_known_provider(provider, "provider argument")

        # 1) Explicit provider argument wins unless it's explicit auto mode.
        if requested != "auto":
            return requested

        # 2) Project profile provider.
        profile_provider = cls._provider_from_project_profile(profile_path)
        if profile_provider:
            if profile_provider != "auto":
                return profile_provider

        # 3) Environment provider.
        env_provider = os.getenv(provider_env_var)
        if isinstance(env_provider, str) and env_provider.strip():
            normalized_env = cls._ensure_known_provider(env_provider, provider_env_var)
            if normalized_env != "auto":
                return normalized_env

        # 4) Auto detection.
        auto_name = cls._auto_select_provider(
            model=model,
            provider_kwargs=provider_kwargs,
            remote_provider_env_var=remote_provider_env_var,
            prefer=prefer,
            auto_probe_timeout=auto_probe_timeout,
        )
        if auto_name:
            return auto_name

        # 5) Old/default provider fallback.
        return cls._ensure_known_provider(default_provider, "default provider")

    def chat_parsed(
        self,
        messages: Iterable[MessageInput],
        schema: Type[Any],
        settings: Optional[Dict[str, Any]] = None,
        strict_schema: bool = True,
    ) -> Any:
        """Return a parsed structured object instead of the raw JSON dict."""
        result = self.chat_json(
            messages,
            schema=schema,
            settings=settings,
            strict_schema=strict_schema,
        )

        annotations = getattr(schema, "__annotations__", None)
        if is_dataclass(schema):
            return cast(Any, schema)(**result)
        if callable(getattr(schema, "model_validate", None)):
            return cast(Any, schema).model_validate(result)
        if callable(getattr(schema, "parse_obj", None)):
            return cast(Any, schema).parse_obj(result)
        if annotations:
            return result
        return result

    def list_models(self) -> List[str]:
        return self.provider.list_models()

    def summarize(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[Dict[str, Any]] = None,
    ) -> str:
        return self.provider.summarize(messages, settings)

    def stream(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[Dict[str, Any]] = None,
    ) -> Iterable[str]:
        if hasattr(self.provider, "stream"):
            yield from cast(Any, self.provider).stream(messages, settings)
            return
        # Fallback: yield the full result as one chunk
        yield self.summarize(messages, settings)

    def model_metadata(self, model: Optional[str] = None) -> Dict[str, Any]:
        target_model = model or self.model
        if hasattr(self.provider, "model_metadata"):
            raw_metadata = cast(Any, self.provider).model_metadata(target_model)
            return normalize_metadata(raw_metadata)
        if target_model is None:
            return {}
        return get_model_metadata(target_model)

    def embed(self, texts: Iterable[str], **kwargs) -> List[List[float]]:
        if hasattr(self.provider, "embed"):
            return cast(Any, self.provider).embed(texts, **kwargs)
        raise NotImplementedError("This provider does not support embeddings.")

    def chat(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[Dict[str, Any]] = None,
        *,
        options: Optional[ChatOptions] = None,
    ) -> Response:
        """Return a full :class:`~modelito.messages.Response` with metadata.

        Omitting options preserves legacy chat/summarize dispatch. Supplying
        ChatOptions selects the explicitly advertised strict typed surface.
        """
        if options is not None:
            self._check_typed_configuration(options)
            if not supports_typed_chat(self.provider):
                raise ModelitoUnsupportedCapabilityError(
                    "Provider does not advertise strict typed chat"
                )
            method = getattr(self.provider, "chat_typed", None)
            if not callable(method):
                raise ModelitoUnsupportedCapabilityError(
                    "Provider has no strict typed chat implementation"
                )
            validated_messages, copied_settings = self._copy_typed_request(messages, settings)
            response = method(validated_messages, copied_settings, options=options)
            return validate_typed_response(response, options)
        if hasattr(self.provider, "chat"):
            return cast(Any, self.provider).chat(messages, settings)
        text = self.summarize(messages, settings)
        return Response(text=text)

    def stream_events(
        self,
        messages: Iterable[MessageInput],
        settings: Optional[Dict[str, Any]] = None,
        *,
        options: Optional[ChatOptions] = None,
    ) -> ChatEventStream:
        """Return strict provisional events; only finished carries a result.

        None selects default capture options here. This method never falls back
        to legacy streaming or synchronous inference. Use a context manager or
        close the returned stream on early exit.
        """
        options = ChatOptions() if options is None else options
        self._check_typed_configuration(options)
        if not supports_typed_stream(self.provider):
            raise ModelitoUnsupportedCapabilityError(
                "Provider does not advertise strict typed streaming"
            )
        method = getattr(self.provider, "stream_typed", None)
        if not callable(method):
            raise ModelitoUnsupportedCapabilityError(
                "Provider has no strict typed streaming implementation"
            )
        validated_messages, copied_settings = self._copy_typed_request(messages, settings)
        stream = method(validated_messages, copied_settings, options=options)
        if not isinstance(stream, ChatEventStream):
            self._discard_invalid_stream(stream)
            raise ModelitoBadResponseError("Typed provider did not return a ChatEventStream")
        if stream.options != options:
            self._discard_invalid_stream(stream)
            raise ModelitoBadResponseError("Typed stream changed the requested capture options")
        if stream.closed:
            raise ModelitoBadResponseError("Typed provider returned an already closed stream")
        return stream

    @staticmethod
    def _discard_invalid_stream(stream) -> None:
        # A provider may have allocated a transport before returning an invalid
        # object. Dispose it without replacing or leaking the contract error.
        try:
            close = getattr(stream, "close", None)
            if callable(close):
                close()
        except Exception:
            pass

    def _check_typed_configuration(self, options: ChatOptions) -> None:
        if not isinstance(options, ChatOptions):
            raise ModelitoConfigurationError("options must be ChatOptions or None")
        explicit_strict = getattr_static(self.provider, "_modelito_explicit_strict", _UNSET)
        configurations = [explicit_strict]
        if self._has_explicit_strict:
            configurations.append(self._explicit_strict)
        for configured in configurations:
            if configured is not _UNSET and configured is not True:
                raise ModelitoConfigurationError(
                    "Typed chat conflicts with explicit non-strict configuration"
                )
        ignored = getattr_static(self.provider, "_modelito_ignored_constructor_kwargs", ())
        if self._unapplied_provider_configuration or ignored:
            raise ModelitoConfigurationError(
                "Typed chat cannot honour unapplied provider configuration"
            )

    @staticmethod
    def _copy_typed_request(messages, settings):
        validated_messages = validate_chat_messages(messages)
        if settings is not None and not isinstance(settings, dict):
            raise ModelitoConfigurationError("settings must be a dictionary or None")
        try:
            copied_settings = deepcopy(settings)
        except Exception:
            raise ModelitoConfigurationError("settings cannot be copied safely") from None
        return validated_messages, copied_settings

    def chat_json(
        self,
        messages: Iterable[MessageInput],
        schema: Optional[Type[Any]] = None,
        settings: Optional[Dict[str, Any]] = None,
        strict_schema: bool = False,
    ) -> dict:
        """Request structured JSON output from the provider.

        Injects ``response_format={"type": "json_object"}`` into *settings*
        and returns the parsed JSON dict.

        Args:
            messages: Conversation messages.
            schema: Optional TypedDict or dataclass whose ``__annotations__``
                are used to verify that all declared keys are present.
            settings: Extra provider settings merged with
                ``response_format``.
            strict_schema: When ``True``, performs stronger runtime validation
                when possible: dataclass construction and Pydantic-style
                ``model_validate``/``parse_obj`` hooks.

        Returns:
            Parsed JSON dict from the provider response.

        Raises:
            ValueError: If the provider response is not valid JSON, is valid
                JSON but not an object (for example ``[]`` or ``"text"``), or
                if *schema* is given and required keys are missing.
        """
        merged: Dict[str, Any] = dict(settings or {})
        merged["response_format"] = {"type": "json_object"}

        if hasattr(self.provider, "chat"):
            response = cast(Any, self.provider).chat(messages, merged)
            text = response.text
        else:
            text = self.summarize(messages, merged)

        if not isinstance(text, str):
            raise ValueError(
                f"Provider did not return JSON text: got {type(text).__name__}"
            )
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Provider did not return valid JSON: {text!r}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(
                "Provider returned JSON that is not an object: "
                f"{type(parsed).__name__} {text!r}"
            )
        result: Dict[str, Any] = parsed

        if schema is not None:
            annotations = getattr(schema, "__annotations__", None)
            if annotations:
                missing = [k for k in annotations if k not in result]
                if missing:
                    raise ValueError(f"JSON response missing required keys: {missing}")

        if strict_schema and schema is not None:
            if is_dataclass(schema):
                try:
                    cast(Any, schema)(**result)
                except Exception as exc:
                    raise ValueError(
                        f"JSON response failed dataclass validation: {exc}"
                    ) from exc
            elif callable(getattr(schema, "model_validate", None)):
                try:
                    cast(Any, schema).model_validate(result)
                except Exception as exc:
                    raise ValueError(
                        f"JSON response failed model validation: {exc}"
                    ) from exc
            elif callable(getattr(schema, "parse_obj", None)):
                try:
                    cast(Any, schema).parse_obj(result)
                except Exception as exc:
                    raise ValueError(
                        f"JSON response failed model validation: {exc}"
                    ) from exc

        return result

    @property
    def provider_name(self) -> str:
        return getattr(self.provider, "__class__", type(self.provider)).__name__

    @staticmethod
    def available_providers() -> List[str]:
        return list_providers()

    @staticmethod
    def available_embedders() -> List[str]:
        return list_embedders()

    # Expose provider-specific features if needed
    def __getattr__(self, item):
        # Allow access to provider-specific methods/attributes. Look up the
        # provider without re-entering __getattr__ so a partially constructed
        # instance (copy, pickle, or a failed __init__) raises AttributeError
        # instead of recursing until RecursionError.
        try:
            provider = self.__dict__["provider"]
        except KeyError:
            raise AttributeError(item) from None
        return getattr(provider, item)
