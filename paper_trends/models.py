"""Use the existing loopback Qwen service and versioned catalogue embeddings."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .common import (
    CATALOG_INDEX,
    RESEARCH,
    SEED,
    digest,
    model_slot,
    open_readonly,
    read_json,
)


class ModelUnavailable(RuntimeError):
    pass


class ModelReplyError(ValueError):
    pass


def model_configuration() -> dict:
    from .settings import settings

    cfg = settings()
    return {
        "url": cfg["quantized_url"],
        "embedding_revision": cfg["embedding_revision"],
        "embedding_model": cfg["embedding_model"],
    }


def get_model_manifest() -> dict:
    from embodied_research.generation import LocalGenerator

    return LocalGenerator().identity


class LocalQwen:
    def __init__(self, run: Path):
        from embodied_research.generation import LocalGenerator

        self.run = run
        self.generator = LocalGenerator()
        self.url = self.generator.base
        self.opener = self.generator.opener
        self.model = self.generator.identity["model"]
        self.manifest = self.generator.identity
        self.context = self.generator.context_tokens
        self.db = sqlite3.connect(run / "model-cache.sqlite3")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS replies(key TEXT PRIMARY KEY, reply TEXT NOT NULL)"
        )

    def api(self, endpoint, payload=None):
        binary = (
            json.dumps(payload, ensure_ascii=False).encode()
            if payload is not None
            else None
        )
        request = urllib.request.Request(
            self.url + "/" + endpoint,
            data=binary,
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=180 if payload else 5) as stream:
                return json.load(stream)
        except urllib.error.HTTPError as error:
            if error.code in (400, 422):
                raise ModelReplyError(
                    f"Qwen 输入校验失败 {error.code}: {error.read(500).decode(errors='replace')}"
                ) from error
            raise ModelUnavailable(f"本地 Qwen 返回 HTTP {error.code}") from error
        except (OSError, ValueError) as error:
            raise ModelUnavailable(f"本地 Qwen 不可用: {error}") from error

    def clip(self, value: str, tokens: int) -> str:
        ids = self.generator.tokenize(value)
        if len(ids) <= tokens:
            return value
        return self.generator.api("detokenize", {"tokens": ids[:tokens]})["content"]

    def record(self, entry: dict) -> None:
        with (self.run / "model-usage.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def ask(self, stage: str, system: str, content, schema: dict, max_tokens: int):
        user = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
        total = (
            len(self.generator.tokenize(system))
            + len(self.generator.tokenize(user))
            + max_tokens
            + 120
        )
        if total >= self.context:
            raise ModelReplyError(f"输入超出本地模型窗口 {total}/{self.context}")
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        key = digest([self.manifest, messages, schema, max_tokens, self.context])
        old = self.db.execute(
            "SELECT reply FROM replies WHERE key=?", (key,)
        ).fetchone()
        if old:
            return json.loads(old[0])
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0,
            "seed": SEED,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "paper_trends", "schema": schema},
            },
        }
        with model_slot():
            started = time.monotonic()
            try:
                response = self.api("v1/chat/completions", payload)
            except (ModelUnavailable, ModelReplyError) as error:
                self.record(
                    {
                        "stage": stage,
                        "seconds": round(time.monotonic() - started, 3),
                        "error": str(error),
                    }
                )
                raise
        choice = response["choices"][0]
        raw = choice["message"].get("content") or ""
        self.record(
            {
                "stage": stage,
                "seconds": round(time.monotonic() - started, 3),
                "usage": response.get("usage"),
                "stop": choice["finish_reason"],
            }
        )
        try:
            if choice["finish_reason"] != "stop":
                raise ValueError("输出长度达到上限")
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("期望 JSON 对象")
        except ValueError as error:
            raise ModelReplyError(f"本地 Qwen 未给出完整结果: {error}") from error
        self.db.execute("INSERT OR REPLACE INTO replies VALUES (?,?)", (key, raw))
        self.db.commit()
        return value

    def close(self) -> None:
        self.db.close()


class Embeddings:
    def __init__(self):
        self.cfg = model_configuration()
        self.encoder = None

    def encode(self, texts):
        import numpy as np

        if not texts:
            return np.empty((0, 1024), dtype=np.float32)
        if self.encoder is None:
            from embodied_research.vectors import Encoder

            with model_slot():
                self.encoder = Encoder("auto")
        blocks = []
        for i in range(0, len(texts), 64):
            with model_slot():
                # This encoder's query mode is tuned for robotics. The ordinary
                # document encoder is suitable for the full archive.
                blocks.append(self.encoder.encode(texts[i : i + 64]))
        return np.concatenate(blocks)

    def existing_vectors(self, rows):
        import faiss
        import numpy as np

        pointer = CATALOG_INDEX
        if not pointer.is_file():
            return {}, None
        manifest = read_json(pointer)
        if (
            manifest["kind"] != "catalog"
            or manifest["embedding_revision"] != self.cfg["embedding_revision"]
        ):
            return {}, None
        if manifest["encoding"] != "max768-last-left-v1":
            return {}, None
        folder = pointer.parent / manifest["generation"]
        found = {}
        if (
            not (folder / "entries.sqlite3").is_file()
            or not (folder / "vectors.faiss").is_file()
        ):
            return {}, None
        connection = open_readonly(folder / "entries.sqlite3")
        try:
            wanted = {
                row["index_id"]: row
                for row in rows
                if row["index_id"] and row["index_text"] is not None
            }
            ids = list(wanted)
            for i in range(0, len(ids), 500):
                batch = ids[i : i + 500]
                marks = ",".join("?" for _ in batch)
                for hit in connection.execute(
                    f"SELECT key,ordinal,input_hash FROM entries WHERE key IN ({marks})",
                    batch,
                ):
                    row = wanted[hit["key"]]
                    expected = digest(
                        [
                            manifest["embedding_revision"],
                            manifest["encoding"],
                            row["index_text"],
                        ]
                    )
                    if expected == hit["input_hash"]:
                        found[row["id"]] = hit["ordinal"]
        finally:
            connection.close()
        if not found:
            return {}, manifest["generation"]
        index = faiss.read_index(str(folder / "vectors.faiss"))
        values = index.reconstruct_batch(
            np.asarray(list(found.values()), dtype=np.int64)
        )
        return dict(zip(found, values, strict=True)), manifest["generation"]

    def corpus(self, rows, run: Path, *, include_title_only: bool):
        import numpy as np

        vector_path = run / "vectors.npy"
        if vector_path.is_file():
            if not (run / "vector-info.json").is_file():
                vector_path.unlink()
            else:
                values = np.load(vector_path, allow_pickle=False)
                if values.shape == (len(rows), 1024):
                    return values, read_json(run / "vector-info.json")
                raise ValueError("缓存向量与冻结论文清单不一致")
        needed = (
            rows
            if include_title_only
            else [row for row in rows if row["text_kind"] != "title"]
        )
        reused, generation = self.existing_vectors(needed)
        missing = [row for row in needed if row["id"] not in reused]
        new = self.encode(
            [row["index_text"] or row["title"] + "\n" + row["text"] for row in missing]
        )
        mapping = {row["id"]: value for row, value in zip(missing, new, strict=True)}
        mapping.update(reused)
        blank = np.zeros(1024, dtype=np.float32)
        values = np.asarray(
            [mapping.get(row["id"], blank) for row in rows], dtype=np.float32
        )
        values /= np.maximum(np.linalg.norm(values, axis=1, keepdims=True), 1e-9)
        info = {
            "reused": len(reused),
            "new": len(missing),
            "index_generation": generation,
            "title_only_skipped": len(rows) - len(needed),
            "revision": self.cfg["embedding_revision"],
        }
        from .common import write_json

        write_json(run / "vector-info.json", info)
        trial = run / "vectors.partial"
        with trial.open("wb") as handle:
            np.save(handle, values, allow_pickle=False)
        trial.replace(vector_path)
        return values, info
