"""Apply publisher-confirmed identities to legacy records that lacked bibliographic links."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

import numpy as np

from .atlas_bibliography import public_url, open_full_text_url
from .atlas_online_edition import embed, labels_db
from .atlas_online_snapshot import save_coverage
from .common import ROOT, digest, now, read_json, write_json

REPAIRS = ROOT / "assets/atlas-reviewed-links.tsv"
KINDS = {
    "journal_abstract_reprint": "期刊轨道再版摘要",
    "doctoral_consortium": "博士生论坛",
    "student_abstract": "学生摘要与海报",
    "new_faculty_highlight": "新教师研究报告",
    "undergraduate_consortium": "本科生论坛",
    "preprint": "预印本",
    "conference_paper": "research",
    "conference_article": "research",
    "journal_article": "research",
    "journal_paper": "research",
}


def apply_verified(snapshot, folder):
    manifest = read_json(snapshot / "manifest.json")
    if not REPAIRS.is_file():
        return snapshot
    signature = hashlib.sha256(REPAIRS.read_bytes()).hexdigest()
    if manifest.get("reviewed_links_digest") == signature:
        return snapshot
    with REPAIRS.open(encoding="utf-8-sig") as source:
        fixes = list(csv.DictReader(source, delimiter="\t"))
    if not fixes:
        return snapshot
    out = Path(tempfile.mkdtemp(prefix=".links-", dir=snapshot.parent))
    generation = "edition-" + str(time.time_ns())
    shutil.copyfile(snapshot / "atlas.sqlite", out / "atlas.sqlite")
    os.link(snapshot / "taxonomy.json", out / "taxonomy.json")
    coverage = read_json(snapshot / "coverage.json")["volumes"]
    affected = Counter()
    special = defaultdict(Counter)
    changed = {}
    removed = set()
    corrections = 0
    with closing(sqlite3.connect(out / "atlas.sqlite")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""pragma journal_mode=off; pragma synchronous=off; pragma temp_store=memory;
           pragma cache_size=-160000; create table if not exists paper_aliases(id text primary key,canonical text not null);""")
        for f in fixes:
            row = db.execute("select * from papers where id=?", (f["id"],)).fetchone()
            if row is None:
                continue
            doi = (f.get("doi") or row["doi"] or "").strip().lower()
            link = public_url(f.get("landing") or row["url"], doi, row["arxiv"])
            oa = open_full_text_url(f.get("open_url") or row["open_url"])
            if not link:
                raise ValueError(
                    "An identified paper lacks a verified publisher or archive URL"
                )
            target = f.get("duplicate_id") or ""
            if target == row["id"]:
                target = ""
            canonical = (
                db.execute("select * from papers where id=?", (target,)).fetchone()
                if target
                else None
            )
            if target and canonical is None:
                raise ValueError("Missing canonical paper " + target)
            if canonical is not None:
                if not f.get("duplicate_basis"):
                    raise ValueError("Missing evidence for duplicate " + f["id"])
                if doi and canonical["doi"] and canonical["doi"].lower() != doi:
                    raise ValueError("Conflicting DOI for duplicate " + f["id"])
                doi = doi or canonical["doi"] or ""
                db.execute(
                    "insert or replace into paper_aliases values(?,?)",
                    (row["id"], target),
                )
                db.execute(
                    "update sources set paper_id=? where paper_id=?",
                    (target, row["id"]),
                )
                db.execute(
                    "update files set paper_id=? where paper_id=?", (target, row["id"])
                )
                if row["pdf"] and not canonical["pdf"]:
                    db.execute(
                        "update papers set pdf=? where id=?", (row["pdf"], target)
                    )
                removed.add(row["ordinal"])
                affected[row["venue"], row["year"]] += 1
                db.execute("delete from papers where id=?", (row["id"],))
                row = canonical
            title = f.get("title") or row["title"]
            venue = f.get("venue") or row["venue"]
            year = int(f.get("year") or row["year"])
            if not 1900 <= year <= 2100:
                raise ValueError("Invalid bibliographic year")
            raw_kind = (
                f.get("article_kind") or f.get("article_type") or row["article_kind"]
            )
            kind = KINDS.get(raw_kind, raw_kind)
            author_value = row["authors"]
            if f.get("authors"):
                author_line = f["authors"]
                author_value = json.dumps(
                    [
                        a.strip()
                        for a in re.split(
                            ";" if ";" in author_line else r",\s+", author_line
                        )
                        if a.strip()
                    ],
                    ensure_ascii=False,
                )
            detail = " + ".join(
                sorted(
                    set(filter(None, (row["evidence_source"] or "").split(" + ")))
                    | {"出版页逐篇复核"}
                )
            )
            db.execute(
                """update papers set url=?,doi=?,open_url=?,title=?,authors=?,venue=?,year=?,track=?,
                          article_kind=?,evidence_source=? where id=?""",
                (
                    link,
                    doi,
                    oa or row["open_url"],
                    title,
                    author_value,
                    venue,
                    year,
                    f.get("track") or row["track"],
                    kind,
                    detail,
                    row["id"],
                ),
            )
            db.execute(
                """insert into sources select '出版页逐篇复核',?,? where not exists(
                      select 1 from sources where source='出版页逐篇复核' and source_id=? and paper_id=?)""",
                (link, row["id"], link, row["id"]),
            )
            if row["title"] != title:
                text = {
                    "title": title,
                    "abstract": row["abstract"],
                    "text_kind": row["text_kind"],
                }
                changed[row["id"]] = (
                    digest([title, row["abstract"], row["text_kind"]]),
                    text,
                )
            affected[venue, year] += 1
            corrections += 1
            if venue == "AAAI" and f.get("track"):
                special[venue, year][kind] += 1
        vectors = read_json(snapshot / "vectors.json")
        data = np.load(snapshot / "vectors.npy", mmap_mode="r")
        count = len(data) - len(removed)
        if removed or changed:
            matrix = np.lib.format.open_memmap(
                out / "vectors.npy",
                mode="w+",
                dtype=data.dtype,
                shape=(count, data.shape[1]),
            )
            matrix[:] = data[:count]
            gaps = sorted(i for i in removed if i < count)
            tail = [i for i in range(count, len(data)) if i not in removed]
            for gap, old in zip(gaps, tail, strict=True):
                db.execute("update papers set ordinal=? where ordinal=?", (gap, old))
                matrix[gap] = data[old]
            if changed:
                with tempfile.TemporaryDirectory(dir=folder) as tmp:
                    staged = Path(tmp)
                    with closing(
                        sqlite3.connect(staged / "candidates.sqlite")
                    ) as entries:
                        entries.execute(
                            "create table selected(sig text,reclass integer,payload text)"
                        )
                        entries.executemany(
                            "insert into selected values(?,1,?)",
                            [
                                (sig, json.dumps(t, ensure_ascii=False))
                                for sig, t in changed.values()
                            ],
                        )
                        entries.commit()
                    version = embed(folder, staged)
                with closing(labels_db(folder)) as cache:
                    for ident, (sig, _) in changed.items():
                        label = cache.execute(
                            "select leaf,signal,evidence,score,margin,tags,vector from labels where version=? and sig=?",
                            (version, sig),
                        ).fetchone()
                        db.execute(
                            "update papers set leaf=?,signal=?,evidence=?,score=?,margin=?,tags=? where id=?",
                            (*label[:6], ident),
                        )
                        ordinal = db.execute(
                            "select ordinal from papers where id=?", (ident,)
                        ).fetchone()[0]
                        matrix[ordinal] = np.frombuffer(label[6], dtype="<f4")
            matrix.flush()
            del matrix
            db.execute("insert into search_fts(search_fts) values('rebuild')")
            vectors.update(
                total=count,
                fingerprint=digest([vectors["fingerprint"], signature, count]),
            )
        else:
            os.link(snapshot / "vectors.npy", out / "vectors.npy")
        del data
        db.execute("delete from totals")
        db.execute("""insert into totals select p.venue,p.year,t.node,count(*) from papers p join paths t on t.leaf=p.leaf
                     group by p.venue,p.year,t.node""")
        tally = {
            (r[0], r[1]): r[2]
            for r in db.execute("select venue,year,n from totals where node='root'")
        }
        index = {(r["venue"], r["year"]): r for r in coverage}
        for venue, year in tally:
            index.setdefault(
                (venue, year),
                dict(
                    venue=venue,
                    year=year,
                    scope="出版目录逐篇核实",
                    status="已核实所列论文，年度范围待核",
                    official="",
                    matched_local=0,
                    added_by_source=0,
                    outside_focus=0,
                    excluded_type=0,
                ),
            )
        for key, r in index.items():
            r["papers"] = tally.get(key, 0)
            if key in affected:
                r["verified_link_records"] = affected[key]
            if key in special:
                r["verified_tracks"] = dict(special[key])
                r["status"] += (
                    "；含原库另存的 "
                    + str(sum(special[key].values()))
                    + " 条特别轨道摘要或报告"
                )
        db.execute("delete from volumes")
        db.executemany(
            "insert into volumes values(?,?,?,?)",
            [
                (r["venue"], r["year"], r["papers"], r["status"])
                for r in index.values()
                if r["papers"]
            ],
        )
        if (
            sum(tally.values()) != count
            or db.execute("pragma foreign_key_check").fetchone()
            or db.execute("pragma quick_check").fetchone()[0] != "ok"
        ):
            raise ValueError("Bibliographic reconciliation failed")
        db.commit()
        manifest.update(
            generation=generation,
            updated=now(),
            total=count,
            unique=count,
            classified=count,
            online_added=count - manifest["baseline_total"],
            reviewed_links_digest=signature,
            reviewed_links=corrections,
            reconciled_duplicates=len(removed),
            volumes=len(tally),
            source_count=len({v for v, _ in tally}),
            source_rows=db.execute("select count(*) from sources").fetchone()[0],
            pdfs=db.execute("select count(*) from papers where pdf<>''").fetchone()[0],
            open_links=db.execute(
                "select count(*) from papers where open_url<>''"
            ).fetchone()[0],
            leaves=db.execute("select count(distinct leaf) from papers").fetchone()[0],
            domains=db.execute(
                "select count(distinct node) from totals join nodes on id=node where level=1"
            ).fetchone()[0],
            tasks=db.execute(
                "select count(distinct node) from totals join nodes on id=node where level=2"
            ).fetchone()[0],
            signals=dict(
                db.execute("select signal,count(*) from papers group by signal")
            ),
            text_kinds=dict(
                db.execute("select text_kind,count(*) from papers group by text_kind")
            ),
            sources=dict(
                db.execute("select source,count(*) from sources group by source")
            ),
            vectors=vectors,
        )
    save_coverage(
        out, [r for _, r in sorted(index.items())], manifest["baseline_total"], count
    )
    write_json(out / "vectors.json", vectors)
    write_json(out / "manifest.json", manifest)
    target = snapshot.parent / generation
    out.rename(target)
    print(
        "Checked source links",
        corrections,
        "aliases",
        len(removed),
        "papers",
        count,
        flush=True,
    )
    return target
