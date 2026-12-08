"""Local llama.cpp inference, with the template and tokenizer of the running GGUF."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from . import core, task_usage


def model_url():
    url = core.config()["quantized_url"].rstrip("/")
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in {
        "127.0.0.1",
        "localhost",
        "::1",
    }:
        raise ValueError("Set PAPER_ATLAS_QWEN_URL to a local llama.cpp server")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Unexpected credentials or parameters in local model URL")
    return url


class LocalGenerator:
    def __init__(self):
        self.base = model_url()
        self.opener = build_opener(ProxyHandler({}))
        props = self.api("props")
        self.context_tokens = int(props["default_generation_settings"]["n_ctx"])
        file = Path(props.get("model_path") or "")
        alias = props.get("model_alias") or file.name
        if not alias:
            raise RuntimeError("The llama.cpp server did not identify its model")
        self.identity = {
            "backend": "local-llama.cpp",
            "model": alias,
            "filename": file.name,
            "engine": props.get("build_info"),
            "precision": props.get("model_ftype"),
            "context": self.context_tokens,
            "template_sha256": core.digest(props.get("chat_template", "")),
        }
        expected = os.environ.get("PAPER_ATLAS_GGUF_SHA256")
        if file.suffix.lower() == ".gguf" and file.is_file():
            stat = file.stat()
            key = core.digest([str(file.resolve()), stat.st_size, stat.st_mtime_ns])
            cache = core.ROOT / "runtime/weights" / (key + ".json")
            if cache.is_file():
                checksum = json.loads(cache.read_text())["sha256"]
            else:
                checksum = core.file_hash(file)
                core.atomic_json(cache, {"sha256": checksum})
            if expected and checksum.lower() != expected.lower():
                raise ValueError(
                    "The running GGUF does not match PAPER_ATLAS_GGUF_SHA256"
                )
            self.identity.update(
                sha256=checksum, bytes=stat.st_size, verification="local file"
            )
        elif expected:
            raise ValueError(
                "Cannot verify the expected checksum without access to the GGUF file"
            )
        else:
            self.identity.update(sha256="", bytes=None, verification="server metadata")
        self.identity["revision"] = self.identity["sha256"] or str(alias)
        self._cached_messages = None
        self._cached_ids = None

    def api(self, endpoint, payload=None, timeout=180):
        data = None if payload is None else json.dumps(payload).encode()
        request = Request(
            self.base + "/" + endpoint,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with self.opener.open(request, timeout=timeout) as response:
            result = json.load(response)
        if isinstance(result, dict) and "error" in result:
            raise RuntimeError(str(result["error"]))
        return result

    def tokenize(self, text, *, special=False):
        return self.api(
            "tokenize",
            {
                "content": text,
                "add_special": False,
                "parse_special": special,
            },
        )["tokens"]

    def input_ids(self, messages):
        key = core.digest(messages)
        if key != self._cached_messages:
            prompt = self.api(
                "apply-template",
                {
                    "messages": messages,
                    "add_generation_prompt": True,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            )["prompt"]
            ids = self.tokenize(prompt, special=True)
            self._cached_ids = ids
            self._cached_messages = key
        return self._cached_ids

    def generate(self, messages, max_tokens=800):
        ids = self.input_ids(messages)
        if len(ids) + max_tokens > self.context_tokens:
            raise ValueError(
                f"Input and output exceed the live context: {len(ids)} + {max_tokens}"
            )
        options = {
            "n_predict": max_tokens,
            "temperature": 0.0,
            "top_k": 0,
            "top_p": 1.0,
            "min_p": 0.0,
            "seed": 0,
            "repeat_penalty": 1.0,
            "presence_penalty": 0.0,
            "frequency_penalty": 0.0,
            "cache_prompt": False,
            "return_tokens": True,
            "stream": False,
        }
        started = time.monotonic()
        try:
            result = self.api("completion", {"prompt": ids, **options})
        except Exception as error:
            task_usage.record(
                {
                    "input_tokens": len(ids),
                    "seconds": time.monotonic() - started,
                    "complete": False,
                },
                error=error,
            )
            raise
        response = {
            "answer": result["content"],
            "input_tokens": len(ids),
            "output_tokens": result.get("timings", {}).get("predicted_n"),
            "seconds": time.monotonic() - started,
            "timings": result.get("timings", {}),
            "stop_type": result.get("stop_type"),
            "complete": result.get("stop_type") == "eos"
            and not result.get("truncated"),
            "model": self.identity,
            "settings": options,
            "at": core.now(),
        }
        task_usage.record(response)
        return response
