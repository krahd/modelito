"""Opt-in, content-free acceptance of one real OpenAI Responses request.

No request is sent without an explicit paid-use flag, a pre-existing report
destination, an explicitly selected model and a credential from the environment.
An output-token budget does not guarantee a monetary limit.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys

import modelito
from modelito import ChatOptions, Client
from modelito.messages import Message
from modelito.exceptions import ModelitoProviderError


class AcceptanceFailure(RuntimeError):
    """A fixed non-sensitive failure code."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise AcceptanceFailure(code)


def selected_model(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,126}", value):
        raise argparse.ArgumentTypeError("Select an exact provider model ID")
    return value


def finite_timeout(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Timeout must be finite and positive") from None
    if not math.isfinite(seconds) or not 0 < seconds <= 120:
        raise argparse.ArgumentTypeError("Timeout must be finite and between 0 and 120 seconds")
    return seconds


def bounded_tokens(value: str) -> int:
    try:
        tokens = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Token budget must be an integer") from None
    if not 32 <= tokens <= 256:
        raise argparse.ArgumentTypeError("Output-token budget must be 32–256")
    return tokens


def imported_source_sha256() -> str:
    root = Path(modelito.__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def validate_response(response, requested_model: str) -> dict:
    """Cross-check raw native fields without emitting generated text."""
    raw = response.raw
    require(isinstance(raw, dict), "native_response_missing")
    require(raw.get("object") == "response", "native_response_invalid")
    require(raw.get("status") == "completed", "native_not_completed")
    require(response.status == "completed", "typed_not_completed")
    require(raw.get("model") == requested_model, "native_model_changed")
    require(response.model == requested_model and response.requested_model == requested_model,
            "typed_model_changed")
    require(response.provider == "openai" and response.api_family == "responses",
            "provider_or_api_changed")
    require(isinstance(response.text, str) and bool(response.text.strip()), "answer_missing")
    require(isinstance(raw.get("output"), list), "native_output_missing")

    text_parts = []
    reasoning_parts = []
    for item in raw["output"]:
        require(isinstance(item, dict), "native_item_invalid")
        kind = item.get("type")
        if kind == "message":
            if item.get("phase") in (None, "final_answer"):
                require(item.get("role") == "assistant", "native_answer_role")
                for part in item.get("content", []):
                    require(isinstance(part, dict), "native_answer_part_invalid")
                    if part.get("type") == "output_text":
                        require(isinstance(part.get("text"), str), "native_answer_text_invalid")
                        text_parts.append(part["text"])
        elif kind == "reasoning":
            for part in item.get("summary") or item.get("content") or ():
                require(isinstance(part, dict) and isinstance(part.get("text"), str),
                        "native_reasoning_part_invalid")
                reasoning_parts.append(part["text"])
    require(response.text == "".join(text_parts), "answer_channel_mismatch")
    require((response.reasoning_text or "") == "".join(reasoning_parts),
            "reasoning_channel_mismatch")
    require(all(part.kind in ("summary", "unclassified") for part in response.reasoning_parts),
            "reasoning_classification")
    usage = raw.get("usage") or {}
    require(isinstance(usage, dict), "native_usage_invalid")
    require(response.tokens_in == usage.get("input_tokens"), "input_usage_mismatch")
    require(response.tokens_out == usage.get("output_tokens"), "output_usage_mismatch")
    return {
        "status": response.status,
        "reported_model": response.model,
        "adapter_version": response.adapter_version,
        "reasoning_status": response.reasoning_status,
        "answer_characters": len(response.text),
        "exposed_reasoning_characters": len(response.reasoning_text or ""),
        "tokens_in": response.tokens_in,
        "tokens_out": response.tokens_out,
        "raw_output_items": len(raw["output"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=selected_model)
    parser.add_argument("--allow-paid", action="store_true",
                        help="Explicitly permit one potentially billable native Responses request")
    parser.add_argument("--max-output-tokens", type=bounded_tokens, default=256)
    parser.add_argument("--timeout", type=finite_timeout, default=30.0)
    parser.add_argument("--report-json", required=True, type=Path)
    args = parser.parse_args(argv)

    if not args.allow_paid:
        parser.error("--allow-paid is required before any hosted request")
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key or key != key.strip() or any(ord(ch) < 33 or ord(ch) > 126 for ch in key):
        parser.error("A valid explicit OPENAI_API_KEY environment credential is required")
    path = args.report_json
    if not path.is_absolute() or not path.parent.is_dir():
        parser.error("--report-json must be a new absolute path in an existing directory")

    report = {
        "schema_version": 1,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "result": "failed",
        "scope": "one-explicit-billable-openai-responses-typed-request",
        "provider": "openai-responses",
        "requested_model": args.model,
        "modelito_version": modelito.__version__,
        "modelito_source_sha256": imported_source_sha256(),
        "max_output_tokens": args.max_output_tokens,
        "timeout_seconds": args.timeout,
        "not_verified": [
            "monetary_ceiling", "zero_provider_retention", "reasoning_trace_availability",
            "hosted_streaming", "desktop_credential_storage", "other_providers",
        ],
    }
    # Reserve the new report before constructing the provider or sending a
    # billable request. Never overwrite an earlier acceptance result.
    with path.open("x", encoding="utf-8") as handle:
        try:
            response = Client(
                "openai-responses", model=args.model, api_key=key, timeout=args.timeout,
            ).chat(
                [Message(role="user", content="Reply with the word OK.")],
                {"max_output_tokens": args.max_output_tokens},
                options=ChatOptions(capture_reasoning=True, capture_raw=True),
            )
            report["observations"] = validate_response(response, args.model)
        except AcceptanceFailure as exc:
            report["failure_code"] = str(exc)
        except Exception as exc:
            # Provider body, credentials, generated content and exception
            # messages are never written, even on remote failure.
            report["failure_code"] = "operation_failed"
            report["exception_type"] = type(exc).__name__
            if isinstance(exc, ModelitoProviderError):
                status = exc.http_status
                if type(status) is int and 100 <= status <= 599:
                    report["http_status"] = status
        else:
            report["result"] = "passed"
        finally:
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            handle.write(json.dumps(report, indent=2) + "\n")
    print(f"OpenAI Responses acceptance: {report['result']}; evidence: {path}")
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
