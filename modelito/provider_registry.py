"""Provider and embedder registry helpers for Modelito."""

from inspect import Parameter, getattr_static, signature
from typing import Any, Dict, List, Optional, Type

from .basert import BaseRTProvider
from .claude import ClaudeProvider
from .gemini import GeminiProvider
from .hosted_chat import AnthropicMessagesProvider, GeminiGenerateContentProvider
from .exceptions import ModelitoConfigurationError
from .mock_provider import MockProvider
from .ollama_strict import OllamaProvider
from .omlx import OMLXProvider
from .openai import OpenAIProvider
from .openai_responses import OpenAIResponsesProvider
from .provider import EmbeddingProvider, SyncProvider
from .vllm_mlx import VLLMMLXProvider


EXPLICIT_HOSTED_PROVIDERS = frozenset({"openai-responses", "anthropic-messages", "gemini-generate-content"})


PROVIDER_REGISTRY: Dict[str, Type] = {
    "openai": OpenAIProvider,
    "openai-responses": OpenAIResponsesProvider,
    "anthropic-messages": AnthropicMessagesProvider,
    "gemini-generate-content": GeminiGenerateContentProvider,
    "anthropic": ClaudeProvider,
    "claude": ClaudeProvider,
    "google": GeminiProvider,
    "gemini": GeminiProvider,
    "ollama": OllamaProvider,
    "omlx": OMLXProvider,
    "om": OMLXProvider,
    "basert": BaseRTProvider,
    "vllm-mlx": VLLMMLXProvider,
    "vllm_mlx": VLLMMLXProvider,
    "mock": MockProvider,
}

EMBEDDER_REGISTRY: Dict[str, Type] = {
    name: cls for name, cls in PROVIDER_REGISTRY.items() if name not in EXPLICIT_HOSTED_PROVIDERS
}


def get_provider(name: str, **kwargs: Any) -> Optional[SyncProvider]:
    """Instantiate a provider by name, or return ``None`` when unknown."""
    cls = PROVIDER_REGISTRY.get(name.lower())
    if cls is None:
        return None
    try:
        params = signature(cls.__init__).parameters
    except (TypeError, ValueError):
        filtered = kwargs
    else:
        accepts_var_kwargs = any(
            param.kind == Parameter.VAR_KEYWORD for param in params.values()
        )
        filtered = (
            kwargs
            if accepts_var_kwargs
            else {
                key: value
                for key, value in kwargs.items()
                if key in params and key != "self"
            }
        )
    # A constructor failure is not a reason to instantiate a second time.
    provider = cls(**filtered)
    ignored = tuple(
        key
        for key, value in kwargs.items()
        if key not in filtered
        and key != "strict"
        and not (key == "model" and value is None)
    )
    if ignored:
        try:
            setattr(provider, "_modelito_ignored_constructor_kwargs", ignored)
        except (AttributeError, TypeError):
            if supports_typed_chat(provider) or supports_typed_stream(provider):
                raise ModelitoConfigurationError(
                    "Typed provider cannot retain unapplied configuration"
                ) from None
    if "strict" in kwargs:
        try:
            setattr(provider, "_modelito_explicit_strict", kwargs["strict"])
        except (AttributeError, TypeError):
            if supports_typed_chat(provider) or supports_typed_stream(provider):
                raise ModelitoConfigurationError(
                    "Typed provider cannot retain explicit strict configuration"
                ) from None
    return provider


def supports_typed_chat(provider: Any) -> bool:
    """Return an explicitly declared capability without following proxies."""
    return getattr_static(provider, "supports_typed_chat", False) is True


def supports_typed_stream(provider: Any) -> bool:
    """Return the separate event-stream capability without proxy forwarding."""
    return getattr_static(provider, "supports_typed_stream", False) is True


def get_provider_capabilities(name: str) -> frozenset[str]:
    """Inspect registered capabilities without constructing a provider."""
    cls = PROVIDER_REGISTRY.get(name.lower())
    if cls is None:
        return frozenset()
    capabilities = set()
    if supports_typed_chat(cls) and callable(getattr_static(cls, "chat_typed", None)):
        capabilities.add("typed_chat")
        if getattr_static(cls, "supports_typed_generate", False) is True:
            capabilities.add("typed_generate")
    if supports_typed_stream(cls) and callable(getattr_static(cls, "stream_typed", None)):
        capabilities.add("typed_stream")
    return frozenset(capabilities)


def get_embedder(name: str, **kwargs: Any) -> Optional[EmbeddingProvider]:
    """Instantiate an embedder by name, or return ``None`` when unknown."""
    cls = EMBEDDER_REGISTRY.get(name.lower())
    if cls is not None:
        try:
            params = signature(cls.__init__).parameters
            accepts_var_kwargs = any(
                param.kind == Parameter.VAR_KEYWORD for param in params.values()
            )
            if accepts_var_kwargs:
                return cls(**kwargs)
            filtered = {
                key: value
                for key, value in kwargs.items()
                if key in params and key != "self"
            }
            return cls(**filtered)
        except Exception:
            return cls(**kwargs)
    return None


def list_providers() -> List[str]:
    """Return the available provider names."""
    return list(PROVIDER_REGISTRY.keys())


def list_embedders() -> List[str]:
    """Return the available embedder names."""
    return list(EMBEDDER_REGISTRY.keys())
