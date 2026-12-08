"""Task-attributed local inference accounting; never imports a hosted model."""

import contextlib
import contextvars
import json
import os
from . import core

_scope = contextvars.ContextVar("research_usage", default={})


@contextlib.contextmanager
def scope(task, phase, **details):
    token = _scope.set({"task": task, "phase": phase, **details})
    try:
        yield
    finally:
        _scope.reset(token)


def record(response=None, error=None):
    attribution = _scope.get()
    if not attribution:
        return
    folder = core.ROOT / "data/usage"
    folder.mkdir(parents=True, exist_ok=True)
    row = {
        **attribution,
        "at": core.now(),
        "pid": os.getpid(),
        "record_kind": "service_event"
        if attribution.get("phase") == "service-code-reload"
        else "inference_attempt",
        "input_tokens": (response or {}).get("input_tokens"),
        "output_tokens": (response or {}).get("output_tokens"),
        "seconds": (response or {}).get("seconds"),
        "complete": (response or {}).get("complete", False),
        "error": str(error) if error else None,
    }
    with core.resource_lock("usage-ledger"):
        with (folder / "local-qwen.jsonl").open("a") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def summary(task):
    path = core.ROOT / "data/usage/local-qwen.jsonl"
    rows = []
    if path.exists():
        for line in path.open():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (
                row.get("task") == task
                and row.get("record_kind", "inference_attempt") != "service_event"
                and row.get("phase") != "service-code-reload"
            ):
                rows.append(row)
    return {
        "requests": len(rows),
        "input_tokens": sum(r.get("input_tokens") or 0 for r in rows),
        "output_tokens": sum(r.get("output_tokens") or 0 for r in rows),
        "generation_seconds": round(sum(r.get("seconds") or 0 for r in rows), 3),
        "unknown_cost_requests": sum(
            r.get("input_tokens") is None or r.get("output_tokens") is None
            for r in rows
        ),
        "includes_failed_responses": True,
        "historical_result_reuse_counted_as_inference": False,
    }
