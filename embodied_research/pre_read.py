"""Resumable model calls with input budgets and evidence validation."""

import json
import os
import time
from pathlib import Path
from . import core

VERSION = "atlas-read-v1"


class InputBudgetError(ValueError):
    pass


class GenerationValidationError(ValueError):
    def __init__(self, message, issue):
        super().__init__(message)
        self.issue = issue


def read(path, default=None):
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else default


def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def step(
    generator, directory, label, messages, budget, validator, repair_instruction=None
):
    """Source-versioned compact checkpoints, with all attempts in the usage ledger."""
    from .cards import parse_json_answer

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (label + ".validated.json")
    fingerprint = core.digest(
        [VERSION, "atlas-evidence-v1", generator.identity, messages, budget]
    )
    if repair_instruction:
        fingerprint = core.digest([fingerprint, repair_instruction])
    previous = read(path)
    if (
        previous
        and previous.get("input_hash") == fingerprint
        and previous.get("complete")
    ):
        if (
            previous.get("value_sha256")
            and core.digest(previous["value"]) != previous["value_sha256"]
        ):
            raise ValueError("Validated checkpoint content changed: " + str(path))
        return previous["value"], previous
    error = None
    failures = []
    for attempt in range(2):
        input_limit = core.config().get("quantized_input_tokens", 5600)
        live_context = getattr(generator, "context_tokens", 8192)
        actual = messages
        requested = budget + (256 if attempt else 0)
        if error:
            for length in [180, 80, 0]:
                candidate = [
                    *messages,
                    {
                        "role": "user",
                        "content": (
                            repair_instruction
                            or "只修复结构和证据编号，不新增事实。上次错误："
                        )
                        + str(error)[:length],
                    },
                ]
                count = len(generator.input_ids(candidate))
                if count <= input_limit and count + budget <= live_context:
                    actual = candidate
                    break
            else:
                raise InputBudgetError(
                    "Format-repair instruction does not fit the input/output context; repack this batch"
                )
        count = len(generator.input_ids(actual))
        if count > input_limit or count + budget > live_context:
            raise InputBudgetError(
                f"Input/output budget exceeded: input={count}, output={budget}, input_limit={input_limit}, live_context={live_context}"
            )
        requested = min(requested, live_context - count)
        with core.resource_lock():
            response = generator.generate(actual, max_tokens=requested)
        try:
            if not response["complete"]:
                raise ValueError("Incomplete local model response")
            raw = parse_json_answer(response["answer"])
            if not isinstance(raw, dict):
                raise ValueError("JSON root must be an object")
            value = validator(raw)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
            error = exc
            failure = (
                directory
                / "failures"
                / f"{label}-{time.time_ns()}-attempt-{attempt + 1}.json"
            )
            diagnostic = {
                "validation_error": str(exc),
                "input_hash": fingerprint,
                "at": core.now(),
            }
            diagnostic.update(messages=actual, response=response)
            core.atomic_json(failure, diagnostic)
            failures.append(str(failure))
            continue
        checkpoint = {
            "version": VERSION,
            "input_hash": fingerprint,
            "actual_input_sha256": core.digest(actual),
            "answer_sha256": core.digest(response["answer"]),
            "model": generator.identity,
            "complete": True,
            "value": value,
            "value_sha256": core.digest(value),
            "at": core.now(),
            "metrics": {
                k: response.get(k) for k in ["seconds", "input_tokens", "output_tokens"]
            },
            "retention": "validated checkpoints; no claim that raw question/answer was retained",
        }
        core.atomic_json(path, checkpoint)
        return value, checkpoint
    message = f"{label}: failed two format attempts: {error}"
    raise GenerationValidationError(
        message,
        {
            "kind": "model_output_validation",
            "step": label,
            "failure_artifacts": failures,
            "validation_type": type(error).__name__,
            "at": core.now(),
        },
    ) from error
