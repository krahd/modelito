"""Content-free OpenAI Responses error categories."""

from ._strict_json import loads
from .exceptions import ModelitoProviderError

_CODES = frozenset({
    "rate_limit_exceeded", "rate_limit_error", "slow_down",
    "insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached",
    "organization_spend_limit_exceeded", "project_spend_limit_exceeded",
    "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded",
    "invalid_api_key", "invalid_request_error", "model_not_found",
    "insufficient_permissions", "server_error", "server_is_overloaded",
    "context_length_exceeded",
})


def responses_error_code(error: object) -> str | None:
    """Return a recognised error.code, or error.type if the code is absent."""
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    if code is None:
        code = error.get("type")
    return code if isinstance(code, str) and code in _CODES else None


def responses_http_error_code(data: bytes) -> str | None:
    """Read only known categories from a complete JSON error body of at most 8 KiB."""
    if not isinstance(data, bytes) or len(data) > 8192:
        return None
    try:
        body = loads(data.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        return None
    return responses_error_code(body.get("error")) if isinstance(body, dict) else None


def responses_failure(message: str, code: str | None, status: int) -> ModelitoProviderError:
    failure = ModelitoProviderError(f"{message} ({code})" if code else message)
    failure.http_status = status
    failure.provider_code = code
    return failure
