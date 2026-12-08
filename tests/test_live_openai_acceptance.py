"""No live calls: gate and provenance regressions for the hosted acceptance runner."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "openai_live_acceptance", ROOT / "scripts/check_live_openai_responses.py",
)
assert SPEC and SPEC.loader
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)

MODEL = "fixture-2026-12-07"


def response(*, status="completed", model=MODEL, answer="private-answer",
             summary="private-summary", tokens_in=5, tokens_out=10):
    raw = {
        "object": "response", "model": model, "status": status,
        "id": "private-response-id",
        "output": [
            {"type": "reasoning", "id": "private-reasoning", "summary": [
                {"type": "summary_text", "text": summary},
            ]},
            {"type": "message", "id": "private-message", "role": "assistant",
             "phase": "final_answer", "status": "completed",
             "content": [{"type": "output_text", "text": answer}]},
        ],
        "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out},
    }
    return SimpleNamespace(
        raw=raw, status=status, requested_model=MODEL, model=model, provider="openai",
        api_family="responses", text=answer, reasoning_text=summary,
        reasoning_status="available",
        reasoning_parts=(SimpleNamespace(kind="summary"),),
        tokens_in=tokens_in, tokens_out=tokens_out,
        adapter_version="responses-output-v1",
    )


def args(report):
    return ["--model", MODEL, "--allow-paid", "--report-json", str(report)]


def fixture_client(monkeypatch, native_response=None, *, exception=None):
    calls = []

    class Client:
        def __init__(self, provider, **kwargs):
            calls.append(("construct", provider, kwargs))
        def chat(self, messages, settings, *, options):
            calls.append(("chat", messages, settings, options))
            if exception is not None:
                raise exception
            return native_response if native_response is not None else response()

    monkeypatch.setattr(runner, "Client", Client)
    return calls


def test_explicit_paid_consent_before_any_constructor(monkeypatch, tmp_path):
    calls = fixture_client(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-private-sentinel")
    report = tmp_path / "not-created.json"
    with pytest.raises(SystemExit):
        runner.main(["--model", MODEL, "--report-json", str(report)])
    assert calls == [] and not report.exists()


def test_no_ambient_credential_fallback(monkeypatch, tmp_path):
    calls = fixture_client(monkeypatch)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "private-fallback")
    report = tmp_path / "not-created.json"
    with pytest.raises(SystemExit):
        runner.main(args(report))
    assert calls == [] and not report.exists()


@pytest.mark.parametrize("model", ["", " other", "other ", "other\nmodel", "a/@host", "a"])
def test_invalid_model_refused_before_network(model):
    with pytest.raises(runner.argparse.ArgumentTypeError):
        runner.selected_model(model)


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "121", "abc"])
def test_invalid_timeout(value):
    with pytest.raises(runner.argparse.ArgumentTypeError):
        runner.finite_timeout(value)


@pytest.mark.parametrize("value", ["0", "31", "257", "-1", "1.2", "abc"])
def test_invalid_budget(value):
    with pytest.raises(runner.argparse.ArgumentTypeError):
        runner.bounded_tokens(value)


def test_exact_single_request_redacts_all_content(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-private-sentinel")
    calls = fixture_client(monkeypatch)
    report_path = tmp_path / "report.json"
    assert runner.main(args(report_path)) == 0
    report_text = report_path.read_text()
    report = json.loads(report_text)
    assert report["result"] == "passed"
    assert report["observations"]["answer_characters"] == len("private-answer")
    assert report["observations"]["exposed_reasoning_characters"] == len("private-summary")
    assert report["observations"]["reasoning_status"] == "available"
    assert report["observations"]["tokens_out"] == 10
    assert len(report["modelito_source_sha256"]) == 64
    for private in ("sk-private-sentinel", "private-answer", "private-summary",
                    "private-response-id", "private-message", "private-reasoning"):
        assert private not in report_text
    assert len(calls) == 2
    assert calls[0] == ("construct", "openai-responses", {
        "model": MODEL, "api_key": "sk-private-sentinel", "timeout": 30.0,
    })
    assert calls[1][2] == {"max_output_tokens": 256}
    assert calls[1][3].capture_raw and calls[1][3].capture_reasoning


@pytest.mark.parametrize("kind,expected", [
    ("native_incomplete", "native_not_completed"),
    ("typed_incomplete", "typed_not_completed"),
    ("model_changed", "native_model_changed"),
    ("answer_mismatch", "answer_channel_mismatch"),
    ("reasoning_mismatch", "reasoning_channel_mismatch"),
    ("usage_mismatch", "input_usage_mismatch"),
])
def test_live_contract_failures_are_not_success(monkeypatch, tmp_path, kind, expected):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-private-sentinel")
    item = response()
    if kind == "native_incomplete":
        item.raw["status"] = "incomplete"
    elif kind == "typed_incomplete":
        item.status = "incomplete"
    elif kind == "model_changed":
        item.raw["model"] = "other-2026-12-07"
    elif kind == "answer_mismatch":
        item.text = "fabricated"
    elif kind == "reasoning_mismatch":
        item.reasoning_text = "fabricated"
    else:
        item.tokens_in = 6
    calls = fixture_client(monkeypatch, item)
    report_path = tmp_path / "report.json"
    assert runner.main(args(report_path)) == 1
    report_text = report_path.read_text()
    report = json.loads(report_text)
    assert report["failure_code"] == expected and report["result"] == "failed"
    assert len(calls) == 2
    assert "private-" not in report_text


def test_provider_exception_is_redacted(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-private-sentinel")
    fixture_client(monkeypatch, exception=RuntimeError("private-credential-and-answer"))
    report_path = tmp_path / "report.json"
    assert runner.main(args(report_path)) == 1
    report_text = report_path.read_text()
    assert "private-credential-and-answer" not in report_text
    assert json.loads(report_text)["failure_code"] == "operation_failed"


@pytest.mark.parametrize("status,expected", [
    (400, 400), (401, 401), (402, 402), (403, 403), (404, 404),
    (429, 429), (500, 500), (None, None), (True, None), (99, None),
    (600, None), ("private-credential", None),
])
def test_provider_failure_reports_only_observed_numeric_status(monkeypatch, tmp_path, status, expected):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-private-sentinel")
    error = runner.ModelitoProviderError("private-error-body")
    error.http_status = status
    calls = fixture_client(monkeypatch, exception=error)
    report_path = tmp_path / "report.json"
    assert runner.main(args(report_path)) == 1
    report_text = report_path.read_text()
    report = json.loads(report_text)
    assert report["result"] == "failed" and report["failure_code"] == "operation_failed"
    assert report.get("http_status") == expected
    assert ("http_status" in report) is (expected is not None)
    assert "private-" not in report_text
    assert len(calls) == 2


def test_unrelated_exception_status_is_not_reported(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-private-sentinel")
    error = RuntimeError("private-error-body")
    error.http_status = 401
    calls = fixture_client(monkeypatch, exception=error)
    report_path = tmp_path / "report.json"
    assert runner.main(args(report_path)) == 1
    assert "http_status" not in json.loads(report_path.read_text())
    assert len(calls) == 2


def test_existing_report_is_not_overwritten_or_retried(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-private-sentinel")
    calls = fixture_client(monkeypatch)
    report_path = tmp_path / "report.json"
    report_path.write_text("previous evidence", encoding="utf-8")
    with pytest.raises(FileExistsError):
        runner.main(args(report_path))
    assert report_path.read_text() == "previous evidence"
    assert calls == []
