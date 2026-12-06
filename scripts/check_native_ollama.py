"""Opt-in acceptance of an existing local Ollama and its installed model.

No installation, download, process control, deletion or hosted call is performed.
The report records observations without retaining generated text or raw frames.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import math
from pathlib import Path
import platform
import sys
import time
from urllib.parse import urlsplit

import modelito
from modelito import ChatOptions, Client
from modelito._http_deadline import _direct_origin
from modelito.messages import AnswerDelta, ChatFinished, Message, ReasoningDelta
from modelito.ollama import OllamaProvider
from modelito.resources import probe_local_resources
from modelito.runtime import RuntimeManager, _canonical_model


class AcceptanceFailure(RuntimeError):
    """A fixed diagnostic code; provider content is never placed in the report."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise AcceptanceFailure(code)


def local_endpoint(value: str) -> str:
    """Require a literal loopback origin; no resolver, proxy path or credentials."""
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        valid = (
            parsed.scheme == "http" and host is not None
            and ipaddress.ip_address(host).is_loopback
            and "%" not in host and parsed.port is not None
            and 1 <= parsed.port <= 65535
            and not parsed.username and not parsed.password
            and not parsed.path and not parsed.query and not parsed.fragment
            and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
            and "?" not in value and "#" not in value and "@" not in value
        )
    except ValueError:
        valid = False
    if not valid:
        raise argparse.ArgumentTypeError("Use an HTTP numeric loopback origin with an explicit port")
    return value


def positive_seconds(value: str) -> float:
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError("timeout must be finite and positive")
    return result


def positive_tokens(value: str) -> int:
    result = int(value)
    if not 1 <= result <= 8192:
        raise argparse.ArgumentTypeError("num-predict must be between 1 and 8192")
    return result


def source_digest() -> str:
    """Bind evidence to the actually imported Python source, independently of version."""
    root = Path(modelito.__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def check_response(response, *, generate: bool, streamed: bool, requested_model: str) -> dict:
    raw = response.raw if streamed else [response.raw]
    require(isinstance(raw, list) and bool(raw), "native_frames_missing")
    require(all(isinstance(frame, dict) for frame in raw), "native_frames_invalid")
    require(raw[-1].get("done") is True, "native_terminal_missing")
    require(sum(frame.get("done") is True for frame in raw) == 1, "native_terminal_count")
    carriers = [frame if generate else frame.get("message", {}) for frame in raw]
    answer_key = "response" if generate else "content"
    answer = "".join(carrier.get(answer_key, "") for carrier in carriers)
    reasoning = "".join(carrier.get("thinking", "") for carrier in carriers)
    require(response.text == answer, "answer_fidelity")
    require((response.reasoning_text or "") == reasoning, "reasoning_fidelity")
    require(all(part.kind == "trace" for part in response.reasoning_parts), "reasoning_classification")
    require(response.requested_model == requested_model, "requested_model_fidelity")
    require(response.model == raw[-1].get("model"), "reported_model_fidelity")
    require(response.tokens_in == raw[-1].get("prompt_eval_count"), "input_usage_fidelity")
    require(response.tokens_out == raw[-1].get("eval_count"), "output_usage_fidelity")
    require(response.status == "completed" and bool(response.text.strip()), "usable_answer_missing")
    require(response.finish_reason == "stop", "completion_reason")
    return {
        "status": response.status,
        "finish_reason": response.finish_reason,
        "reported_model": response.model,
        "api_family": response.api_family,
        "adapter_version": response.adapter_version,
        "answer_characters": len(answer),
        "reasoning_characters": len(reasoning),
        "reasoning_observed": bool(reasoning),
        "tokens_in": response.tokens_in,
        "tokens_out": response.tokens_out,
        "native_frame_count": len(raw),
    }


def run_acceptance(args, report: dict) -> None:
    require(args.allow_inference, "explicit_inference_permission_required")
    if args.model_store is not None:
        require(args.model_store.is_absolute() and args.model_store.is_dir(), "model_store_path_invalid")
    runtime = RuntimeManager(endpoint=args.endpoint, application_id="modelito-native-acceptance")
    observed = runtime.inspect(model=args.model, timeout=args.timeout)
    require(observed.failure is None, "runtime_inspection_failed")
    require(observed.verified_runtime is True and observed.model_present is True, "installed_model_unverified")
    installed = observed.installed_model
    require(installed is not None, "installed_model_missing")
    require(installed.remote_model is None and installed.remote_host is None, "remote_model_rejected")
    report["runtime"] = {"version": observed.version, "model": asdict(installed)}
    if args.expected_digest:
        require(installed.digest == args.expected_digest, "model_digest_changed")
    prepared = runtime.prepare(args.model, timeout=args.timeout)
    require(
        prepared.installed_model == installed and prepared.version == observed.version,
        "inventory_changed_during_prepare",
    )
    report["preparation"] = "verified"

    def verify_same_inventory(code: str) -> None:
        current = runtime.inspect(model=args.model, timeout=args.timeout)
        require(
            current.failure is None and current.verified_runtime is True
            and current.version == observed.version and current.model_present is True
            and current.installed_model == installed,
            code,
        )

    # A successful warm-up is not proof of running inventory. Observe the
    # selected entry separately, without changing another model or its state.
    running = [
        entry for entry in runtime.list_running_models(timeout=args.timeout)
        if _canonical_model(entry.name) == _canonical_model(installed.name)
    ]
    require(len(running) == 1, "prepared_model_not_uniquely_running")
    loaded = running[0]
    require(loaded.remote_model is None and loaded.remote_host is None, "running_remote_model")
    require(installed.digest is None or loaded.digest == installed.digest, "running_digest_changed")
    report["running_inventory_after_prepare"] = {
        "model": asdict(loaded),
        "digest_match": True if installed.digest is not None else None,
    }
    verify_same_inventory("typed_inventory_changed")
    client = Client("ollama", model=args.model, host=args.endpoint, timeout=args.timeout)
    options = ChatOptions(capture_reasoning=True, capture_raw=True)
    messages = [
        Message(role="system", content="Follow the user's instruction."),
        Message(role="user", content="Reply with exactly the word OK."),
    ]
    settings = {"num_predict": args.num_predict, "temperature": 0}
    cases = report["inference"] = {}
    for generate in (False, True):
        history = [] if generate else messages
        selected = {**settings, **({"prompt": messages[-1].content} if generate else {})}
        route = "generate" if generate else "chat"
        response = client.chat(history, selected, options=options)
        cases[route + "_sync"] = check_response(
            response, generate=generate, streamed=False, requested_model=args.model,
        )
        verify_same_inventory("typed_inventory_changed")
        with client.stream_events(history, selected, options=options) as stream:
            events = list(stream)
            require(bool(events) and isinstance(events[-1], ChatFinished), "stream_terminal_missing")
            require(sum(isinstance(event, ChatFinished) for event in events) == 1, "stream_terminal_count")
            response = events[-1].response
            require(stream.response is response and stream.closed, "stream_completion_unverified")
            require("".join(event.text for event in events if isinstance(event, AnswerDelta)) == response.text,
                    "answer_delta_fidelity")
            require("".join(event.text for event in events if isinstance(event, ReasoningDelta)) == (response.reasoning_text or ""),
                    "reasoning_delta_fidelity")
        cases[route + "_stream"] = check_response(
            response, generate=generate, streamed=True, requested_model=args.model,
        )
        verify_same_inventory("typed_inventory_changed")
    # Closure after a real provisional event exercises the native client path.
    # It does not establish cancellation of server-side generation.
    with client.stream_events(messages, settings, options=options) as stream:
        first = next(stream)
        require(isinstance(first, (AnswerDelta, ReasoningDelta)), "no_provisional_event_for_close")
        started = time.monotonic()
        stream.close()
        elapsed = time.monotonic() - started
        require(stream.closed and stream.response is None and list(stream) == [], "close_published_completion")
        require(elapsed < 2, "client_close_exceeded_budget")
        report["client_close"] = {
            "elapsed_seconds": round(elapsed, 6),
            "verified_result_published": False,
            "server_cancellation": stream.server_cancellation,
        }
    verify_same_inventory("typed_inventory_changed")
    if args.check_legacy:
        # Preserve the legacy live smoke without allowing a different endpoint
        # or a model alias to bypass the strict acceptance preflight.
        legacy = OllamaProvider(host=args.endpoint, model=args.model,
                                timeout=args.timeout, strict=True)
        answer = legacy.summarize(messages, settings)
        require(isinstance(answer, str) and bool(answer.strip()), "legacy_answer_missing")
        verify_same_inventory("legacy_inventory_changed")
        parts = list(legacy.stream(messages, settings))
        require(bool(parts) and all(isinstance(part, str) for part in parts)
                and bool("".join(parts).strip()), "legacy_stream_missing")
        verify_same_inventory("legacy_inventory_changed")
        report["legacy"] = {"sync_answer_observed": True, "stream_answer_observed": True}

    resources = probe_local_resources(model_store=args.model_store)
    # A caller-supplied path is an attestation, not proof of the server's store.
    report["resources"] = asdict(resources)
    report["model_store_basis"] = "caller_supplied_unverified" if args.model_store else "not_supplied"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, type=local_endpoint)
    parser.add_argument("--model", required=True)
    parser.add_argument("--expected-digest")
    parser.add_argument("--allow-inference", action="store_true")
    parser.add_argument("--check-legacy", action="store_true",
                        help="Also verify the legacy strict sync and stream paths at this exact target")
    parser.add_argument("--timeout", type=positive_seconds, default=120.0)
    parser.add_argument("--num-predict", type=positive_tokens, default=256)
    parser.add_argument("--model-store", type=Path)
    parser.add_argument("--output-json", required=True, type=Path)
    args = parser.parse_args(argv)
    report = {
        "schema_version": 1,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "scope": "existing-local-runtime-typed-inference-and-preparation",
        "result": "failed",
        "platform": {"system": platform.system(), "architecture": platform.machine(), "python": platform.python_version()},
        "modelito_version": modelito.__version__,
        "modelito_source_sha256": source_digest(),
        "endpoint": args.endpoint,
        "requested_model": args.model,
        "not_verified": [
            "installer_or_update", "download", "process_launch_or_shutdown", "native_GUI",
            "serving_model_store_identity", "server_side_cancellation", "hosted_provider",
        ],
    }
    # Reserve a writable, new evidence file before contacting the runtime.
    # Never replace an earlier acceptance record or run without report access.
    with args.output_json.open("x", encoding="utf-8") as output:
        try:
            with _direct_origin(args.endpoint):
                run_acceptance(args, report)
        except AcceptanceFailure as exc:
            report["failure_code"] = str(exc)
        except Exception as exc:
            # Never serialize exception messages/tracebacks containing provider text.
            report["failure_code"] = "operation_failed"
            report["exception_type"] = type(exc).__name__
        else:
            report["result"] = "passed"
        finally:
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            output.write(json.dumps(report, indent=2) + "\n")
    print(f"Native Ollama acceptance: {report['result']}; report: {args.output_json}")
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
