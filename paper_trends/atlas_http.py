"""Internal browser and data service; raw source paths remain on the archive host."""

from __future__ import annotations

import csv
import io
import json
import logging
import mimetypes
import os
import sys
import re
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .atlas_search import SEARCH_REVISION, Search
from .atlas_store import ATLAS, Atlas, active_snapshot
from .common import PAPER_ROOT, ROOT, read_json

WEB = ROOT / "assets/atlas-web"


def classification_check(atlas):
    path = atlas.folder.parent.parent / "atlas-quality/taxonomy-summary.json"
    if not path.is_file():
        return None
    summary = read_json(path)
    edition = summary.get("edition", {})
    if (
        edition.get("generation") != atlas.folder.name
        or edition.get("taxonomy_version") != atlas.manifest["taxonomy"]["version"]
    ):
        return None
    return {
        "sample": summary["paper_sample"],
        "fields": summary["by_level"]["field"]["support"],
        "leaves": summary["by_level"]["leaf"]["support"],
    }


def source_relations(atlas, db, year, node):
    """Cross-tabulate the immediate topics against every publication venue."""
    if node not in atlas.nodes:
        raise KeyError("分类不存在")
    columns = [n for n in atlas.nodes.values() if n["parent"] == node] or [
        atlas.nodes[node]
    ]
    ids = [n["id"] for n in columns]
    marks = ",".join("?" for _ in ids)
    query = f"select venue,node,sum(n) from totals where node in ({marks})"
    params = list(ids)
    if year:
        query += " and year=?"
        params.append(int(year))
    rows = db.execute(query + " group by venue,node order by venue,node", params)
    return {
        "topics": [[n["id"], n["label"]] for n in columns],
        "rows": [list(r) for r in rows],
    }


class Snapshot:
    def __init__(self, base):
        self.base = base
        self.lock = threading.Lock()
        self.atlas = None
        self.search = None

    def load(self, need_search=False):
        with self.lock:
            edition = active_snapshot(self.base)
            if self.atlas is None or self.atlas.folder != edition:
                self.atlas = Atlas(edition)
                self.search = None
            if need_search and self.search is None:
                self.search = Search(self.atlas)
            return self.atlas, self.search


class Handler(BaseHTTPRequestHandler):
    server_version = "PaperAtlas/1"

    def json(self, data, status=200):
        body = json.dumps(
            data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        super().end_headers()

    def do_HEAD(self):
        self.do_GET()

    def idea_request(self):
        from .atlas_idea_service import ID

        path = urlsplit(self.path)
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):
            return self.json({"message": "请求来源无效"}, 403)
        try:
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if self.command in ("GET", "HEAD") and path.path == "/api/ideas/health":
                return self.json(
                    self.server.research.health(
                        parse_qs(path.query).get("nonce", [""])[0]
                    )
                )
            if self.command == "POST" and path.path == "/api/ideas/jobs":
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= 12000:
                    raise ValueError()
                body = json.loads(self.rfile.read(n))
                if not isinstance(body, dict):
                    raise ValueError()
                code, data = self.server.research.submit(body, token)
                return self.json(data, code)
            ident = path.path.removeprefix("/api/ideas/jobs/")
            if self.command in ("GET", "HEAD") and ID.fullmatch(ident):
                code, data = self.server.research.result(ident, token)
                return self.json(data, code)
            return self.json({"message": "找不到该接口"}, 404)
        except (ValueError, TypeError, UnicodeError):
            return self.json({"message": "研究请求格式无效"}, 400)
        except (OSError, KeyError):
            return self.json({"message": "创新点功能暂不可用"}, 503)

    def do_POST(self):
        if urlsplit(self.path).path.startswith("/api/ideas/"):
            return self.idea_request()
        return self.json({"error": "找不到该接口"}, 404)

    def do_GET(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except KeyError as e:
            self.json({"error": str(e).strip("'")}, 404)
        except (ValueError, OverflowError) as e:
            self.json({"error": str(e)}, 400)
        except FileNotFoundError:
            self.json({"error": "找不到所选文件或快照。"}, 404)
        except Exception:
            logging.exception("atlas request %s", urlsplit(self.path).path)
            self.json({"error": "本地服务暂时无法完成此次请求，请重试。"}, 503)

    def route(self):
        request = urlsplit(self.path)
        route = unquote(request.path)
        if route == "/ideas-config.json" and hasattr(self.server, "research"):
            return self.json(
                {"endpoint": "/", "publicKey": self.server.research.public_key()}
            )
        if route.startswith("/api/ideas/"):
            return self.idea_request()
        if route.startswith("/api/"):
            endpoint = route[5:]
            from .atlas_selection import native_venue, respond
            args_query = parse_qs(request.query, max_num_fields=12)
            a, search = self.server.snapshot.load(need_search=endpoint == "search" or (endpoint == "ids" and bool(args_query.get("q"))))
            args = {
                k: v[0] for k, v in parse_qs(request.query, max_num_fields=12).items()
            }
            venue = args.get("venue", "")
            year = args.get("year", "")
            node = args.get("node", "root") or "root"
            venue = native_venue(a, venue)
            a.check_scope(venue, year)
            with closing(a.db()) as db:
                value = respond(endpoint, a, db, args, search)
                if value is not None:
                    return self.json(value)
                if endpoint == "catalog":
                    catalog = {
                        **a.manifest,
                        "venues": a.volumes,
                        "search_revision": SEARCH_REVISION,
                    }
                    catalog["coverage_files"] = [
                        ext
                        for ext in ("csv", "json")
                        if (a.folder / ("coverage." + ext)).is_file()
                    ]
                    if args.get("quality") == "1":
                        catalog["classification_check"] = classification_check(a)
                    self.json(catalog)
                elif endpoint == "health":
                    self.json(
                        {
                            "status": "ok",
                            "total": a.manifest["total"],
                            "generation": a.folder.name,
                            "search_revision": SEARCH_REVISION,
                        }
                    )
                elif endpoint == "topics":
                    self.json(a.topics(db, venue, year, node))
                elif endpoint == "source-relations":
                    self.json(source_relations(a, db, year, node))
                elif endpoint == "papers":
                    self.json(a.papers(db, venue, year, node, int(args.get("page", 1))))
                elif endpoint == "search":
                    self.json(search.get(args.get("q", ""), venue, year))
                elif endpoint == "export":
                    self.export(a, db, venue, year, node, args.get("kind", "topics"), args.get("sourceType", ""))
                else:
                    raise KeyError("接口不存在")
            return
        if route in {"/coverage.json", "/coverage.csv"}:
            atlas, _ = self.server.snapshot.load()
            coverage = atlas.folder / route[1:]
            if not coverage.is_file():
                raise KeyError("这版快照暂无来源核对清单")
            mime = "application/json" if coverage.suffix == ".json" else "text/csv"
            self.file(coverage, mime + "; charset=utf-8")
            return
        match = re.fullmatch(r"/paper/([A-Za-z0-9._:-]+)/pdf", route)
        if match:
            atlas, _ = self.server.snapshot.load()
            with closing(atlas.db()) as db:
                hit = db.execute(
                    "select pdf from papers where id=?", (match[1],)
                ).fetchone()
                if (
                    hit is None
                    and db.execute(
                        "select 1 from sqlite_master where name='paper_aliases'"
                    ).fetchone()
                ):
                    hit = db.execute(
                        "select p.pdf from paper_aliases a join papers p on p.id=a.canonical where a.id=?",
                        (match[1],),
                    ).fetchone()
            if not hit or not hit[0]:
                raise KeyError("本库尚无该篇 PDF")
            path = Path(hit[0]).resolve()
            if (
                not path.is_relative_to(PAPER_ROOT.resolve())
                or path.suffix.lower() != ".pdf"
            ):
                raise KeyError("原文路径无效")
            self.file(path, "application/pdf", True)
            return
        asset = (WEB / ("index.html" if route == "/" else route.lstrip("/"))).resolve()
        if not asset.is_relative_to(WEB.resolve()) or not asset.is_file():
            raise KeyError("页面不存在")
        self.file(
            asset, mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
        )

    def export(self, a, db, venue, year, node, kind, source_type=""):
        from .atlas_selection import respond, where_scope
        where, ps = where_scope(a, venue, year, node, source_type)
        if kind not in ("topics", "papers", "children", "classifications"):
            raise ValueError("未知导出类型")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header(
            "Content-Disposition", f'attachment; filename="paper-atlas-{kind}.csv"'
        )
        self.end_headers()
        if self.command == "HEAD":
            return
        self.wfile.write(b"\xef\xbb\xbf")
        buf = io.StringIO(newline="")
        writer = csv.writer(buf)

        def emit(row):
            # Quoting alone does not protect a spreadsheet from formula-looking titles.
            safe = (
                (
                    ("'" + s)
                    if isinstance(s, str)
                    and s.startswith(("=", "+", "-", "@", "\t", "\r"))
                    else s
                )
                for s in row
            )
            writer.writerow(safe)
            if buf.tell() > 32000:
                self.wfile.write(buf.getvalue().encode())
                buf.seek(0)
                buf.truncate()

        if kind == "papers":
            emit(
                [
                    "论文编号",
                    "题名",
                    "年份",
                    "刊会或来源",
                    "领域",
                    "任务",
                    "细主题",
                    "证据来源",
                    "归类信号",
                    "依据",
                    "原文链接",
                    "作者",
                    "DOI",
                    "全文链接",
                    "文章类型",
                    "题录来源",
                ]
            )
            for r in db.execute(
                "select p.* from papers p" + where + " order by p.ordinal", ps
            ):
                paper = a.row(r)
                emit(
                    [
                        r["id"],
                        r["title"],
                        r["year"],
                        r["venue"],
                        *(e["label"] for e in a.pathmap[r["leaf"]]),
                        r["text_kind"],
                        r["signal"],
                        r["evidence"],
                        paper["url"],
                        "; ".join(paper["authors"]),
                        paper["doi"],
                        paper["open_url"],
                        paper["article_kind"],
                        paper["evidence_source"],
                    ]
                )
        else:
            view = respond("topics",a,db,{"venue":venue,"year":year,"node":node,"sourceType":source_type},None) or a.topics(db, venue, year, node)
            emit(["分类路径", "篇数", "占当前分类比例", "当前范围总篇数"])
            for n in view["children"] or [view["node"]]:
                emit(
                    [
                        " / ".join(e["label"] for e in a.pathmap[n["id"]]) or "全库",
                        n["count"],
                        f"{n['count'] / max(view['node']['count'], 1):.2%}",
                        view["total"],
                    ]
                )
        self.wfile.write(buf.getvalue().encode())

    def file(self, path, mime, ranges=False):
        with path.open("rb") as f:
            length = os.fstat(f.fileno()).st_size
            start = 0
            end = length - 1
            spec = self.headers.get("Range") if ranges else None
            if spec:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", spec.strip())
                if not match or not any(match.groups()):
                    self.send_error(416)
                    return
                lo, hi = match.groups()
                if lo:
                    start = int(lo)
                    end = min(end, int(hi)) if hi else end
                else:
                    start = max(0, length - int(hi))
                if start >= length or end < start:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{length}")
                    self.end_headers()
                    return
            self.send_response(206 if spec else 200)
            self.send_header(
                "Content-Type",
                mime
                + (
                    "; charset=utf-8"
                    if mime.startswith("text/") or mime == "application/javascript"
                    else ""
                ),
            )
            self.send_header("Content-Length", str(max(0, end - start + 1)))
            self.send_header(
                "Cache-Control", "private, max-age=1800" if ranges else "no-cache"
            )
            if ranges:
                self.send_header("Accept-Ranges", "bytes")
                if spec:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
            else:
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' blob: data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'self'",
                )
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                block = f.read(min(262144, remaining))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)


def serve(host, port, refresh_hours):
    state = Snapshot(ATLAS)
    state.load()
    with ThreadingHTTPServer((host, port), Handler) as http:
        from .atlas_idea_service import Research

        http.research = Research()
        http.snapshot = state
        if refresh_hours:
            import subprocess

            def watch():
                while True:
                    time.sleep(refresh_hours * 3600)
                    subprocess.run(
                        [sys.executable, "-m", "paper_trends.cli", "atlas", "update"],
                        check=False,
                    )

            threading.Thread(target=watch, daemon=True).start()
        print(f"论文地图 http://{host}:{http.server_port}/", flush=True)
        http.serve_forever()
