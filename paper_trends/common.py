from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import sysconfig
import tempfile
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


CHECKOUT = Path(__file__).resolve().parents[1]
SHARED = Path(sysconfig.get_path("data")) / "share/paper-atlas"
ROOT = CHECKOUT if (CHECKOUT / "huggingface-space/build.py").is_file() else SHARED
RUNS = (
    Path(os.environ.get("PAPER_ATLAS_HOME", Path.home() / ".local/share/paper-atlas"))
    .expanduser()
    .resolve()
)
PAPER_ROOT = (
    Path(os.environ.get("PAPER_ATLAS_ARCHIVE", RUNS / "archive")).expanduser().resolve()
)
WORKSPACE = RUNS
RESEARCH = RUNS / "agent"
CATALOG_DB = RESEARCH / "data/corpus.sqlite3"
ARCHIVE_DB = PAPER_ROOT / ".state/archive.sqlite3"
DAILY_DB = PAPER_ROOT / "daily update/state.sqlite3"
CATALOG_INDEX = RESEARCH / "data/indexes/catalog-current.json"
FONT = ROOT / "assets/NotoSansCJKsc-Regular.otf"
SEED = 42
VERSION = "paper-trends-v2"


def now() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def one_line(value: str | None) -> str:
    return " ".join(unicodedata.normalize("NFKC", value or "").split())


def normal_key(value: str | None) -> str:
    return re.sub(r"[\W_]+", "", one_line(value).casefold())


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_text(path: Path, value: str) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=path.name + ".",
        delete=False,
    ) as stream:
        partial = Path(stream.name)
        try:
            stream.write(value)
            stream.close()
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)


def write_json(path: Path, value) -> None:
    write_text(
        path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )


def open_readonly(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=20)
    db.row_factory = sqlite3.Row
    return db


@contextmanager
def model_slot():
    # The established local reader, reranker, and encoder share this lock.
    folder = RESEARCH / "runtime"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "heavy.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


@contextmanager
def exclusive_run(folder: Path):
    with (folder / "run.lock").open("a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(
                f"该任务已在运行。用 status 查看 {folder.name}"
            ) from error
        yield
