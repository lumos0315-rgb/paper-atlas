"""CORS for a Qwen gateway built on Python's BaseHTTPRequestHandler.

Place this mixin first in the existing handler's base classes. The existing
GET/POST authentication and model implementation keep handling those requests.
"""

import os


class AtlasCorsMixin:
    def atlas_origin(self):
        allowed = os.environ.get(
            "PAPER_ATLAS_WEB_ORIGINS",
            "https://lynchjames0315-paper-atlas.static.hf.space",
        ).split(",")
        origin = self.headers.get("Origin", "")
        return origin if origin and origin in {v.strip() for v in allowed} else ""

    def end_headers(self):
        if self.atlas_origin() and self.path.split("?", 1)[0].startswith("/v1/"):
            self.send_header("Access-Control-Allow-Origin", self.atlas_origin())
            self.send_header("Vary", "Origin")
        super().end_headers()

    def do_OPTIONS(self):
        requested = self.headers.get("Access-Control-Request-Method", "").upper()
        headers = {
            v.strip().lower()
            for v in self.headers.get("Access-Control-Request-Headers", "").split(",")
            if v.strip()
        }
        if (
            self.path.split("?", 1)[0] not in ("/v1/models", "/v1/chat/completions")
            or not self.atlas_origin()
            or requested not in ("GET", "POST")
            or not headers <= {"authorization", "content-type"}
        ):
            self.send_error(403)
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()
