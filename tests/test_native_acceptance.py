"""The acceptance runner must distinguish missing evidence from a passing run.

These are runner regressions over a disposable HTTP fixture, not native evidence.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import threading

import pytest


spec = importlib.util.spec_from_file_location(
    "native_acceptance", Path(__file__).parents[1] / "scripts/check_native_ollama.py",
)
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


@pytest.fixture
def peer(monkeypatch):
    monkeypatch.setattr("modelito._http_deadline._PROXIES", {})
    state = {"requests": [], "remote": False, "incomplete": False, "remote_after_posts": None,
             "version_change_after_posts": None, "running": "matching", "redirect_post": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send(self, body):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            state["requests"].append((self.path, None))
            posts = sum(body is not None for _, body in state["requests"])
            if self.path == "/api/version":
                changed = state["version_change_after_posts"]
                value = {"version": "changed" if changed is not None and posts >= changed else "acceptance-fixture"}
            elif self.path == "/api/tags":
                model = {"name": "tiny:latest", "digest": "fixture-digest", "size": 10}
                changed = state["remote_after_posts"]
                if state["remote"] or (changed is not None and posts >= changed):
                    model.update(remote_model="cloud-model", remote_host="https://example.invalid")
                value = {"models": [model]}
            elif self.path == "/api/ps":
                model = {"name": "tiny:latest", "digest": "fixture-digest", "size": 10, "size_vram": 0}
                if state["running"] == "wrong_digest":
                    model["digest"] = "other"
                if state["running"] == "remote":
                    model.update(remote_model="cloud-model", remote_host="https://example.invalid")
                value = {"models": [] if state["running"] == "absent" else [model]}
            else:
                raise AssertionError(self.path)
            self.send(json.dumps(value).encode())

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append((self.path, payload))
            if sum(body is not None for _, body in state["requests"]) == state["redirect_post"]:
                self.send_response(302)
                self.send_header("Location", state["endpoint"] + "/redirected")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            base = {"model": "tiny:latest", "done": True, "done_reason": "length" if state["incomplete"] else "stop"}
            if self.path == "/api/generate" and "prompt" not in payload:
                self.send(json.dumps({**base, "done_reason": "load", "response": ""}).encode())
                return
            # Distinct text makes accidental reasoning/answer concatenation observable.
            carrier = {"content": "answer-private-sentinel", "thinking": "reasoning-private-sentinel"}
            if self.path == "/api/chat":
                body = {**base, "message": {"role": "assistant", **carrier}}
            else:
                assert self.path == "/api/generate"
                body = {**base, "response": carrier["content"], "thinking": carrier["thinking"]}
            body.update(prompt_eval_count=7, eval_count=9)
            self.send(json.dumps(body).encode() + (b"\n" if payload["stream"] else b""))

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    state["endpoint"] = f"http://127.0.0.1:{server.server_port}"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)


def invoke(tmp_path, peer, *extra):
    output = tmp_path / "acceptance.json"
    code = native.main([
        "--endpoint", peer["endpoint"], "--model", "tiny:latest",
        "--output-json", str(output), "--timeout", "1", *extra,
    ])
    return code, json.loads(output.read_text()), output.read_text()


def test_real_transport_runner_checks_both_routes_and_redacts_content(tmp_path, peer):
    code, report, text = invoke(tmp_path, peer, "--allow-inference", "--expected-digest", "fixture-digest")
    assert code == 0 and report["result"] == "passed"
    assert set(report["inference"]) == {"chat_sync", "chat_stream", "generate_sync", "generate_stream"}
    assert all(item["reasoning_observed"] for item in report["inference"].values())
    assert all(item["tokens_out"] == 9 for item in report["inference"].values())
    assert report["client_close"]["server_cancellation"] == "unknown"
    assert report["model_store_basis"] == "not_supplied"
    assert report["running_inventory_after_prepare"]["digest_match"] is True
    assert report["running_inventory_after_prepare"]["model"]["size_vram_bytes"] == 0
    assert "private-sentinel" not in text
    requests = peer["requests"]
    assert [path for path, body in requests if body is not None] == [
        "/api/generate", "/api/chat", "/api/chat", "/api/generate", "/api/generate", "/api/chat",
    ]
    assert len(report["modelito_source_sha256"]) == 64


def test_permission_is_checked_before_any_request(tmp_path, peer):
    code, report, _ = invoke(tmp_path, peer)
    assert code == 1 and report["failure_code"] == "explicit_inference_permission_required"
    assert peer["requests"] == []


@pytest.mark.parametrize("condition,expected", [
    ("remote", "remote_model_rejected"), ("digest", "model_digest_changed"),
])
def test_remote_alias_and_changed_digest_prevent_generation(tmp_path, peer, condition, expected):
    if condition == "remote":
        peer["remote"] = True
    code, report, _ = invoke(tmp_path, peer, "--allow-inference", "--expected-digest", "other")
    assert code == 1 and report["failure_code"] == expected
    assert all(body is None for _, body in peer["requests"])


def test_incomplete_answer_is_not_native_acceptance(tmp_path, peer):
    peer["incomplete"] = True
    code, report, text = invoke(tmp_path, peer, "--allow-inference")
    assert code == 1 and report["failure_code"] == "usable_answer_missing"
    assert "private-sentinel" not in text


def test_unreachable_server_fails_instead_of_skipping(tmp_path, peer):
    # Reserve a non-listening local port for a deterministic refused connection.
    import socket
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        peer["endpoint"] = f"http://127.0.0.1:{reserved.getsockname()[1]}"
        code, report, _ = invoke(tmp_path, peer, "--allow-inference")
    assert code == 1 and report["result"] == "failed"
    assert report["failure_code"] == "runtime_inspection_failed"


@pytest.mark.parametrize("endpoint", [
    "http://example.invalid:11434", "http://localhost:11434", "https://127.0.0.1:11434",
    "http://user@127.0.0.1:11434", "http://127.0.0.1:11434/path", "http://127.0.0.1:11434?",
    "http://127.0.0.1:11434#", "http://127.0.0.1", "http://127.0.0.1:0",
    "http://127.0.0.1:\n11434",
])
def test_nonlocal_or_ambiguous_endpoint_is_rejected(endpoint):
    with pytest.raises(native.argparse.ArgumentTypeError):
        native.local_endpoint(endpoint)


def test_content_bearing_errors_are_not_written(tmp_path, peer, monkeypatch):
    def failure(*_args, **_kwargs):
        raise RuntimeError("private-provider-content")
    monkeypatch.setattr(native, "run_acceptance", failure)
    code, report, text = invoke(tmp_path, peer, "--allow-inference")
    assert code == 1 and report["exception_type"] == "RuntimeError"
    assert "private-provider-content" not in text


def test_legacy_smoke_uses_the_preflighted_endpoint(tmp_path, peer):
    code, report, text = invoke(tmp_path, peer, "--allow-inference", "--check-legacy")
    assert code == 0
    assert report["legacy"] == {"sync_answer_observed": True, "stream_answer_observed": True}
    posts = [(path, body) for path, body in peer["requests"] if body is not None]
    assert len(posts) == 8
    assert [path for path, _ in posts[-2:]] == ["/api/chat", "/api/chat"]
    assert [body["stream"] for _, body in posts[-2:]] == [False, True]
    assert all(body["model"] == "tiny:latest" for _, body in posts[-2:])
    assert "private-sentinel" not in text


@pytest.mark.parametrize("posts,expected", [(1, "typed_inventory_changed"), (2, "typed_inventory_changed"),
                                           (4, "typed_inventory_changed"), (6, "typed_inventory_changed"),
                                           (7, "legacy_inventory_changed"), (8, "legacy_inventory_changed")])
def test_changed_inventory_stops_before_next_generation(tmp_path, peer, posts, expected):
    peer["remote_after_posts"] = posts
    code, report, _ = invoke(tmp_path, peer, "--allow-inference", "--check-legacy")
    assert code == 1 and report["failure_code"] == expected
    assert "legacy" not in report
    assert sum(body is not None for _, body in peer["requests"]) == posts


def test_changed_runtime_version_stops_before_next_generation(tmp_path, peer):
    peer["version_change_after_posts"] = 2
    code, report, _ = invoke(tmp_path, peer, "--allow-inference")
    assert code == 1 and report["failure_code"] == "typed_inventory_changed"
    assert sum(body is not None for _, body in peer["requests"]) == 2


@pytest.mark.parametrize("running,expected", [
    ("absent", "prepared_model_not_uniquely_running"),
    ("wrong_digest", "running_digest_changed"),
    ("remote", "running_remote_model"),
])
def test_warmup_without_matching_running_inventory_fails(tmp_path, peer, running, expected):
    peer["running"] = running
    code, report, _ = invoke(tmp_path, peer, "--allow-inference")
    assert code == 1 and report["failure_code"] == expected
    assert "inference" not in report
    assert sum(body is not None for _, body in peer["requests"]) == 1


@pytest.mark.parametrize("post", [2, 7, 8])
def test_acceptance_never_follows_redirects(tmp_path, peer, post):
    peer["redirect_post"] = post
    code, report, _ = invoke(tmp_path, peer, "--allow-inference", "--check-legacy")
    assert code == 1 and report["result"] == "failed"
    assert all(path != "/redirected" for path, _ in peer["requests"])
    assert sum(body is not None for _, body in peer["requests"]) == post


def test_acceptance_ignores_ambient_proxy(tmp_path, peer, monkeypatch):
    import socket
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        proxy = f"http://127.0.0.1:{reserved.getsockname()[1]}"
        monkeypatch.setattr("modelito._http_deadline._PROXIES", {"http": proxy})
        monkeypatch.setattr("urllib.request.proxy_bypass", lambda _host: False)
        code, report, _ = invoke(tmp_path, peer, "--allow-inference", "--check-legacy")
    assert code == 0 and report["result"] == "passed"
    assert sum(body is not None for _, body in peer["requests"]) == 8


def test_direct_origin_boundary_is_scoped(peer):
    from modelito._http_deadline import _DIRECT_ORIGIN, _direct_origin, urlopen
    assert _DIRECT_ORIGIN.get() is None
    with _direct_origin(peer["endpoint"]):
        with pytest.raises(ValueError, match="outside the accepted direct origin"):
            with urlopen("http://127.0.0.1:1/api/version"):
                pytest.fail("unexpected request")
    assert _DIRECT_ORIGIN.get() is None
