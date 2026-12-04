"""Compatibility and fidelity of the explicitly selected typed chat boundary."""

from dataclasses import FrozenInstanceError, dataclass
from copy import deepcopy
import pickle
from types import MappingProxyType

import pytest

from modelito import (
    AnswerPart,
    ChatOptions,
    Client,
    Message,
    ModelitoBadResponseError,
    ModelitoConfigurationError,
    ModelitoUnsupportedCapabilityError,
    ReasoningPart,
    Response,
    get_provider_capabilities,
)
from modelito.messages import validate_chat_messages
from modelito.provider_registry import PROVIDER_REGISTRY, get_provider


class LegacyProvider:
    model = "legacy"

    def __init__(self):
        self.calls = 0

    def list_models(self):
        return [self.model]

    def summarize(self, messages, settings=None):
        self.calls += 1
        return "legacy answer"


class TypedProvider(LegacyProvider):
    supports_typed_chat = True
    # A legacy default is not an explicit caller request for fallback behaviour.
    strict = False

    def __init__(self):
        super().__init__()
        self.received = None
        self.result = None

    def chat_typed(self, messages, settings=None, *, options):
        self.calls += 1
        self.received = (messages, settings, options)
        if self.result is not None:
            return self.result
        reasoning = (
            (ReasoningPart("trace", "  strategy\n", 0),)
            if options.capture_reasoning
            else ()
        )
        return Response(
            text=" m \n",
            answer_parts=(AnswerPart(" m \n"),),
            reasoning_parts=reasoning,
            reasoning_status="available" if reasoning else "not_requested",
            status="completed",
        )


def test_old_response_positional_construction_remains_valid():
    response = Response("M", {"content": "M"}, "model", "stop", 2, 3)
    assert (response.text, response.raw, response.model, response.finish_reason) == (
        "M",
        {"content": "M"},
        "model",
        "stop",
    )
    assert (response.tokens_in, response.tokens_out) == (2, 3)
    assert response.status == "unknown"
    assert response.reasoning_status == "unknown"
    assert response.reasoning_text is None


def test_chat_options_and_parts_are_immutable_and_explicit():
    options = ChatOptions()
    assert not any(
        (options.capture_reasoning, options.capture_raw, options.capture_continuation)
    )
    with pytest.raises(FrozenInstanceError):
        options.capture_reasoning = True
    with pytest.raises(FrozenInstanceError):
        AnswerPart("M").text = "B"
    with pytest.raises(ModelitoConfigurationError):
        ChatOptions(capture_reasoning="false")
    with pytest.raises(ModelitoConfigurationError):
        ChatOptions(capture_raw=1)
    with pytest.raises(ModelitoConfigurationError):
        ReasoningPart([], "M")


def test_reasoning_projection_keeps_original_text_order_and_classification():
    response = Response(
        "M",
        reasoning_parts=(
            ReasoningPart("summary", " first ", 4, "item-a"),
            ReasoningPart("trace", "", 5),
            ReasoningPart("unclassified", "second\n", 7, "item-b"),
        ),
    )
    assert response.reasoning_text == " first second\n"
    assert [part.kind for part in response.reasoning_parts] == [
        "summary",
        "trace",
        "unclassified",
    ]
    assert [part.block_index for part in response.reasoning_parts] == [4, 5, 7]
    assert "first" not in repr(response)
    assert "second" not in repr(response.reasoning_parts)


def test_new_capture_fields_are_not_leaked_through_repr():
    response = Response(
        "M",
        raw={"secret": "raw-sensitive"},
        reasoning_parts=(ReasoningPart("trace", "reasoning-sensitive"),),
        continuation="continuation-sensitive",
        provider_metadata={"value": "metadata-sensitive"},
    )
    assert "sensitive" not in repr(response)
    assert "text='M'" in repr(response)


def test_legacy_chat_dispatch_does_not_require_new_capability():
    provider = LegacyProvider()
    result = Client(provider).chat(["hello"], {"legacy-option": object()})
    assert result.text == "legacy answer"
    assert result.status == "unknown"
    assert provider.calls == 1


def test_options_none_preserves_legacy_path_for_typed_provider():
    provider = TypedProvider()
    assert Client(provider).chat(["hello"], options=None).text == "legacy answer"
    assert provider.calls == 1
    assert provider.received is None


def test_typed_chat_uses_one_call_and_preserves_messages_settings_and_capture():
    provider = TypedProvider()
    messages = [
        Message("system", " exact\n"),
        MappingProxyType({"role": "assistant", "content": "<think>literal</think>"}),
        {"role": "user", "content": "¿M?\n"},
        "user shorthand",
    ]
    settings = {"temperature": 0, "options": {"seed": 4}}
    produced = []

    def one_shot():
        for message in messages:
            produced.append(message)
            yield message

    options = ChatOptions(capture_reasoning=True)
    response = Client(provider).chat(one_shot(), settings, options=options)
    received, received_settings, received_options = provider.received
    assert received == [
        {"role": "system", "content": " exact\n"},
        {"role": "assistant", "content": "<think>literal</think>"},
        {"role": "user", "content": "¿M?\n"},
        {"role": "user", "content": "user shorthand"},
    ]
    assert produced == messages
    assert provider.calls == 1
    assert received_settings == settings
    assert received_settings is not settings
    assert received_settings["options"] is not settings["options"]
    assert received_options is options
    assert response.text == " m \n"
    assert response.reasoning_text == "  strategy\n"


@pytest.mark.parametrize(
    "messages",
    [
        "not a message collection",
        b"bytes",
        {"role": "user", "content": "M"},
        None,
        [{"content": "M"}],
        [{"role": "user", "content": "M", "images": []}],
        [{"role": "assistant", "content": "M", "tool_calls": []}],
        [{"role": "tool", "content": "M"}],
        [{"role": " user ", "content": "M"}],
        [{"role": "user", "content": None}],
        [{"role": "user", "content": 123}],
        [{"role": "user", "content": [{"type": "text", "text": "M"}]}],
        [Message("user", "M", name="name")],
        [Message("user", "M", metadata={})],
        [object()],
    ],
)
def test_unsupported_input_fails_before_generation(messages):
    provider = TypedProvider()
    with pytest.raises(ModelitoConfigurationError):
        Client(provider).chat(messages, options=ChatOptions())
    assert provider.calls == 0


def test_validation_does_not_echo_private_request_values():
    with pytest.raises(ModelitoConfigurationError) as error:
        validate_chat_messages([{"role": "private-role", "content": "private-content"}])
    assert "private" not in str(error.value)


def test_message_subclass_cannot_silently_drop_semantic_fields():
    @dataclass(frozen=True)
    class ImageMessage(Message):
        images: tuple[str, ...] = ("private-image",)

    provider = TypedProvider()
    with pytest.raises(ModelitoConfigurationError, match="additional attributes"):
        Client(provider).chat([ImageMessage("user", "M")], options=ChatOptions())
    assert provider.calls == 0


def test_base_message_cannot_silently_drop_added_semantic_attributes():
    message = Message("user", "M")
    # Frozen dataclasses still have an instance dictionary. Deserialisers or
    # object.__setattr__ can attach data outside the documented text contract.
    object.__setattr__(message, "images", ("private-image",))
    provider = TypedProvider()
    with pytest.raises(ModelitoConfigurationError, match="additional attributes"):
        Client(provider).chat([message], options=ChatOptions())
    assert provider.calls == 0


@pytest.mark.parametrize("options", [False, True, {}, "capture"])
def test_non_options_object_is_rejected(options):
    provider = TypedProvider()
    with pytest.raises(ModelitoConfigurationError):
        Client(provider).chat(["M"], options=options)
    assert provider.calls == 0


def test_method_without_explicit_capability_is_not_enough():
    provider = TypedProvider()
    provider.supports_typed_chat = False
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        Client(provider).chat(["M"], options=ChatOptions())
    assert provider.calls == 0


def test_proxy_cannot_accidentally_bypass_legacy_recording_contract():
    provider = TypedProvider()

    class Proxy:
        def __getattr__(self, name):
            return getattr(provider, name)

    with pytest.raises(ModelitoUnsupportedCapabilityError):
        Client(Proxy()).chat(["M"], options=ChatOptions())
    assert provider.calls == 0


def test_unsupported_provider_does_not_fall_back_to_legacy_generation():
    provider = LegacyProvider()
    with pytest.raises(ModelitoUnsupportedCapabilityError):
        Client(provider).chat(["M"], options=ChatOptions())
    assert provider.calls == 0


def test_registry_advertises_capability_without_constructing_provider(monkeypatch):
    class CannotConstruct(TypedProvider):
        def __init__(self):
            raise AssertionError("must not construct")

    monkeypatch.setitem(PROVIDER_REGISTRY, "typed-test", CannotConstruct)
    assert get_provider_capabilities("typed-test") == frozenset({"typed_chat"})
    assert get_provider_capabilities("mock") == frozenset()
    assert get_provider_capabilities("missing") == frozenset()


def test_registry_retains_explicit_false_before_constructor_filtering(monkeypatch):
    monkeypatch.setitem(PROVIDER_REGISTRY, "typed-test", TypedProvider)
    provider = get_provider("typed-test", strict=False)
    # Legacy use still works; strict typed use rejects the explicit conflict.
    assert Client(provider).chat(["M"]).text == "legacy answer"
    with pytest.raises(ModelitoConfigurationError, match="non-strict"):
        Client(provider).chat(["M"], options=ChatOptions())
    assert provider.calls == 1


def test_client_retains_false_even_when_custom_registry_ignores_it(monkeypatch):
    provider = TypedProvider()
    monkeypatch.setattr("modelito.client.get_provider", lambda *a, **kw: provider)
    with pytest.raises(ModelitoConfigurationError, match="non-strict"):
        Client("ollama", strict=False).chat(["M"], options=ChatOptions())
    assert provider.calls == 0


@pytest.mark.parametrize("configuration", [{"timeout": 1}, {"model": "ignored"}])
def test_registry_filtered_configuration_cannot_reach_typed_inference(
    monkeypatch, configuration
):
    monkeypatch.setitem(PROVIDER_REGISTRY, "typed-test", TypedProvider)
    provider = get_provider("typed-test", **configuration)
    client = Client(provider)
    assert client.chat(["M"]).text == "legacy answer"
    with pytest.raises(ModelitoConfigurationError, match="unapplied"):
        client.chat(["M"], options=ChatOptions())
    assert provider.calls == 1


def test_named_provider_keeps_filtered_configuration_for_typed_validation(monkeypatch):
    monkeypatch.setitem(PROVIDER_REGISTRY, "typed-test", TypedProvider)
    client = Client("typed-test", timeout=1)
    with pytest.raises(ModelitoConfigurationError, match="unapplied"):
        client.chat(["M"], options=ChatOptions())
    assert client.provider.calls == 0


@pytest.mark.parametrize("configuration", [{"timeout": 1}, {"model": "ignored"}])
def test_direct_provider_rejects_unapplied_configuration_only_on_typed_use(
    configuration,
):
    provider = TypedProvider()
    client = Client(provider, **configuration)
    assert client.chat(["M"]).text == "legacy answer"
    with pytest.raises(ModelitoConfigurationError, match="unapplied"):
        client.chat(["M"], options=ChatOptions())
    assert provider.calls == 1


def test_matching_model_with_direct_provider_is_not_an_unapplied_override():
    client = Client(TypedProvider(), model="legacy", strict=True)
    assert client.chat(["M"], options=ChatOptions()).status == "completed"


def test_omitted_legacy_strict_default_does_not_disable_typed_adapter(monkeypatch):
    monkeypatch.setitem(PROVIDER_REGISTRY, "typed-test", TypedProvider)
    client = Client("typed-test")
    assert client.provider.strict is False
    assert client.chat(["M"], options=ChatOptions()).status == "completed"


def test_default_strict_provenance_survives_copy_and_pickle():
    client = Client(TypedProvider())
    for reconstructed in (deepcopy(client), pickle.loads(pickle.dumps(client))):
        assert reconstructed.chat(["M"], options=ChatOptions()).status == "completed"


def test_registry_constructor_error_is_not_retried(monkeypatch):
    attempts = []

    class FailedConstructor:
        def __init__(self, model=None):
            attempts.append(model)
            raise RuntimeError("constructor failure")

    monkeypatch.setitem(PROVIDER_REGISTRY, "broken", FailedConstructor)
    with pytest.raises(RuntimeError, match="constructor failure"):
        get_provider("broken", model="model")
    assert attempts == ["model"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "invented"),
        ("status", []),
        ("reasoning_status", {}),
        ("tokens_in", -1),
        ("tokens_out", True),
        ("model", 2),
        ("reasoning_tokens", "3"),
        ("text", "different text"),
        ("raw", {"sensitive": "payload"}),
        ("continuation", "opaque state"),
        ("reasoning_parts", (ReasoningPart("trace", "private reasoning"),)),
    ],
)
def test_typed_provider_contract_violation_is_rejected(field, value):
    provider = TypedProvider()
    response = Response(
        "M",
        answer_parts=(AnswerPart("M"),),
        status="completed",
        reasoning_status="not_requested",
    )
    setattr(response, field, value)
    provider.result = response
    with pytest.raises(ModelitoBadResponseError) as error:
        Client(provider).chat(["M"], options=ChatOptions())
    assert "private reasoning" not in str(error.value)
    assert "opaque state" not in str(error.value)
    assert provider.calls == 1


def test_explicit_raw_capture_does_not_enable_readable_reasoning_capture():
    provider = TypedProvider()
    provider.result = Response(
        "M",
        raw={"message": {"thinking": "inside raw", "content": "M"}},
        answer_parts=(AnswerPart("M"),),
        status="completed",
        reasoning_status="not_requested",
    )
    result = Client(provider).chat(["M"], options=ChatOptions(capture_raw=True))
    assert result.reasoning_text is None
    assert result.raw["message"]["thinking"] == "inside raw"


def test_missing_reasoning_is_distinct_from_disabled_capture():
    provider = TypedProvider()
    provider.result = Response(
        "M",
        answer_parts=(AnswerPart("M"),),
        status="completed",
        reasoning_status="not_returned",
    )
    result = Client(provider).chat(["M"], options=ChatOptions(capture_reasoning=True))
    assert result.reasoning_text is None
    assert result.reasoning_status == "not_returned"


def test_provider_exception_is_neither_retried_nor_replaced_with_answer():
    provider = TypedProvider()

    def fail(*args, **kwargs):
        provider.calls += 1
        raise RuntimeError("provider failure")

    provider.chat_typed = fail
    with pytest.raises(RuntimeError, match="provider failure"):
        Client(provider).chat(["M"], options=ChatOptions())
    assert provider.calls == 1
