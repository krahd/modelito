"""Audit a pinned actual Disk Organiser checkout against an explicit SDK source.

Run this file as a script; it validates the checkout and launches a separate
pytest process. No consumer implementation is copied or replaced. The original
seven consumer tests use disposable fixture files; the twenty SDK cases use
synthetic path strings and a test-owned loopback listener. Mutating runtime
helpers are inspected for signature compatibility, never executed.
"""

import argparse
import ast
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import inspect
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET

import pytest

CONSUMER_COMMIT = "3ede65a0f392f3c41bccaa0f543143f1e176b199"
EXPECTED_TEST_COUNT = 27
CONSUMER_FILES = (
    "backend/model_wrappers/modelito.py",
    "backend/model_client.py",
    "backend/app.py",
    "backend/tests/test_modelito_wrapper.py",
    "backend/tests/test_model_client.py",
)
sdk = consumer = ModelClient = None
CONSUMER = None
CONTEXTS = [
    {"path": "/synthetic/a.txt", "root": "/synthetic", "extension_group": "text"}
]
PREFERENCES = {"ollama_model": "tiny", "semantic_root_name": "Organised"}
ACTION = {
    "action_type": "move",
    "source": "/synthetic/a.txt",
    "destination": "/synthetic/Organised/a.txt",
    "reason": "fixture",
    "confidence": 0.8,
    "group": "Semantic groups",
}
DUPLICATES = [{"files": ["/synthetic/a.txt", "/synthetic/b.txt"]}]


@pytest.fixture(scope="module", autouse=True)
def actual_consumer(record_testsuite_property):
    """Load the actual package/functions only in the checked audit subprocess."""
    global sdk, consumer, ModelClient, CONSUMER
    if os.getenv("MODELITO_DISK_AUDIT_CHILD") != "1":
        pytest.fail("Run this file through its explicit command-line entry point")
    CONSUMER = Path(os.environ["MODELITO_DISK_AUDIT_CHECKOUT"]).resolve()
    sdk_root = Path(os.environ["MODELITO_DISK_AUDIT_SDK_ROOT"]).resolve()
    sdk = importlib.import_module("modelito")
    assert Path(sdk.__file__).resolve().is_relative_to(sdk_root)
    assert sdk.__version__ == os.environ["MODELITO_DISK_AUDIT_SDK_VERSION"]
    consumer = importlib.import_module("backend.model_wrappers.modelito")
    client_module = importlib.import_module("backend.model_client")
    assert Path(consumer.__file__).resolve() == CONSUMER / CONSUMER_FILES[0]
    assert Path(client_module.__file__).resolve() == CONSUMER / CONSUMER_FILES[1]
    ModelClient = client_module.ModelClient
    record_testsuite_property("sdk_version", sdk.__version__)
    record_testsuite_property("sdk_source", str(Path(sdk.__file__).resolve()))
    record_testsuite_property("consumer_commit", CONSUMER_COMMIT)
    record_testsuite_property("python_version", platform.python_version())


@pytest.fixture
def peer(monkeypatch):
    for name in (
        "MODELITO_SIMULATE",
        "MODELITO_URL",
        "MODELITO_API_KEY",
        "MODEL_PROVIDER",
        "MODELITO_PROVIDER",
        "MODELITO_MODEL",
        "OLLAMA_MODEL",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MODELITO_MODEL", "tiny")
    try:
        transport = importlib.import_module("modelito._http_deadline")
    except ImportError:
        pass
    else:
        monkeypatch.setattr(transport, "_PROXIES", {})
    state = {
        "text": json.dumps([ACTION]),
        "requests": [],
        "native": None,
        "disconnect": False,
        "http_status": 200,
        "http_fallback": {"suggestions": []},
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            state["requests"].append(("GET", self.path, None))
            self.respond({"models": [{"name": "tiny:latest"}], "version": "fixture-1"})

        def do_POST(self):
            data = json.loads(
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
            )
            state["requests"].append(("POST", self.path, data))
            if self.path == "/secondary-suggestions":
                self.respond(state["http_fallback"])
                return
            if state["disconnect"]:
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True
                return
            native = state["native"]
            if native is None:
                native = {
                    "model": "tiny",
                    "done": True,
                    "done_reason": "stop",
                    "message": {"role": "assistant", "content": state["text"]},
                }
            self.respond(native, state["http_status"])

        def respond(self, value, status=200):
            data = json.dumps(value).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}
    )
    worker.start()
    state["endpoint"] = f"http://127.0.0.1:{server.server_port}"
    original = socket.getaddrinfo
    violations = []

    def reject_endpoint():
        violations.append("Unexpected network endpoint")
        raise AssertionError(violations[-1])

    def endpoint(host, port):
        if host not in ("127.0.0.1", "localhost", "::1") or str(port) not in (
            "11434",
            str(server.server_port),
        ):
            reject_endpoint()
        return "127.0.0.1", server.server_port

    def checked_address(address):
        if not isinstance(address, tuple) or len(address) not in (2, 4):
            reject_endpoint()
        return endpoint(address[0], address[1])

    def resolve(host, port, *args, **kwargs):
        return original(*endpoint(host, port), *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex
    monkeypatch.setattr(
        socket.socket,
        "connect",
        lambda sock, address: connect(sock, checked_address(address)),
    )
    monkeypatch.setattr(
        socket.socket,
        "connect_ex",
        lambda sock, address: connect_ex(sock, checked_address(address)),
    )
    which = shutil.which
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name, *a, **kw: None if name == "ollama" else which(name, *a, **kw),
    )

    def no_process(*_args, **_kwargs):
        violations.append("Unexpected native process request")
        raise AssertionError(violations[-1])

    monkeypatch.setattr(subprocess, "run", no_process)
    monkeypatch.setattr(subprocess, "Popen", no_process)
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        worker.join(1)
        assert not worker.is_alive()
        assert not violations


def post_requests(peer):
    return [call for call in peer["requests"] if call[0] == "POST"]


@pytest.mark.parametrize("surface", ["wrapper", "explicit_client"])
@pytest.mark.parametrize("shape", ["list", "fenced", "actions", "suggestions"])
def test_actual_planning_and_refinement_accept_supported_json(peer, surface, shape):
    encoded = json.dumps([ACTION])
    peer["text"] = {
        "list": encoded,
        "fenced": "```json\n" + encoded + "\n```",
        "actions": json.dumps({"actions": [ACTION]}),
        "suggestions": json.dumps({"suggestions": [ACTION]}),
    }[shape]
    target = (
        consumer
        if surface == "wrapper"
        else ModelClient("backend.model_wrappers.modelito")
    )
    assert target.analyse_drive(CONTEXTS, preferences=PREFERENCES) == [ACTION]
    history = [{"role": "user", "content": "á不動"}]
    assert target.refine_actions(
        "keep paths á不動", [ACTION], CONTEXTS, preferences=PREFERENCES, history=history
    ) == [ACTION]
    calls = post_requests(peer)
    assert len(calls) == 2
    for _, path, payload in calls:
        assert path == "/api/chat" and payload["model"] == "tiny"
        if sdk.__version__ == "1.4.3":
            assert "stream" not in payload  # Observed pinned wire behaviour.
        else:
            assert payload["stream"] is False
        assert [message["role"] for message in payload["messages"]] == [
            "system",
            "user",
        ]
    assert "keep paths" in calls[-1][2]["messages"][1]["content"]
    assert json.dumps("keep paths á不動") in calls[-1][2]["messages"][1]["content"]
    assert json.dumps(history) in calls[-1][2]["messages"][1]["content"]


@pytest.mark.parametrize("bad", ["not json", "[]", '{"not_actions": 1}'])
def test_parse_failure_and_application_fallback_are_distinct(peer, bad):
    peer["text"] = bad
    with pytest.raises((ValueError, RuntimeError)):
        consumer.analyse_drive(CONTEXTS, preferences=PREFERENCES)
    target = ModelClient("backend.model_wrappers.modelito")
    assert target.analyse_drive(CONTEXTS, preferences=PREFERENCES) == []
    current = [
        dict(ACTION),
        {"action_type": "delete_stale", "source": "/synthetic/stale"},
    ]
    result = target.refine_actions(
        "delete nothing from this proposal", current, CONTEXTS, preferences=PREFERENCES
    )
    assert result == [ACTION]
    assert current[-1]["action_type"] == "delete_stale"
    assert len(post_requests(peer)) == 3


def test_duplicate_planning_and_explicit_secondary_http_fallback(
    peer, monkeypatch, record_property
):
    planned = [
        {
            "keep": "/synthetic/a.txt",
            "moves": [{"from": "/synthetic/b.txt", "to": "/synthetic/planned/b.txt"}],
        }
    ]
    peer["text"] = json.dumps(planned)
    assert consumer.suggest_organise(DUPLICATES) == [
        {**planned[0], "provider": "modelito"}
    ]
    peer["text"] = "not json"
    fallback = consumer.suggest_organise(DUPLICATES)
    assert fallback[0]["provider"] == "modelito_fallback"
    assert fallback[0]["moves"][0]["to"] == os.path.join(
        "/synthetic", "Modelito_Duplicates", "b.txt"
    )
    monkeypatch.setenv("MODELITO_URL", peer["endpoint"] + "/secondary-suggestions")
    peer["http_fallback"] = {"suggestions": planned}
    try:
        importlib.import_module("requests")
    except ImportError:
        available = False
    else:
        available = True
    assert consumer.suggest_organise(DUPLICATES) == (planned if available else fallback)
    record_property(
        "secondary_http_fallback",
        "loopback_verified" if available else "requests_unavailable_heuristic_verified",
    )
    paths = [
        "/api/chat",
        "/api/chat",
        "/api/chat",
    ]
    assert [path for _, path, _ in post_requests(peer)] == (
        paths + ["/secondary-suggestions"] if available else paths
    )


def test_default_dispatch_resolves_sdk_package_and_uses_heuristics(peer):
    target = ModelClient()
    assert target.provider_name == "modelito" and target._external is sdk
    assert not hasattr(target._external, "analyse_drive")
    assert target.analyse_drive(CONTEXTS, preferences=PREFERENCES) == []
    assert target.refine_actions(
        "keep these", [ACTION], CONTEXTS, preferences=PREFERENCES
    ) == [ACTION]
    assert target.suggest_organise(DUPLICATES)[0]["moves"][0]["to"] == os.path.join(
        "/synthetic", "Duplicates", "b.txt"
    )
    assert peer["requests"] == []


def test_actual_legacy_client_returns_string_and_response(peer):
    client = sdk.Client(provider="ollama", model="tiny")
    messages = [sdk.Message("system", "exact system"), sdk.Message("user", "á不動")]
    assert isinstance(client.summarize(messages), str)
    assert post_requests(peer)[0][2]["messages"] == [
        {"role": "system", "content": "exact system"},
        {"role": "user", "content": "á不動"},
    ]
    value = sdk.Response("text", {"fixture": True})
    assert (value.text, value.raw) == ("text", {"fixture": True})
    if sdk.__version__ == "1.4.3":
        assert not hasattr(client, "chat")
        assert len(post_requests(peer)) == 1
    else:
        response = client.chat(messages)
        assert isinstance(response, sdk.Response) and response.text == json.dumps(
            [ACTION]
        )
        extended = sdk.Response("text", {"fixture": True}, "tiny", "stop", 1, 2)
        assert (
            extended.text,
            extended.raw,
            extended.model,
            extended.finish_reason,
            extended.tokens_in,
            extended.tokens_out,
        ) == ("text", {"fixture": True}, "tiny", "stop", 1, 2)
        assert len(post_requests(peer)) == 2


@pytest.mark.parametrize(
    "failure", ["provider", "http", "connection", "incomplete", "model"]
)
def test_provider_failure_records_actual_version_behaviour(
    peer, record_property, failure
):
    peer["native"] = {"error": "synthetic-provider-failure"}
    if failure == "http":
        peer["http_status"] = 400
    elif failure == "connection":
        peer["disconnect"] = True
    elif failure in ("incomplete", "model"):
        peer["native"] = {
            "model": "wrong" if failure == "model" else "tiny",
            "done": failure != "incomplete",
            "message": {"role": "assistant", "content": json.dumps([ACTION])},
        }
    try:
        result = consumer.analyse_drive(CONTEXTS, preferences=PREFERENCES)
    except Exception as exc:
        outcome = {"type": type(exc).__name__, "returned_actions": None}
    else:
        outcome = {"type": "returned", "returned_actions": result}
    record_property(f"actual_failure_{failure}", json.dumps(outcome))
    if sdk.__version__ == "1.4.3":
        # Recorded baseline behaviour; this is not an acceptance assertion of
        # response provenance or command safety.
        assert outcome["type"] == "returned"
        if failure in ("incomplete", "model"):
            assert outcome["returned_actions"] == [ACTION]
        else:
            assert len(outcome["returned_actions"]) == 1
            assert outcome["returned_actions"][0]["path"] == CONTEXTS[0]["path"]
            assert "action_type" not in outcome["returned_actions"][0]
    else:
        assert outcome["returned_actions"] is None
        assert (
            outcome["type"]
            == {
                "provider": "ModelitoProviderError",
                "http": "ModelitoProviderError",
                "connection": "ModelitoConnectionError",
                "incomplete": "ModelitoBadResponseError",
                "model": "ModelitoBadResponseError",
            }[failure]
        )
        target = ModelClient("backend.model_wrappers.modelito")
        assert target.analyse_drive(CONTEXTS, preferences=PREFERENCES) == []
        assert len(post_requests(peer)) == 2


def test_legacy_administration_exports_accept_actual_consumer_call_shapes():
    shapes = {
        "ollama_installed": ((), {}),
        "server_is_up": (("http://127.0.0.1", 11434), {}),
        "ensure_ollama_running_verbose": (
            (),
            {
                "host": "http://127.0.0.1",
                "port": 11434,
                "auto_start": False,
                "timeout": 1.0,
            },
        ),
        "list_local_models": ((), {}),
        "running_model_names": (("127.0.0.1",), {}),
        "list_model_lifecycle_states": ((), {}),
        "install_ollama": ((), {"allow_install": True, "method": None}),
        "start_ollama": (
            (),
            {"host": "http://127.0.0.1", "port": 11434, "timeout": 10.0},
        ),
        "stop_ollama": ((), {"force": False}),
        "download_model": (("tiny",), {"timeout": 600.0}),
        "serve_model": ((), {"model_name": "tiny", "timeout": 10.0}),
        "delete_model": (("tiny",), {}),
    }
    tree = ast.parse((CONSUMER / "backend/app.py").read_text())
    names = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "sdk"
    }
    assert names == set(shapes)
    for name, (args, kwargs) in shapes.items():
        helper = getattr(sdk, name)
        assert callable(helper)
        inspect.signature(helper).bind(*args, **kwargs)


def _git(checkout, *arguments):
    return subprocess.run(
        ["git", "-C", str(checkout), *arguments],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()


def _checkout_fingerprint(checkout):
    if Path(_git(checkout, "rev-parse", "--show-toplevel")).resolve() != checkout:
        raise ValueError("--consumer-checkout must be the checkout root")
    if _git(checkout, "rev-parse", "HEAD") != CONSUMER_COMMIT:
        raise ValueError(f"The consumer must be checked out at {CONSUMER_COMMIT}")
    if _git(checkout, "status", "--porcelain=v1", "--untracked-files=normal"):
        raise ValueError("The pinned consumer must have no changes or untracked files")
    return {
        name: hashlib.sha256((checkout / name).read_bytes()).hexdigest()
        for name in CONSUMER_FILES
    }


def _sdk_fingerprint(sdk_root):
    digest = hashlib.sha256()
    for source in sorted((sdk_root / "modelito").rglob("*.py")):
        digest.update(source.relative_to(sdk_root).as_posix().encode("utf-8") + b"\0")
        digest.update(source.read_bytes() + b"\0")
    return digest.hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--consumer-checkout", type=Path, required=True)
    parser.add_argument(
        "--sdk-path",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Directory containing the actual modelito package to test",
    )
    parser.add_argument("--expected-sdk-version", required=True)
    parser.add_argument("--output-json", type=Path)
    args = parser.parse_args(argv)
    checkout, sdk_root = args.consumer_checkout.resolve(), args.sdk_path.resolve()
    try:
        before = _checkout_fingerprint(checkout)
        if not (sdk_root / "modelito" / "__init__.py").is_file():
            raise ValueError("--sdk-path must contain modelito/__init__.py")
        sdk_fingerprint = _sdk_fingerprint(sdk_root)
        if args.output_json and args.output_json.resolve().is_relative_to(checkout):
            raise ValueError(
                "The report must be outside the read-only consumer checkout"
            )
        if Path(tempfile.gettempdir()).resolve().is_relative_to(checkout):
            raise ValueError(
                "The temporary directory must be outside the consumer checkout"
            )
        environment = os.environ.copy()
        for key in (
            "MODELITO_SIMULATE",
            "MODELITO_URL",
            "MODELITO_API_KEY",
            "MODEL_PROVIDER",
            "MODELITO_PROVIDER",
            "MODELITO_MODEL",
            "OLLAMA_MODEL",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "PYTEST_ADDOPTS",
            "PYTEST_PLUGINS",
        ):
            environment.pop(key, None)
        environment.update(
            {
                "PYTHONPATH": os.pathsep.join((str(sdk_root), str(checkout))),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                "MODELITO_DISK_AUDIT_CHILD": "1",
                "MODELITO_DISK_AUDIT_CHECKOUT": str(checkout),
                "MODELITO_DISK_AUDIT_SDK_ROOT": str(sdk_root),
                "MODELITO_DISK_AUDIT_SDK_VERSION": args.expected_sdk_version,
            }
        )
        with tempfile.TemporaryDirectory(prefix="modelito-consumer-audit-") as temp:
            report = Path(temp) / "results.xml"
            config = Path(temp) / "pytest.ini"
            config.write_text("[pytest]\n", encoding="utf-8")
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-c",
                str(config),
                "-p",
                "no:cacheprovider",
                "--noconftest",
                "-o",
                "junit_family=xunit1",
                "--basetemp",
                str(Path(temp) / "fixtures"),
                "--junitxml",
                str(report),
                str(Path(__file__).resolve()),
                *(str(checkout / name) for name in CONSUMER_FILES[-2:]),
            ]
            completed = subprocess.run(
                command, cwd=temp, env=environment, check=False, timeout=120
            )
            if _checkout_fingerprint(checkout) != before:
                raise ValueError("The consumer checkout changed during the audit")
            if _sdk_fingerprint(sdk_root) != sdk_fingerprint:
                raise ValueError("The SDK source changed during the audit")
            summary = {
                "consumer_commit": CONSUMER_COMMIT,
                "consumer_files": before,
                "expected_sdk_version": args.expected_sdk_version,
                "sdk_path": str(sdk_root),
                "sdk_source_sha256": sdk_fingerprint,
                "exit_code": completed.returncode,
            }
            if report.is_file():
                root = ET.parse(report).getroot()
                summary["suites"] = [
                    dict(suite.attrib) for suite in root.iter("testsuite")
                ]
                summary["observations"] = [
                    dict(prop.attrib) for prop in root.iter("property")
                ]
            if completed.returncode == 0:
                suites = summary.get("suites", [])
                if sum(int(suite.get("tests", "0")) for suite in suites) != (
                    EXPECTED_TEST_COUNT
                ) or any(
                    int(suite.get(key, "0"))
                    for suite in suites
                    for key in ("errors", "failures", "skipped")
                ):
                    raise ValueError(
                        f"Audit did not complete all {EXPECTED_TEST_COUNT} required cases"
                    )
            if args.output_json:
                args.output_json.write_text(
                    json.dumps(summary, indent=2) + "\n", encoding="utf-8"
                )
            print(json.dumps(summary, indent=2))
            return completed.returncode
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Consumer audit failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
