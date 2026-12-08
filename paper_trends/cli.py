"""Local commands used by the paper-trends skill."""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
import time
from pathlib import Path

from .catalog import collect
from .common import (
    RUNS,
    SEED,
    VERSION,
    digest,
    exclusive_run,
    now,
    read_json,
    write_json,
)
from .domains import select
from .models import (
    Embeddings,
    LocalQwen,
    ModelUnavailable,
    get_model_manifest,
    model_configuration,
)
from .report import write_report
from .topics import SMALL_LIMIT, discover, review_taxonomy


def identity() -> dict:
    return {
        "method_version": VERSION,
        "seed": SEED,
        "generation": get_model_manifest(),
        "embedding_revision": model_configuration()["embedding_revision"],
    }


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def folder_for(name: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,110}", name):
        raise ValueError("请提供 run 返回的任务编号")
    result = RUNS / name
    if not (result / "scope.json").is_file():
        raise FileNotFoundError(f"找不到任务 {name}")
    return result


def prepare(args):
    started = time.monotonic()
    scope = collect(args.year, args.venue, args.domain, args.detail)
    version = identity()
    fingerprint = digest([version, scope])
    slug = re.sub(r"[^a-z0-9]+", "-", scope["venue"].lower()).strip("-") or "venue"
    name = args.name or f"{args.year}-{slug}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,70}", name):
        raise ValueError("--name 使用 1 到 71 个字母、数字或 ._-")
    folder = RUNS / f"{name}-{fingerprint[:12]}"
    folder.mkdir(parents=True, exist_ok=True)
    return (
        folder,
        scope,
        {
            "key": fingerprint,
            "created": now(),
            **version,
            "prepare_seconds": round(time.monotonic() - started, 3),
        },
    )


def usage(folder):
    tally = collections.defaultdict(
        lambda: {
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "seconds": 0.0,
            "failures": 0,
        }
    )
    path = folder / "model-usage.jsonl"
    if path.is_file():
        for line in path.read_text().splitlines():
            row = json.loads(line)
            record = tally[row["stage"]]
            record["calls"] += 1
            record["seconds"] += row["seconds"]
            record["failures"] += int(
                bool(row.get("error") or row.get("stop", "stop") != "stop")
            )
            measured = row.get("usage") or {}
            record["input_tokens"] += measured.get("prompt_tokens", 0)
            record["output_tokens"] += measured.get("completion_tokens", 0)
    for row in tally.values():
        row["seconds"] = round(row["seconds"], 3)
    return dict(tally)


def execute(folder: Path, scope: dict, signature: dict):
    started = time.monotonic()
    last = {}
    stage_seconds = {}
    stage_time = started
    qwen = None

    def progress(stage, **info):
        nonlocal stage_time
        old_stage = last.get("stage")
        if old_stage and old_stage != stage:
            stage_seconds[old_stage] = round(
                stage_seconds.get(old_stage, 0) + time.monotonic() - stage_time, 3
            )
            stage_time = time.monotonic()
        status = {
            "run_id": folder.name,
            "stage": stage,
            "updated": now(),
            "pid": os.getpid(),
            "scope_size": len(scope["papers"]),
            **info,
        }
        write_json(folder / "status.json", status)
        changed_phase = info.get("phase") != last.get("phase")
        if (
            old_stage != stage
            or changed_phase
            or (info.get("reviewed", 0) - last.get("printed", 0) >= 48)
        ):
            emit(status)
            last["printed"] = info.get("reviewed", 0)
        last.update(status)

    try:
        progress("scope", coverage=scope["coverage"])
        decisions, screen, info = {}, {}, {}
        domain = bool(scope["domain"])
        count = len(scope["papers"])
        if count:
            qwen = LocalQwen(folder)
        vectors, embedding = None, Embeddings()
        saved_screen = (folder / "domain-result.json").is_file()
        if domain and count > 500 and not saved_screen:
            progress("vectors")
            vectors, info = embedding.corpus(
                scope["papers"], folder, include_title_only=True
            )
        if count:
            decisions, screen = select(
                scope, vectors, embedding, folder, qwen, progress
            )
        included = sum(d["decision"] == "included" for d in decisions.values())
        if included > SMALL_LIMIT and vectors is None:
            progress("vectors")
            vectors, info = embedding.corpus(
                scope["papers"], folder, include_title_only=True
            )
        progress("classification", included=included)
        old = folder / "topic-result.json"
        if old.is_file():
            topics = read_json(old)
        else:
            topics = discover(scope, decisions, vectors, qwen, progress)
            write_json(old, topics)
        if topics["topics"] and (
            not topics.get("label_review")
            or any(
                c["status"] == "review_response_missing" for c in topics["label_review"]
            )
        ):
            review_taxonomy(scope, topics, qwen, progress)
            write_json(old, topics)
        progress("render")
        result = write_report(folder, scope, decisions, screen, topics, signature)
        elapsed = round(time.monotonic() - started, 3)
        stage_seconds["render"] = round(time.monotonic() - stage_time, 3)
        manifest = {
            **signature,
            "scope": {k: scope[k] for k in ("year", "venue", "domain", "detail")},
            "coverage": scope["coverage"],
            "edition_sources": scope["editions"],
            "model_context": qwen.context if qwen else None,
            "vectors": info,
            "domain_screen": screen,
            "clustering": topics["diagnostics"],
            "fine_label_review": topics.get("label_review", []),
            "topic_strategy": topics.get("strategy", "semantic_clustering"),
            "usage": usage(folder),
            "stage_seconds": stage_seconds,
            "last_run_seconds": elapsed,
            "completed": now(),
            **result,
        }
        write_json(folder / "manifest.json", manifest)
        progress("complete", **result)
        return {
            "run_id": folder.name,
            "state": "complete",
            **result,
            "report": str(folder / result["report"]),
            "seconds": elapsed,
        }
    except KeyboardInterrupt:
        progress("interrupted", interrupted_at=last.get("stage"))
        raise
    except ModelUnavailable as error:
        progress("waiting_model", waiting_at=last.get("stage"), detail=str(error))
        raise
    except Exception as error:
        progress("failed", failed_at=last.get("stage"), detail=str(error))
        raise
    finally:
        if qwen:
            qwen.close()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["atlas"]:
        from .atlas import command

        try:
            emit(command(argv[1:]))
            return 0
        except (OSError, ValueError, RuntimeError) as error:
            print(error, file=sys.stderr)
            return 1
    parser = argparse.ArgumentParser(
        prog="paper-trends", description="按本地会议、年份和可选领域分析论文热点"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("atlas", help="构建、更新、浏览全库交互主题地图")
    run = sub.add_parser("run", help="建立本地范围并生成报告")
    run.add_argument("--year", type=int, required=True)
    run.add_argument("--venue", required=True)
    run.add_argument("--domain", default="")
    run.add_argument("--detail", action="store_true", help="额外输出主方向内部的细分图")
    run.add_argument("--name")
    for cmd in ("status", "resume"):
        sub.add_parser(cmd).add_argument("run_id")
    args = parser.parse_args(argv)
    started = time.monotonic()
    try:
        if args.command == "run":
            if not 1900 <= args.year <= 2100 or not args.venue.strip():
                raise ValueError("需要四位年份和明确的会议名称")
            if len(args.domain) > 140 or len(args.venue) > 180:
                raise ValueError("请提供简明的领域和会议名称")
            folder, scope, signature = prepare(args)
        else:
            folder = folder_for(args.run_id)
            if args.command == "status":
                emit({**read_json(folder / "status.json"), "directory": str(folder)})
                return 0
            scope = read_json(folder / "scope.json")
            signature = read_json(folder / "snapshot.json")
        with exclusive_run(folder):
            if (folder / "manifest.json").is_file() and (
                folder / "report.md"
            ).is_file():
                emit(
                    {
                        "run_id": folder.name,
                        "state": "cached",
                        "report": str(folder / "report.md"),
                        "seconds": round(time.monotonic() - started, 3),
                    }
                )
                return 0
            if (
                args.command == "resume"
                and digest([identity(), scope]) != signature["key"]
            ):
                raise ValueError(
                    "任务冻结的身份与当前模型或方法版本不一致，请重新使用 run 建立快照"
                )
            if not (folder / "scope.json").is_file():
                write_json(folder / "scope.json", scope)
                write_json(folder / "snapshot.json", signature)
            else:
                signature = read_json(folder / "snapshot.json")
            emit(execute(folder, scope, signature))
            return 0
    except KeyboardInterrupt:
        print("任务已保存进度，可使用 resume 继续。", file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
