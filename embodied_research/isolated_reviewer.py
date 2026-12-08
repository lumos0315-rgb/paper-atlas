"""Fresh, read-only Codex review sessions with explicit task attribution.

The local controller supplies evidence; a reviewer returns instructions, never
edits the knowledge base. No parent conversation or resume identifier is passed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import tomllib
from datetime import datetime
from . import core, pre_read
from .cards import parse_json_answer
from .reference_codec import ReferenceCodec


def settings():
    path = Path.home() / ".codex/config.toml"
    user = tomllib.loads(path.read_text()) if path.exists() else {}
    cfg = core.config()
    return {
        "model": cfg.get("research_codex_model", user.get("model")),
        "effort": cfg.get(
            "research_codex_effort", user.get("model_reasoning_effort", "high")
        ),
    }


def phase_settings(phase):
    result = settings()
    effort = core.config().get("research_codex_effort_by_phase", {}).get(phase)
    if effort is not None:
        if effort not in {"low", "medium", "high", "xhigh", "max"}:
            raise ValueError("Invalid phase review reasoning effort")
        result = {**result, "effort": effort}
    web = core.config().get("research_codex_web_search_by_phase", {}).get(phase)
    if web is not None:
        if web not in {"disabled", "cached", "live"}:
            raise ValueError("Invalid phase web search setting")
        result = {**result, "web_search": web}
    if phase.startswith("atlas-scientific"):
        result = {**result, "web_search": "disabled", "tools": "none"}
    return result


def events_usage(path):
    """CLI turn.completed usage is per turn; deduplicate identical turn events."""
    totals = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
    seen = set()
    completed = False
    session = None
    tools = []
    for line in Path(path).read_text(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") == "thread.started":
            session = row.get("thread_id")
        if row.get("type") == "item.completed":
            item = row.get("item", {})
            kind = item.get("type", "")
            if kind.endswith("_tool_call") or kind in {
                "web_search",
                "command_execution",
                "file_change",
                "image_generation",
                "code_execution",
                "computer_action",
                "browser_action",
                "image_view",
            }:
                tools.append(item)
        if row.get("type") == "turn.completed" and row.get("usage"):
            signature = core.digest(row)
            if signature in seen:
                continue
            seen.add(signature)
            completed = True
            for key in totals:
                totals[key] += row["usage"].get(key, 0)
    return {
        **totals,
        "uncached_input_tokens": totals["input_tokens"] - totals["cached_input_tokens"],
        "total_tokens": totals["input_tokens"] + totals["output_tokens"],
        "usage_complete": completed,
        "session_id": session,
        "tools": tools,
        "cached_in_input": True,
        "reasoning_in_output": True,
    }


def attempt_base(folder, signature):
    parent = Path(folder) / "codex-reviews"
    stem = signature[:20]
    base = parent / stem
    attempts = [base] + sorted(
        parent.glob(stem + "-retry-*"), key=lambda p: int(p.name.rsplit("-", 1)[-1])
    )
    for item in reversed(attempts):
        if (item / "result.json").exists():
            return item
    last = attempts[-1]
    usage = pre_read.read(last / "usage.json")
    running = pre_read.read(last / "running.json")
    failed = (usage and usage.get("returncode")) or (
        (last / "failure.json").exists()
        and not (running and pre_read.alive(running["pid"]))
    )
    if failed:
        return parent / (stem + "-retry-" + str(len(attempts) + 1))
    return last


def canonical_prompt(prompt):
    head, separator, body = prompt.rpartition("\n")
    if not separator:
        return prompt
    try:
        payload = json.loads(body)
    except (ValueError, TypeError):
        return prompt
    return (
        head
        + "\n"
        + json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


def transport_prompt(prompt):
    head, separator, body = prompt.rpartition("\n")
    if not separator:
        return prompt, {}
    try:
        payload = json.loads(body)
    except (ValueError, TypeError):
        return prompt, {}
    codec = ReferenceCodec(payload)
    if not codec.forward:
        return prompt, {}
    instruction = (
        "材料中的REFP/REFE是程序提供的论文/证据短编号，沿用即可，程序会无损还原。"
        "原文引句不做编号替换。新联网来源用S1、S2等新编号，不占用REFP/REFE。"
    )
    wire = (
        head
        + "\n"
        + instruction
        + "\n"
        + json.dumps(
            codec.encode(payload),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    return wire, {
        "version": "source-id-transport-v1",
        "forward": codec.forward,
        "binding": codec.binding,
    }


def decoded_review(record):
    transport = record.get("transport")
    if not transport:
        return record["value"]
    codec = ReferenceCodec([])
    codec.forward = transport["forward"]
    codec.reverse = {v: k for k, v in codec.forward.items()}
    if (
        len(codec.reverse) != len(codec.forward)
        or codec.binding != transport["binding"]
    ):
        raise ValueError("Review source transport binding changed")
    value = codec.decode(record["raw_value"])
    if value != record["value"]:
        raise ValueError("Decoded review differs from the actual response")
    return value


def attach_review_value(record, raw, request):
    transport = request.get("transport")
    if transport:
        codec = ReferenceCodec([])
        codec.forward = transport["forward"]
        codec.reverse = {v: k for k, v in codec.forward.items()}
        if (
            len(codec.reverse) != len(codec.forward)
            or codec.binding != transport["binding"]
        ):
            raise ValueError("Review source transport binding changed")
        record.update(
            raw_value=raw,
            value=codec.decode(raw),
            transport=transport,
            submitted_prompt_sha256=request["submitted_prompt_sha256"],
        )
    else:
        record["value"] = raw
    return decoded_review(record)


def invoke(folder, phase, prompt):
    folder = Path(folder)
    cfg = phase_settings(phase)
    prompt = canonical_prompt(prompt)
    # Python set/dict insertion order must not cause another paid review on
    # recovery. Existing raw responses retain their original prompt and usage.
    for path in (folder / "codex-reviews").glob("*/result.json"):
        request = pre_read.read(path.with_name("request.json"))
        if (
            request
            and request.get("phase") == phase
            and request.get("settings") == cfg
            and canonical_prompt(request.get("prompt", "")) == prompt
        ):
            record = pre_read.read(path)
            if (
                record.get("prompt_sha256") == request.get("prompt_sha256")
                and record.get("returncode") == 0
            ):
                return decoded_review(record), record
    if not cfg["model"]:
        raise RuntimeError("No configured Codex review model")
    binary = shutil.which("codex")
    if not binary:
        raise RuntimeError("codex CLI unavailable; isolated review cannot run")
    signature = core.digest([phase, prompt, cfg])
    base = attempt_base(folder, signature)
    base.mkdir(parents=True, exist_ok=True)
    completed = pre_read.read(base / "result.json")
    if completed:
        if completed["prompt_sha256"] != core.digest(prompt):
            raise ValueError("Review prompt changed")
        return decoded_review(completed), completed
    recorded = pre_read.read(base / "usage.json")
    running = pre_read.read(base / "running.json")
    if running and not recorded:
        # A stopped controller must not launch a duplicate paid review. The
        # detached reviewer can finish, after which its ledger is recovered.
        event_path = base / "events.jsonl"
        answer_path = base / "answer.txt"
        while pre_read.alive(running["pid"]):
            if (
                event_path.exists()
                and events_usage(event_path)["usage_complete"]
                and answer_path.exists()
            ):
                break
            try:
                same_root = (
                    Path("/proc", str(running["pid"]), "cwd").resolve()
                    == base.resolve()
                )
            except OSError:
                same_root = False
            if not same_root:
                break
            time.sleep(2)
        if event_path.exists():
            usage = events_usage(event_path)
            if usage["usage_complete"] and answer_path.exists():
                ended = core.now()
                recorded = {
                    "phase": phase,
                    "settings": cfg,
                    "prompt_sha256": core.digest(prompt),
                    "started_at": running["started_at"],
                    "finished_at": ended,
                    "seconds": (
                        datetime.fromisoformat(ended)
                        - datetime.fromisoformat(running["started_at"])
                    ).total_seconds(),
                    "returncode": 0,
                    "usage": usage,
                    "recovered_controller": True,
                }
                core.atomic_json(base / "usage.json", recorded)
            elif not pre_read.alive(running["pid"]):
                core.atomic_json(
                    base / "failure.json",
                    {
                        "error": "Reviewer exited without a complete answer",
                        "usage": usage,
                    },
                )
    if recorded and not recorded.get("returncode") and (base / "answer.txt").exists():
        value = parse_json_answer((base / "answer.txt").read_text())
        if not isinstance(value, dict):
            raise ValueError("Reviewer must return a JSON object")
        value = attach_review_value(
            recorded, value, pre_read.read(base / "request.json", {})
        )
        core.atomic_json(base / "result.json", recorded)
        return value, recorded
    submitted, transport = transport_prompt(prompt)
    request = {
        "phase": phase,
        "settings": cfg,
        "prompt_sha256": core.digest(prompt),
        "prompt": prompt,
        "submitted_prompt_sha256": core.digest(submitted),
        "submitted_prompt": submitted,
        "transport": transport,
        "created": core.now(),
    }
    core.atomic_json(base / "request.json", request)
    # Each failed invocation is retained and counted. An unchanged failed input
    # requires an explicit recovery, rather than an invisible repeated session.
    if (base / "failure.json").exists():
        raise RuntimeError(
            "Isolated reviewer failed; inspect " + str(base / "failure.json")
        )
    command = [
        binary,
        "exec",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--json",
        "-m",
        cfg["model"],
        "-c",
        "model_reasoning_effort=" + json.dumps(cfg["effort"]),
        "-c",
        "web_search=" + json.dumps(cfg.get("web_search", "live")),
        "-c",
        'approval_policy="never"',
        "-o",
        str((base / "answer.txt").resolve()),
        "-",
    ]
    if cfg.get("tools") == "none":
        # Public questions and retrieved text reach this reviewer as data only.
        listed = subprocess.run(
            [binary, "features", "list"],
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        )
        available = {
            line.split()[0] for line in listed.stdout.splitlines() if line.split()
        }
        if "shell_tool" not in available:
            raise RuntimeError(
                "This Codex CLI cannot confirm tool-free review. Update the CLI."
            )
        features = (
            "shell_tool",
            "unified_exec",
            "apps",
            "plugins",
            "multi_agent",
            "multi_agent_v2",
            "code_mode",
            "code_mode_host",
            "browser_use",
            "browser_use_external",
            "in_app_browser",
            "computer_use",
            "view_image",
            "image_generation",
        )
        for feature in features:
            if feature in available:
                command[-1:-1] = ["--disable", feature]
        command[-1:-1] = ["-c", "mcp_servers={}"]
    env = os.environ.copy()
    for key in ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_TURN_ID"):
        env.pop(key, None)
    env["EMBODIED_NO_CODEX_METER_TOUCH"] = "1"
    started = core.now()
    began = time.monotonic()
    # A fresh working root contains only this review's artifacts. No resume/fork.
    with (
        (base / "events.jsonl").open("w") as out,
        (base / "stderr.log").open("w") as err,
    ):
        process = subprocess.Popen(
            command,
            cwd=base,
            env=env,
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=err,
            text=True,
            start_new_session=True,
        )
        core.atomic_json(
            base / "running.json",
            {"pid": process.pid, "started_at": started, "phase": phase},
        )
        if cfg.get("tools") == "none":
            try:
                process.communicate(submitted, timeout=480)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=8)
        else:
            process.communicate(submitted)
    usage = events_usage(base / "events.jsonl")
    record = {
        "phase": phase,
        "settings": cfg,
        "prompt_sha256": core.digest(prompt),
        "started_at": started,
        "finished_at": core.now(),
        "seconds": time.monotonic() - began,
        "returncode": process.returncode,
        "usage": usage,
    }
    core.atomic_json(base / "usage.json", record)
    if process.returncode or not (base / "answer.txt").exists():
        core.atomic_json(base / "failure.json", record)
        raise RuntimeError("Isolated Codex review failed: " + str(base / "stderr.log"))
    try:
        value = parse_json_answer((base / "answer.txt").read_text())
        if not isinstance(value, dict):
            raise ValueError("Reviewer must return a JSON object")
    except (ValueError, TypeError) as error:
        core.atomic_json(base / "failure.json", {**record, "error": str(error)})
        raise
    try:
        value = attach_review_value(record, value, request)
    except (ValueError, TypeError, KeyError) as error:
        core.atomic_json(base / "failure.json", {**record, "error": str(error)})
        raise
    core.atomic_json(base / "result.json", record)
    return value, record


def summary(folder):
    records = [
        pre_read.read(p) for p in (Path(folder) / "codex-reviews").glob("*/usage.json")
    ]
    pending = sum(
        not p.with_name("usage.json").exists()
        for p in (Path(folder) / "codex-reviews").glob("*/running.json")
    )
    keys = [
        "input_tokens",
        "cached_input_tokens",
        "uncached_input_tokens",
        "output_tokens",
        "total_tokens",
    ]
    unknown = sum(not r["usage"].get("usage_complete") for r in records) + pending
    return {
        "sessions": len(records),
        "failed_sessions": sum(bool(r["returncode"]) for r in records),
        "sessions_by_phase": {
            phase: sum(r.get("phase", "unknown") == phase for r in records)
            for phase in sorted({r.get("phase", "unknown") for r in records})
        },
        **{k: sum(r["usage"].get(k, 0) for r in records) for k in keys},
        "pending_usage_sessions": pending,
        "totals_are_partial": bool(unknown),
        "unknown_usage_sessions": unknown,
        "seconds": round(sum(r["seconds"] for r in records), 3),
        "cached_in_input": True,
        "reasoning_in_output": True,
    }
