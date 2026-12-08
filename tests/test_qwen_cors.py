"""Exercise the optional model gateway configuration with real HTTP requests."""

import http.client
import importlib.util
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def test_model_gateway_allows_preflight_and_keeps_real_authentication(monkeypatch):
    origin = "https://lynchjames0315-paper-atlas.static.hf.space"
    monkeypatch.setenv("PAPER_ATLAS_WEB_ORIGINS", origin)
    module_path = Path(__file__).resolve().parents[1] / "research-gateway/atlas_cors.py"
    spec = importlib.util.spec_from_file_location("atlas_cors", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Handler(module.AtlasCorsMixin, BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(401)
            self.end_headers()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:

            def request(method, headers):
                conn = http.client.HTTPConnection(*server.server_address, timeout=3)
                try:
                    conn.request(method, "/v1/chat/completions", headers=headers)
                    response = conn.getresponse()
                    response.read()
                    return response.status, response.headers
                finally:
                    conn.close()

            preflight = {
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            }
            status, headers = request("OPTIONS", preflight)
            assert status == 204
            assert headers["Access-Control-Allow-Origin"] == origin
            assert set(
                h.strip().lower()
                for h in headers["Access-Control-Allow-Headers"].split(",")
            ) == {"authorization", "content-type"}
            status, headers = request("POST", {"Origin": origin})
            assert status == 401 and headers["Access-Control-Allow-Origin"] == origin
            status, headers = request(
                "OPTIONS", dict(preflight, Origin="https://example.org")
            )
            assert status == 403 and "Access-Control-Allow-Origin" not in headers
        finally:
            server.shutdown()
            thread.join(timeout=2)
