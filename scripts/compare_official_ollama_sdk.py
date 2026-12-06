"""Compare Modelito and the official Ollama SDK against one real HTTP peer.

No model, service, credentials or external endpoint. Run only in the isolated
comparison environment. SDK observations are evidence, not compatibility gates.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import distribution, version
import json
import os
from pathlib import Path
import sys
import threading

from modelito import ChatOptions, Client, Message, ChatFinished
from modelito.exceptions import ModelitoConfigurationError, ModelitoBadResponseError, ModelitoProviderError
import ollama

MODEL = "qwen3:latest"
MESSAGES = [
    {"role": "system", "content": " preserve  \n"},
    {"role": "user", "content": "¿Primero?"},
    {"role": "assistant", "content": "Previous answer"},
    {"role": "user", "content": " next\n"},
]
SETTINGS = {"temperature": 0.25, "num_ctx": 2048, "num_predict": 8}
CAPTURE = ChatOptions(capture_reasoning=True, capture_raw=True)


def frames(route, scenario, streaming):
    answer_key = "response" if route == "generate" else "content"

    def frame(answer, thinking, done, **extra):
        row = {"model": MODEL, "done": done, **extra}
        carrier = {answer_key: answer, "thinking": thinking}
        if route == "generate":
            row.update(carrier)
        else:
            row["message"] = {"role": "assistant", **carrier}
        return row

    terminal = frame(" M\n" if not streaming else "\n", "考慮" if not streaming else "慮",
                     True, done_reason="length" if scenario == "length" else "stop",
                     prompt_eval_count=7, eval_count=11)
    initial = frame(" M", "考", False)
    if scenario == "missing_terminal":
        return [initial]
    if scenario == "wrong_model":
        terminal["model"] = "other:latest"
    if scenario == "coerced_done":
        terminal["done"] = 1
    result = [initial, terminal] if streaming else [terminal]
    if scenario == "trailing_error":
        result.append({"error": "fixture provider error"})
    return result


@contextmanager
def peer(route, scenario, streaming):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "body": body})
            if scenario == "http_error":
                payload = b'{"error":"fixture unavailable"}'
                status = 503
            else:
                rows = frames(route, scenario, streaming)
                payload = ("\n".join(json.dumps(row) for row in rows) + "\n").encode() if streaming else json.dumps(rows[0]).encode()
                status = 200
            self.send_response(status)
            self.send_header("Content-Type", "application/x-ndjson" if streaming else "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)


def modelito_call(endpoint, route, scenario, streaming):
    client = Client("ollama", model=MODEL, host=endpoint, timeout=3)
    history = [Message(**m) for m in MESSAGES] if route == "chat" else []
    settings = {**SETTINGS}
    if route == "generate":
        settings["prompt"] = MESSAGES[-1]["content"]
    if scenario == "invalid_setting":
        settings["num_ctx"] = "2048"
    if streaming:
        with client.stream_events(history, settings, options=CAPTURE) as stream:
            events = list(stream)
        assert len([e for e in events if isinstance(e, ChatFinished)]) == 1
        response = events[-1].response
    else:
        response = client.chat(history, settings, options=CAPTURE)
    return {"answer": response.text, "reasoning": response.reasoning_text,
            "reasoning_kind": [part.kind for part in response.reasoning_parts],
            "terminal": response.finish_reason, "status": response.status,
            "model": response.model, "tokens_in": response.tokens_in, "tokens_out": response.tokens_out}


def sdk_call(endpoint, route, scenario, streaming):
    client = ollama.Client(host=endpoint, timeout=3, trust_env=False, follow_redirects=False)
    options = dict(SETTINGS)
    if scenario == "invalid_setting":
        options["num_ctx"] = "2048"
    kwargs = {"model": MODEL, "options": options, "stream": streaming}
    if route == "generate":
        value = client.generate(prompt=MESSAGES[-1]["content"], **kwargs)
    else:
        value = client.chat(messages=MESSAGES, **kwargs)
    rows = list(value) if streaming else [value]
    carriers = rows if route == "generate" else [row.message for row in rows]
    key = "response" if route == "generate" else "content"
    return {"answer": "".join(getattr(c, key, None) or "" for c in carriers),
            "reasoning": "".join(getattr(c, "thinking", None) or "" for c in carriers),
            "terminal": rows[-1].done_reason, "done": rows[-1].done,
            "model": rows[-1].model, "tokens_in": rows[-1].prompt_eval_count,
            "tokens_out": rows[-1].eval_count}


def observe(call, route, scenario, streaming):
    with peer(route, scenario, streaming) as (endpoint, requests):
        try:
            result = {"returned": call(endpoint, route, scenario, streaming)}
        except Exception as exc:
            result = {"exception": type(exc).__name__}
        result["requests"] = requests
        return result


def main():
    assert version("ollama") == "0.6.5"
    assert not os.environ.get("OLLAMA_API_KEY"), "Run without provider credentials"
    results = []
    for route in ("chat", "generate"):
        for streaming in (False, True):
            scenarios = ["valid", "length", "wrong_model", "coerced_done", "invalid_setting", "http_error", "missing_terminal"]
            if streaming:
                scenarios.append("trailing_error")
            for scenario in scenarios:
                native = observe(modelito_call, route, scenario, streaming)
                sdk = observe(sdk_call, route, scenario, streaming)
                results.append({"route": route, "streaming": streaming, "scenario": scenario,
                                "modelito": native, "official_sdk": sdk})
    report = {"scope": "synthetic real-loopback protocol comparison, not native acceptance",
              "modelito_version": version("modelito"), "sdk_version": version("ollama"),
              "sdk_requires": distribution("ollama").requires, "cases": results}
    # Preserve observations even when a Modelito acceptance invariant fails.
    output = Path(sys.argv[1])
    with output.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    for row in results:
        scenario, route = row["scenario"], row["route"]
        native, sdk = row["modelito"], row["official_sdk"]
        expected_count = 0 if scenario == "invalid_setting" else 1
        assert len(native["requests"]) == expected_count, row
        if scenario in ("valid", "length"):
            result = native["returned"]
            assert result["answer"] == " M\n" and result["reasoning"] == "考慮", row
            assert set(result["reasoning_kind"]) == {"trace"}, row
            assert result["status"] == ("completed" if scenario == "valid" else "incomplete"), row
            assert (result["tokens_in"], result["tokens_out"]) == (7, 11), row
            payload = native["requests"][0]["body"]
            assert payload["model"] == MODEL and payload["options"] == SETTINGS, row
            assert payload["stream"] == row["streaming"], row
            assert native["requests"][0]["path"] == f"/api/{route}", row
            assert payload["messages"] == MESSAGES if route == "chat" else payload["prompt"] == MESSAGES[-1]["content"], row
            # Require that the comparison actually ran a functional SDK on controls.
            assert len(sdk["requests"]) == 1 and "returned" in sdk, row
            assert sdk["returned"]["answer"] == " M\n" and sdk["returned"]["reasoning"] == "考慮", row
        else:
            assert "exception" in native, row
            if scenario == "invalid_setting":
                assert native["exception"] == ModelitoConfigurationError.__name__, row
            elif scenario in ("wrong_model", "coerced_done", "missing_terminal"):
                assert native["exception"] == ModelitoBadResponseError.__name__, row
            elif scenario == "trailing_error":
                assert native["exception"] == ModelitoProviderError.__name__, row
    print(f"Modelito contract controls passed; {len(results)} paired observations recorded.")


if __name__ == "__main__":
    main()
