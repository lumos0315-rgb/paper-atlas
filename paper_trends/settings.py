"""Configuration shared by the catalogue and research service."""

import json
import os
from functools import lru_cache
from pathlib import Path

from .common import RUNS


@lru_cache(maxsize=1)
def settings():
    models = RUNS / "models"
    values = {
        "quantized_url": "http://127.0.0.1:8080",
        "quantized_input_tokens": 5600,
        "embedding_model": str(models / "Qwen3-Embedding-0.6B"),
        "embedding_revision": "Qwen3-Embedding-0.6B",
        "reranker_model": str(models / "Qwen3-Reranker-0.6B"),
        "embedding_threads": 4,
        "embedding_batch": 8,
    }
    if path := os.environ.get("PAPER_ATLAS_CONFIG"):
        with Path(path).expanduser().open(encoding="utf-8") as source:
            overrides = json.load(source)
        if not isinstance(overrides, dict):
            raise ValueError("PAPER_ATLAS_CONFIG must point to a JSON object")
        values.update(overrides)
    for key, name in (
        ("quantized_url", "PAPER_ATLAS_QWEN_URL"),
        ("research_codex_model", "PAPER_ATLAS_REVIEW_MODEL"),
        ("embedding_model", "PAPER_ATLAS_EMBEDDING_MODEL"),
        ("embedding_revision", "PAPER_ATLAS_EMBEDDING_REVISION"),
        ("reranker_model", "PAPER_ATLAS_RERANKER_MODEL"),
    ):
        if value := os.environ.get(name):
            values[key] = value
    return values
