"""Invite-only, online-only research API. No deferred submission or public file server."""

from __future__ import annotations

import argparse
import fcntl
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, build_opener

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from .atlas_store import active_snapshot
from .common import RUNS, now, open_readonly, read_json, write_json

PRIVATE = RUNS / "ideas-private"
PUBLIC_ORIGIN = os.environ.get(
    "PAPER_ATLAS_SITE_ORIGIN", "http://127.0.0.1:8000"
).rstrip("/")
WRAPPER = None
ID = re.compile(r"[a-f0-9]{32}")
LOCAL = build_opener(ProxyHandler({}))


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def secret_file(path, create):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_bytes()
    with os.fdopen(fd, "wb") as f:
        value = create()
        f.write(value)
    return value


class Research:
    def __init__(self, folder=PRIVATE, snapshot=None, wrapper=WRAPPER):
        self.folder = Path(folder)
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.fixed_snapshot = Path(snapshot) if snapshot else None
        self.wrapper = Path(wrapper) if wrapper is not None else None
        self.invite = secret_file(
            self.folder / "invite.txt",
            lambda: (secrets.token_urlsafe(24) + "\n").encode(),
        ).strip()
        raw = secret_file(
            self.folder / "signing-key.pem",
            lambda: ec.generate_private_key(ec.SECP256R1()).private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        )
        self.key = serialization.load_pem_private_key(raw, password=None)
        self.guard = threading.Lock()
        self.children = {}
        self.latest_probe = (0, False)

    def public_key(self):
        numbers = self.key.public_key().public_numbers()
        return {
            "kty": "EC",
            "crv": "P-256",
            "x": b64(numbers.x.to_bytes(32, "big")),
            "y": b64(numbers.y.to_bytes(32, "big")),
            "ext": True,
        }

    def snapshot(self):
        if self.fixed_snapshot:
            return self.fixed_snapshot
        return active_snapshot()

    def ready(self):
        t, ok = self.latest_probe
        if time.monotonic() - t > 2:
            try:
                from embodied_research.generation import model_url
                from embodied_research.isolated_reviewer import (
                    settings as review_settings,
                )

                with LOCAL.open(model_url() + "/health", timeout=2) as response:
                    ok = (
                        response.status == 200
                        and (self.snapshot() / "atlas.sqlite").is_file()
                        and (
                            (
                                bool(shutil.which("codex"))
                                and bool(review_settings()["model"])
                            )
                            if self.wrapper is None
                            else self.wrapper.is_file()
                        )
                    )
            except (OSError, ValueError, KeyError):
                ok = False
            self.latest_probe = (time.monotonic(), ok)
        return ok

    def busy(self):
        self.children = {job: p for job, p in self.children.items() if p.poll() is None}
        if self.children:
            return True
        # An accepted child can survive a gateway restart; match its PID start time to avoid PID reuse.
        active = self.folder / "active.json"
        if active.is_file():
            try:
                state = read_json(active)
                return (
                    self.process_start(state["pid"]) == state["start"]
                    and state["start"] is not None
                )
            except (KeyError, ValueError, OSError):
                pass
        return False

    @staticmethod
    def process_start(pid):
        try:
            parts = (
                Path(f"/proc/{int(pid)}/stat").read_text().rsplit(") ", 1)[1].split()
            )
            return parts[19] if parts[0] != "Z" else None
        except (OSError, ValueError, IndexError):
            return None

    def health(self, nonce):
        with self.guard:
            data = {"available": self.ready(), "busy": self.busy()}
        if nonce:
            if not re.fullmatch(r"[A-Za-z0-9_-]{12,128}", nonce):
                raise ValueError("无效的连接校验")
            r, s = decode_dss_signature(
                self.key.sign(nonce.encode(), ec.ECDSA(hashes.SHA256()))
            )
            data.update(
                nonce=nonce,
                signature=b64(r.to_bytes(32, "big") + s.to_bytes(32, "big")),
            )
        return data

    def submit(self, body, token):
        if not hmac.compare_digest(token.encode(), self.invite):
            return 403, {"message": "邀请码不正确"}
        question = body.get("question")
        venue = body.get("venue", "")
        year = str(body.get("year") or "")
        node = body.get("node") or "root"
        if (
            not isinstance(question, str)
            or not 2 <= len(question.strip()) <= 1200
            or not isinstance(venue, str)
            or len(venue) > 180
            or not isinstance(node, str)
            or len(node) > 90
        ):
            raise ValueError("请填写 2 至 1200 字的研究问题，并选择有效范围")
        if year and not re.fullmatch(r"[0-9]{1,4}", year):
            raise ValueError("年份无效")
        with self.guard, (self.folder / "accept.lock").open("a") as lease:
            fcntl.flock(lease, fcntl.LOCK_EX)
            if not self.ready():
                return 503, {"message": "创新点功能暂不可用"}
            if self.busy():
                return 409, {"message": "正在处理其他研究任务，请稍后再试"}
            snapshot = self.snapshot()
            with closing(open_readonly(snapshot / "atlas.sqlite")) as db:
                if not db.execute("select 1 from nodes where id=?", (node,)).fetchone():
                    raise ValueError("未知分类")
                if (venue or year) and not db.execute(
                    "select 1 from volumes where (?='' or venue=?) and (?='' or year=?)",
                    (venue, venue, year, year),
                ).fetchone():
                    raise ValueError("所选范围没有收录论文")
            ident = secrets.token_hex(16)
            receipt = secrets.token_urlsafe(32)
            job = self.folder / ident
            job.mkdir(mode=0o700)
            argv = (
                [str(self.wrapper)]
                if self.wrapper is not None
                else [sys.executable, "-m", "paper_trends.public"]
            ) + [
                "atlas-ideas",
                "--snapshot",
                str(snapshot),
                "--question",
                question.strip(),
                "--output",
                str(job / "research"),
            ]
            if venue:
                argv += ["--venue", venue]
            if year:
                argv += ["--year", year]
            if node != "root":
                argv += ["--node", node]
            with (job / "runner.log").open("ab") as log:
                proc = subprocess.Popen(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
            self.children[ident] = proc
            meta = {
                "id": ident,
                "hash": hashlib.sha256(receipt.encode()).hexdigest(),
                "started": now(),
                "pid": proc.pid,
                "start": self.process_start(proc.pid),
            }
            write_json(job / "request.json", meta)
            write_json(
                self.folder / "active.json",
                {"id": ident, "pid": proc.pid, "start": meta["start"]},
            )
        return 201, {"id": ident, "receipt": receipt}

    def result(self, ident, token):
        job = self.folder / ident
        try:
            meta = read_json(job / "request.json")
        except FileNotFoundError:
            return 404, {"message": "任务回执无效"}
        if not hmac.compare_digest(
            meta["hash"], hashlib.sha256(token.encode()).hexdigest()
        ):
            return 404, {"message": "任务回执无效"}
        work = job / "research"
        s = {}
        try:
            s = read_json(work / "status.json")
        except (OSError, ValueError):
            pass
        active = (
            self.process_start(meta["pid"]) == meta["start"]
            and meta["start"] is not None
        )
        data = {
            "id": ident,
            "stage": s.get("stage") or ("正在查阅文献" if active else "任务已结束"),
            "report_kind": s.get("report_kind", ""),
        }
        if (
            s.get("state") == "complete"
            and (work / "report.md").is_file()
            and not active
        ):
            return 200, dict(
                data,
                status="done",
                report=(work / "report.md").read_text(encoding="utf-8"),
            )
        if active:
            return 200, dict(data, status="running")
        if s.get("state") in ("error", "failed", "waiting_recovery"):
            return 200, dict(
                data,
                status="error",
                message="研究任务未完成，已保留阶段材料。",
                partial_report=(work / "report.md").read_text(encoding="utf-8") if (work / "report.md").is_file() else "",
            )
        return 200, dict(
            data,
            status="interrupted",
            message="服务器中断了本次任务，可在服务可用时重新提交。",
        )


class API(BaseHTTPRequestHandler):
    server_version = "PaperAtlasResearch/1"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        origin = self.headers.get("Origin", "")
        if origin in self.server.origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header(
                "Access-Control-Allow-Headers", "Content-Type, Authorization"
            )
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(0 if status == 204 else len(body)))
        self.end_headers()
        if status != 204:
            self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_json(204, {})

    def do_GET(self):
        self.route(False)

    def do_POST(self):
        self.route(True)

    def route(self, post):
        url = urlsplit(self.path)
        key = url.path.rstrip("/")
        if (
            self.headers.get("Origin")
            and self.headers["Origin"] not in self.server.origins
        ):
            return self.send_json(403, {"message": "无效的请求来源"})
        token = self.headers.get("Authorization", "")
        token = token[7:] if token.startswith("Bearer ") else ""
        try:
            if not post and key == "/api/ideas/health":
                return self.send_json(
                    200,
                    self.server.research.health(
                        parse_qs(url.query).get("nonce", [""])[0]
                    ),
                )
            if post and key == "/api/ideas/jobs":
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= 12000:
                    raise ValueError("研究请求大小无效")
                body = json.loads(self.rfile.read(n))
                if not isinstance(body, dict):
                    raise ValueError("研究请求格式无效")
                return self.send_json(*self.server.research.submit(body, token))
            match = re.fullmatch(r"/api/ideas/jobs/([a-f0-9]{32})", key)
            if not post and match:
                return self.send_json(*self.server.research.result(match[1], token))
            return self.send_json(404, {"message": "找不到这个接口"})
        except (ValueError, UnicodeError):
            return self.send_json(400, {"message": "研究问题或范围格式无效"})
        except (OSError, sqlite3.Error, KeyError):
            return self.send_json(503, {"message": "创新点功能暂不可用"})


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, default=PRIVATE)
    p.add_argument("--snapshot", type=Path)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=6006)
    p.add_argument("--origin", action="append", default=[])
    a = p.parse_args(argv)
    research = Research(a.folder, a.snapshot)
    with ThreadingHTTPServer((a.host, a.port), API) as server:
        server.research = research
        server.origins = {
            PUBLIC_ORIGIN,
            "http://127.0.0.1:7860",
            "http://localhost:7860",
            *a.origin,
        }
        print(
            f"Invite-only online research API available on {a.host}:{a.port}",
            flush=True,
        )
        server.serve_forever()


if __name__ == "__main__":
    main()
