"""Build, resume, refresh and serve the internal all-archive topic atlas."""

from __future__ import annotations

import argparse
import json
import os
import sys
import subprocess
import time
import urllib.request
from contextlib import closing
from pathlib import Path

from .atlas_inventory import gather
from .atlas_store import ATLAS, publish
from .common import (
    ARCHIVE_DB,
    CATALOG_DB,
    DAILY_DB,
    PAPER_ROOT,
    ROOT,
    digest,
    exclusive_run,
    now,
    open_readonly,
    read_json,
    write_json,
)


def evidence_signature():
    sources = []
    for db, statements in [
        (
            ARCHIVE_DB,
            [
                "select count(*),max(updated) from papers",
                "select count(*),sum(length(coverage)) from editions",
            ],
        ),
        (
            CATALOG_DB,
            [
                "select count(*),max(updated) from papers",
                "select count(*),max(mtime_ns),sum(present),sum(valid) from files",
            ],
        ),
        (
            DAILY_DB,
            [
                "select count(*),max(first_seen) from papers",
                "select count(*),max(completed),sum(bytes) from downloads",
            ],
        ),
    ]:
        with closing(open_readonly(db)) as c:
            sources.append([list(c.execute(q).fetchone()) for q in statements])
    roots = []
    for parent, ds, files in os.walk(PAPER_ROOT):
        if Path(parent) == PAPER_ROOT:
            ds[:] = [d for d in ds if not d.startswith(".")]
        elif Path(parent).is_relative_to(PAPER_ROOT / "daily update") and Path(
            parent
        ).name in (
            "logs",
            "__pycache__",
        ):
            ds.clear()
            continue
        if any(n.lower().endswith(".pdf") for n in files):
            p = Path(parent)
            roots.append((str(p.relative_to(PAPER_ROOT)), p.stat().st_mtime_ns))
    version = [
        (Path(__file__).parent / n).read_bytes().hex()
        for n in (
            "atlas_inventory.py",
            "atlas_topics.py",
            "atlas_vectors.py",
            "atlas_store.py",
        )
    ]
    tax = [p.read_bytes().hex() for p in sorted((ROOT / "assets").glob("atlas-*.tsv"))]
    return digest([sources, sorted(roots), tax, version])


def progress(stage, **data):
    info = {"stage": stage, "updated": now(), **data}
    write_json(ATLAS / "progress.json", info)
    print(json.dumps(info, ensure_ascii=False), flush=True)


def build(command):
    from .atlas_topics import classify
    from .atlas_vectors import prepare_vectors

    ATLAS.mkdir(parents=True, exist_ok=True)
    with exclusive_run(ATLAS):
        pending = ATLAS / "staging.json"
        current = (
            read_json(ATLAS / "current.json")
            if (ATLAS / "current.json").is_file()
            else {}
        )
        state = read_json(pending) if pending.is_file() else {}
        resumable = bool(state and current.get("generation") != state["generation"])
        if command == "resume" and not resumable:
            if current:
                return {"state": "complete", **current}
            raise ValueError("没有可继续的快照，请使用 atlas build")
        sig = evidence_signature()
        if resumable and state.get("signature") != sig:
            # Inputs or classification rules changed during the interruption. Per-paper
            # caches remain reusable, but the old edition's inventory and stages do not.
            resumable = False
        if not resumable:
            if command == "update" and sig == current.get("signature"):
                if state and state["generation"] != current["generation"]:
                    write_json(
                        pending,
                        {
                            "generation": current["generation"],
                            "signature": sig,
                            "inventory": True,
                        },
                    )
                return {"state": "current", **current}
            state = {
                "generation": "edition-" + str(time.time_ns()),
                "signature": sig,
                "inventory": False,
            }
            (ATLAS / state["generation"]).mkdir()
            write_json(pending, state)
        out = ATLAS / state["generation"]
        if not state["inventory"]:
            stats = gather(ATLAS, progress)
            write_json(ATLAS / "inventory-info.json", {**stats, "snapshot": now()})
            state["inventory"] = True
            write_json(pending, state)
        if not (out / "vectors.json").is_file():
            prepare_vectors(ATLAS, out, progress)
        if not (out / "taxonomy.json").is_file():
            classify(ATLAS, out, progress)
        manifest = publish(ATLAS, out, progress)
        sig = state.get("signature") or evidence_signature()
        write_json(
            ATLAS / "current.json",
            {"generation": out.name, "updated": manifest["updated"], "signature": sig},
        )
        return {"state": "complete", "directory": str(out), **manifest}


def command(argv):
    parser = argparse.ArgumentParser(
        prog="paper-trends atlas", description="全库论文主题地图"
    )
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("build", "update", "resume", "status"):
        actions.add_parser(action)
    for action in ("serve", "start"):
        server = actions.add_parser(action)
        server.add_argument("--host", default="127.0.0.1")
        server.add_argument("--port", type=int, default=7860)
        server.add_argument("--refresh-hours", type=float, default=24)
    args = parser.parse_args(argv)
    if args.action in ("build", "update", "resume"):
        return build(args.action)
    if args.action == "status":
        state = {
            k: read_json(ATLAS / (k + ".json"))
            for k in ("current", "progress", "server")
            if (ATLAS / (k + ".json")).is_file()
        }
        online = ATLAS.parent / "online-metadata"
        for name in ("live", "schedule"):
            if (online / (name + ".json")).exists():
                state[name] = read_json(online / (name + ".json"))
        return state
    if not (ATLAS / "current.json").is_file():
        raise ValueError("尚无完整快照，请先使用 atlas build")
    if not 1 <= args.port <= 65535 or not 0 <= args.refresh_hours <= 8760:
        raise ValueError("端口或刷新间隔无效")
    if args.action == "serve":
        from .atlas_http import serve

        serve(args.host, args.port, args.refresh_hours)
        return {}
    address = "127.0.0.1" if args.host == "0.0.0.0" else args.host
    url = f"http://{address}:{args.port}"

    def healthy():
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(url + "/api/health", timeout=2) as resp:
                return (
                    json.load(resp).get("generation")
                    == read_json(ATLAS / "current.json")["generation"]
                )
        except (ValueError, OSError):
            return False

    if healthy():
        return {"url": url + "/", "state": "running"}
    with (ATLAS / "server.log").open("ab", buffering=0) as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "paper_trends.cli",
                "atlas",
                "serve",
                "--host",
                args.host,
                "--port",
                str(args.port),
                "--refresh-hours",
                str(args.refresh_hours),
            ],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
        )
    for _ in range(100):
        if healthy():
            info = {
                "url": url + "/",
                "pid": proc.pid,
                "started": now(),
                "refresh_hours": args.refresh_hours,
            }
            write_json(ATLAS / "server.json", info)
            return info
        if proc.poll() is not None:
            raise RuntimeError("网页启动失败，请查看 " + str(ATLAS / "server.log"))
        time.sleep(0.2)
    raise RuntimeError("网页健康检查超时，请查看 " + str(ATLAS / "server.log"))
