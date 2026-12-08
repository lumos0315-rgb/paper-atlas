"""Version-matched local Qwen embeddings in the inventory's stable paper order."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing

import faiss
import numpy as np

from .common import CATALOG_INDEX, digest, open_readonly, read_json, write_json
from .models import Embeddings, model_configuration


def prepare_vectors(folder, output, progress):
    config = model_configuration()
    enc = Embeddings()
    manifest = read_json(CATALOG_INDEX) if CATALOG_INDEX.is_file() else {}
    existing, positions = None, {}
    if (
        manifest.get("embedding_revision") == config["embedding_revision"]
        and manifest.get("encoding") == "max768-last-left-v1"
    ):
        where = CATALOG_INDEX.parent / manifest["generation"]
        with closing(open_readonly(where / "entries.sqlite3")) as index_db:
            positions = {
                r[0]: (r[1], r[2])
                for r in index_db.execute("select key,ordinal,input_hash from entries")
            }
        existing = faiss.read_index(str(where / "vectors.faiss"))
    cache = sqlite3.connect(folder / "vector-cache.sqlite")
    cache.execute("create table if not exists vectors(key text primary key, v blob)")
    counts = {"catalog": 0, "cache": 0, "encoded": 0}
    with closing(open_readonly(folder / "inventory.sqlite")) as inv:
        total = inv.execute("select count(*) from records").fetchone()[0]
        path = output / "vectors.npy"
        mat = np.lib.format.open_memmap(
            output / "vectors.partial", mode="w+", dtype="float32", shape=(total, 1024)
        )
        fingerprint = hashlib.sha256()
        query = inv.execute(
            "select id,title,abstract,catalog_key from records order by id"
        )
        last_progress = -10000
        for start in range(0, total, 768):
            rows = query.fetchmany(768)
            reused, fresh = [], []
            for i, r in enumerate(rows, start):
                raw = r["title"] + "\n" + r["abstract"]
                key = digest([config["embedding_revision"], "max768-last-left-v1", raw])
                fingerprint.update(r["id"].encode() + b"\x00" + key.encode())
                hit = positions.get(r["catalog_key"])
                if hit and key == hit[1]:
                    reused.append((i, hit[0]))
                    continue
                cached = cache.execute(
                    "select v from vectors where key=?", (key,)
                ).fetchone()
                if cached:
                    mat[i] = np.frombuffer(cached[0], dtype=np.float32)
                    counts["cache"] += 1
                else:
                    fresh.append((i, key, raw))
            if reused:
                mat[[i for i, _ in reused]] = existing.reconstruct_batch(
                    np.asarray([x for _, x in reused], dtype=np.int64)
                )
                counts["catalog"] += len(reused)
            if fresh:
                values = enc.encode([raw for _, _, raw in fresh])
                mat[[i for i, _, _ in fresh]] = values
                cache.executemany(
                    "insert or ignore into vectors values(?,?)",
                    (
                        (k, v.tobytes())
                        for (_, k, _), v in zip(fresh, values, strict=True)
                    ),
                )
                cache.commit()
                counts["encoded"] += len(fresh)
            if start - last_progress >= 12000:
                progress("vectors", done=start + len(rows), total=total, **counts)
                last_progress = start
        mat.flush()
        del mat
        (output / "vectors.partial").replace(path)
    cache.close()
    info = {
        **counts,
        "total": total,
        "fingerprint": fingerprint.hexdigest(),
        "revision": config["embedding_revision"],
    }
    write_json(output / "vectors.json", info)
    return info
