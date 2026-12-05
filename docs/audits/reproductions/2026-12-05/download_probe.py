"""Disposable loopback-only demonstration of native-pull framing acceptance.

Run with PYTHONPATH pointing at exact audited Modelito checkout. No installer,
external network, real runtime, model weights, or production state is accessed.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

import modelito._http_deadline as deadline_transport
from modelito.runtime import RuntimeManager

# Keep every fixture request on its test-owned loopback server.
deadline_transport._PROXIES = {}


def exercise(kind):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            seen.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = b'{"status":"success"}\n'
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Connection", "close")
            if kind == "short_content_length":
                self.send_header("Content-Length", str(len(body) + 100))
                self.end_headers()
                self.wfile.write(body)
            elif kind in ("unterminated_chunked", "valid_chunked"):
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(f"{len(body):x}\r\n".encode() + body + b"\r\n")
                if kind == "valid_chunked":
                    self.wfile.write(b"0\r\n\r\n")
                # The malformed case deliberately omits the final zero chunk.
            else:
                if kind == "trailing_provider_error":
                    body += b'{"error":"pull failed after premature success"}\n'
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            self.wfile.flush()
            self.close_connection = True

        def do_GET(self):
            seen.append(self.path)
            body = json.dumps({"models": [{"name": "audit-tiny:latest", "digest": "existing-digest"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        manager = RuntimeManager(endpoint=f"http://127.0.0.1:{server.server_port}", application_id="audit")
        with manager.download("audit-tiny", timeout=2) as operation:
            try:
                events = list(operation)
                result = {"events": [event.kind for event in events], "state": operation.state,
                          "error": None, "requests": seen}
            except Exception as exc:
                result = {"state": operation.state, "error": getattr(exc, "code", type(exc).__name__),
                          "requests": seen}
        print(json.dumps({"case": kind, **result}))
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)


if __name__ == "__main__":
    for case in ("valid_length", "valid_chunked", "short_content_length",
                 "unterminated_chunked", "trailing_provider_error"):
        exercise(case)
