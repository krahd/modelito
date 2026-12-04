from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import (
    Any,
    Dict,
    Iterable,
    List,
    Literal,
    Mapping,
    Optional,
    TypeAlias,
    Union,
)

from .exceptions import ModelitoBadResponseError, ModelitoConfigurationError


ResponseStatus = Literal[
    "completed", "incomplete", "refused", "tool_call", "no_answer", "unknown"
]
ReasoningStatus = Literal[
    "not_requested",
    "available",
    "not_returned",
    "unsupported",
    "opaque_only",
    "unknown",
]
ReasoningKind = Literal["trace", "summary", "unclassified"]


@dataclass(frozen=True)
class ChatOptions:
    """Opt into strict typed chat and choose which provider data is exposed.

    Capture does not enable reasoning computation or persist anything. Raw
    capture may contain reasoning even when readable reasoning capture is off.
    Unsupported native continuation must be rejected before inference.
    """

    capture_reasoning: bool = False
    capture_raw: bool = False
    capture_continuation: bool = False

    def __post_init__(self) -> None:
        for name in ("capture_reasoning", "capture_raw", "capture_continuation"):
            if type(getattr(self, name)) is not bool:
                raise ModelitoConfigurationError(f"{name} must be a boolean")


@dataclass(frozen=True)
class AnswerPart:
    """One provider-declared answer block, with its original logical identity."""

    text: str = field(repr=False)
    block_index: int = 0
    source_id: Optional[str] = None

    def __post_init__(self) -> None:
        _validate_part(self.text, self.block_index, self.source_id)


@dataclass(frozen=True)
class ReasoningPart:
    """An exposed trace or summary, never a reconstruction of private thought."""

    kind: ReasoningKind
    text: str = field(repr=False)
    block_index: int = 0
    source_id: Optional[str] = None

    def __post_init__(self) -> None:
        _validate_part(self.text, self.block_index, self.source_id)
        _validate_reasoning_kind(self.kind)


def _validate_reasoning_kind(kind: ReasoningKind) -> None:
    if not isinstance(kind, str) or kind not in {"trace", "summary", "unclassified"}:
        raise ModelitoConfigurationError("Unknown reasoning kind")


def _validate_part(text: str, block_index: int, source_id: Optional[str]) -> None:
    if not isinstance(text, str):
        raise ModelitoConfigurationError("Part text must be a string")
    if type(block_index) is not int or block_index < 0:
        raise ModelitoConfigurationError(
            "Part block_index must be a nonnegative integer"
        )
    if source_id is not None and not isinstance(source_id, str):
        raise ModelitoConfigurationError("Part source_id must be a string or None")


class Role(Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    FUNCTION = "function"


@dataclass(frozen=True)
class Message:
    role: str
    content: str
    name: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


@dataclass
class Response:
    text: str
    raw: Optional[Any] = field(default=None, repr=False)
    model: Optional[str] = None
    finish_reason: Optional[str] = None
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    answer_parts: tuple[AnswerPart, ...] = field(default=(), repr=False)
    reasoning_parts: tuple[ReasoningPart, ...] = field(default=(), repr=False)
    reasoning_status: ReasoningStatus = "unknown"
    reasoning_tokens: Optional[int] = None
    status: ResponseStatus = "unknown"
    provider: Optional[str] = None
    api_family: Optional[str] = None
    requested_model: Optional[str] = None
    request_id: Optional[str] = None
    adapter_version: Optional[str] = None
    continuation: Optional[Any] = field(default=None, repr=False)
    provider_metadata: Dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def reasoning_text(self) -> Optional[str]:
        """Concatenate captured nonempty parts without inserting characters."""
        text = "".join(part.text for part in self.reasoning_parts if part.text)
        return text or None


@dataclass(frozen=True)
class AnswerDelta:
    """Provisional answer text for one ordered logical block.

    This data type does not advertise a streaming implementation. A consumer
    must wait for a verified ChatFinished before committing an answer.
    """

    sequence: int
    text: str = field(repr=False)
    block_index: int = 0
    source_id: Optional[str] = field(default=None, repr=False)
    kind: Literal["answer_delta"] = field(default="answer_delta", init=False)

    def __post_init__(self) -> None:
        _validate_event_sequence(self.sequence)
        _validate_part(self.text, self.block_index, self.source_id)


@dataclass(frozen=True)
class ReasoningDelta:
    """Provisional exposed reasoning, classified independently of the answer."""

    sequence: int
    text: str = field(repr=False)
    reasoning_kind: ReasoningKind
    block_index: int = 0
    source_id: Optional[str] = field(default=None, repr=False)
    kind: Literal["reasoning_delta"] = field(default="reasoning_delta", init=False)

    def __post_init__(self) -> None:
        _validate_event_sequence(self.sequence)
        _validate_part(self.text, self.block_index, self.source_id)
        _validate_reasoning_kind(self.reasoning_kind)


@dataclass(frozen=True)
class ChatFinished:
    """The assembled Response at a provider's verified terminal boundary.

    A streaming adapter must validate the Response and terminal boundary before
    emitting this event. Freezing the event does not freeze the legacy Response.
    """

    sequence: int
    response: Response = field(repr=False)
    kind: Literal["finished"] = field(default="finished", init=False)

    def __post_init__(self) -> None:
        _validate_event_sequence(self.sequence)
        if not isinstance(self.response, Response):
            raise ModelitoConfigurationError("Finished event requires a Response")


def _validate_event_sequence(sequence: int) -> None:
    if type(sequence) is not int or sequence < 0:
        raise ModelitoConfigurationError("Event sequence must be a nonnegative integer")


ChatEvent: TypeAlias = Union[AnswerDelta, ReasoningDelta, ChatFinished]


Messages = List[Message]


def validate_chat_messages(messages: Iterable[Any]) -> List[Dict[str, str]]:
    """Validate the strict v1 text-only input without lossy normalisation.

    Strings are the documented shorthand for a user message. Mapping messages
    require exactly role/content; Message.name and metadata are unsupported in
    v1 unless absent. Legacy flatten_message_inputs remains unchanged.
    """
    if isinstance(messages, (str, bytes, Mapping)) or messages is None:
        raise ModelitoConfigurationError(
            "messages must be an iterable of chat messages"
        )
    try:
        iterator = iter(messages)
    except TypeError:
        raise ModelitoConfigurationError("messages must be iterable") from None
    result: List[Dict[str, str]] = []
    for index, message in enumerate(iterator):
        if isinstance(message, Message):
            if type(message) is not Message or set(vars(message)) != {
                "role",
                "content",
                "name",
                "metadata",
            }:
                raise ModelitoConfigurationError(
                    f"Message {index} has unsupported additional attributes"
                )
            if message.name is not None or message.metadata is not None:
                raise ModelitoConfigurationError(
                    f"Message {index} has unsupported name or metadata"
                )
            role, content = message.role, message.content
        elif isinstance(message, str):
            role, content = "user", message
        elif isinstance(message, Mapping):
            if set(message) != {"role", "content"}:
                raise ModelitoConfigurationError(
                    f"Message {index} requires exactly role and content"
                )
            role, content = message["role"], message["content"]
        else:
            raise ModelitoConfigurationError(f"Message {index} has an unsupported type")
        if not isinstance(role, str) or role not in {"system", "user", "assistant"}:
            raise ModelitoConfigurationError(f"Message {index} has an unsupported role")
        if not isinstance(content, str):
            raise ModelitoConfigurationError(
                f"Message {index} content must be a string"
            )
        result.append({"role": role, "content": content})
    return result


def validate_typed_response(response: Any, options: ChatOptions) -> Response:
    """Reject an adapter result that violates the advertised typed contract."""
    if not isinstance(response, Response) or not isinstance(response.text, str):
        raise ModelitoBadResponseError(
            "Typed provider did not return a textual Response"
        )
    if not isinstance(response.answer_parts, tuple) or not all(
        isinstance(part, AnswerPart) for part in response.answer_parts
    ):
        raise ModelitoBadResponseError("Typed response has invalid answer parts")
    if "".join(part.text for part in response.answer_parts) != response.text:
        raise ModelitoBadResponseError("Typed answer parts do not match answer text")
    if not isinstance(response.reasoning_parts, tuple) or not all(
        isinstance(part, ReasoningPart) for part in response.reasoning_parts
    ):
        raise ModelitoBadResponseError("Typed response has invalid reasoning parts")
    if not isinstance(response.status, str) or response.status not in {
        "completed",
        "incomplete",
        "refused",
        "tool_call",
        "no_answer",
        "unknown",
    }:
        raise ModelitoBadResponseError("Typed response has an invalid status")
    if not isinstance(
        response.reasoning_status, str
    ) or response.reasoning_status not in {
        "not_requested",
        "available",
        "not_returned",
        "unsupported",
        "opaque_only",
        "unknown",
    }:
        raise ModelitoBadResponseError("Typed response has an invalid reasoning status")
    if not options.capture_reasoning and (
        response.reasoning_parts or response.reasoning_status != "not_requested"
    ):
        raise ModelitoBadResponseError(
            "Typed provider violated reasoning capture policy"
        )
    if options.capture_reasoning:
        if response.reasoning_status == "not_requested":
            raise ModelitoBadResponseError(
                "Typed provider ignored reasoning capture request"
            )
        if (response.reasoning_text is not None) != (
            response.reasoning_status == "available"
        ):
            raise ModelitoBadResponseError(
                "Reasoning availability does not match captured parts"
            )
    if not options.capture_raw and response.raw is not None:
        raise ModelitoBadResponseError("Typed provider violated raw capture policy")
    if not options.capture_continuation and response.continuation is not None:
        raise ModelitoBadResponseError(
            "Typed provider violated continuation capture policy"
        )
    for name in ("tokens_in", "tokens_out", "reasoning_tokens"):
        count = getattr(response, name)
        if count is not None and (type(count) is not int or count < 0):
            raise ModelitoBadResponseError("Typed response has invalid usage counts")
    for name in (
        "model",
        "finish_reason",
        "provider",
        "api_family",
        "requested_model",
        "request_id",
        "adapter_version",
    ):
        value = getattr(response, name)
        if value is not None and not isinstance(value, str):
            raise ModelitoBadResponseError(
                "Typed response has invalid identity metadata"
            )
    if not isinstance(response.provider_metadata, dict):
        raise ModelitoBadResponseError("Typed response has invalid provider metadata")
    return response


def _content_text(content: Any) -> str:
    """Return message text without inventing any.

    ``None`` (for example an assistant tool-call message) becomes ``""``
    rather than the literal string ``"None"``. OpenAI-style content-part
    lists contribute their ``text`` parts.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            part["text"] if isinstance(part, Mapping) else part
            for part in content
            if isinstance(part, str)
            or (isinstance(part, Mapping) and isinstance(part.get("text"), str))
        ]
        return "".join(parts)
    return str(content)


def flatten_message_inputs(messages: Iterable[Any]) -> List[Dict[str, str]]:
    """Convert supported message inputs into OpenAI-style dicts.

    Accepts ``Message`` instances, plain strings, and dict-like values with
    ``role``/``content`` keys. This helper is intentionally lightweight and
    shared by the OpenAI-compatible providers.
    """
    out: List[Dict[str, str]] = []
    for message in messages or []:
        if isinstance(message, Message):
            out.append({"role": message.role, "content": message.content})
        elif isinstance(message, str):
            out.append({"role": "user", "content": message})
        elif isinstance(message, Mapping):
            out.append(
                {
                    "role": str(message.get("role") or "user"),
                    "content": _content_text(message.get("content")),
                }
            )
        else:
            raise TypeError(
                "Messages must be Message, str, or dict with role/content; "
                f"got {type(message).__name__}"
            )
    return out
