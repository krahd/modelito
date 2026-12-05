"""Read-only protocol probes; all HTTP traffic uses disposable loopback fixtures."""
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from modelito import Client, ChatOptions
import modelito._http_deadline as deadline_transport
from modelito.ollama import OllamaProvider

# Avoid ambient proxy delivery in test fixtures only.
deadline_transport._PROXIES = {}


def completion():
    return {
        'model': 'qwen3:latest', 'done': True, 'done_reason': 'stop',
        'message': {'role': 'assistant', 'content': 'M'},
    }


@contextmanager
def wire(mode):
    requests = []
    body = (json.dumps(completion()) + '\n').encode()
    if mode == 'trailing-provider-error':
        body += b'{"error":"unexpected trailing provider error"}\n'

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_):
            pass

        def do_POST(self):
            received = self.rfile.read(int(self.headers['Content-Length']))
            requests.append(json.loads(received))
            self.send_response(200)
            self.send_header('Content-Type', 'application/x-ndjson')
            self.send_header('Connection', 'close')
            if mode == 'short-content-length':
                self.send_header('Content-Length', str(len(body) + 100))
            elif mode in ('missing-chunked-terminator', 'valid-chunked'):
                self.send_header('Transfer-Encoding', 'chunked')
            else:
                self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if mode in ('missing-chunked-terminator', 'valid-chunked'):
                self.wfile.write(('%x\r\n' % len(body)).encode() + body + b'\r\n')
                if mode == 'valid-chunked':
                    self.wfile.write(b'0\r\n\r\n')
            else:
                self.wfile.write(body)
            self.wfile.flush()
            self.close_connection = True

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
    thread.start()
    try:
        yield server.server_port, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


def main():
    for mode in ('valid-length', 'valid-chunked', 'short-content-length',
                 'missing-chunked-terminator', 'trailing-provider-error'):
        for streaming in (False, True):
            with wire(mode) as (port, requests):
                client = Client('ollama', model='qwen3', host='http://127.0.0.1', port=port, timeout=2)
                try:
                    if streaming:
                        with client.stream_events(['fixture']) as events:
                            observed = list(events)
                        result = events.response
                        outcome = {'events': [e.kind for e in observed], 'status': result.status, 'text': result.text}
                    else:
                        result = client.chat(['fixture'], options=ChatOptions())
                        outcome = {'status': result.status, 'text': result.text}
                except Exception as error:
                    outcome = {'exception': type(error).__name__, 'message': str(error)}
                print(json.dumps({'case': mode, 'streaming': streaming, 'attempts': len(requests), 'observed': outcome}))

    provider = OllamaProvider(model='qwen3')
    for value in (None, False, 0, '', {}):
        native = completion()
        native['message']['images'] = value
        result = provider._typed_native_response(native, ChatOptions(), {}, endpoint='/api/chat', requested_model='qwen3')
        print(json.dumps({'case': 'malformed-images', 'images': value, 'status': result.status, 'text': result.text}))


if __name__ == '__main__':
    main()
