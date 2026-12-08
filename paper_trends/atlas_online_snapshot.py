"""Materialize the classified edition, validate it, and describe bibliographic coverage."""

from __future__ import annotations

import csv
import json
import shutil
import sqlite3
import tempfile
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import numpy as np

from .atlas_journals import sources, today
from .atlas_online_edition import baseline, frozen_classifier
from .atlas_store import ATLAS
from .common import digest, now, open_readonly, read_json, write_json


def freeze_coverage(folder, stage):
    conference_dir = folder / "conferences/editions"
    conf = [read_json(p) for p in sorted(conference_dir.glob("*.json"))]
    sync = []
    if (folder / "journals.sqlite").exists():
        with closing(open_readonly(folder / "journals.sqlite")) as db:
            sync = [
                dict(r)
                for r in db.execute("""select provider,venue,year,window,seen,expected,
                         complete,error,checked from sync order by checked""")
            ]
    write_json(
        stage / "sources.json",
        {"checked": now(), "conferences": conf, "journals": sync},
    )


def coverages(folder, stage, volumes, previous):
    frozen = read_json(stage / "sources.json")
    conf = {(v["venue"], v["year"]): v for v in frozen["conferences"]}
    reports = defaultdict(dict)
    for row in frozen["journals"]:
        # Small daily index windows do not certify a complete publication year.
        if row["window"].startswith(("backfill:", "toc:", "dblp-")):
            reports[row["venue"], row["year"]][row["provider"]] = row
    audit = {(v["venue"], v["year"]): v for v in read_json(stage / "audit.json")}
    registry = sources()
    keys = set(volumes) | set(conf) | set(audit)
    for name, s in registry.items():
        keys.update(
            (name, year) for year in range(max(2017, s["start"]), today().year + 1)
        )
    result = []
    for key in sorted(keys):
        venue, year = key
        counts = audit.get(key, {})
        r = {
            "venue": venue,
            "year": year,
            "papers": volumes.get(key, 0),
            "matched_local": counts.get("existing", 0),
            "added_by_source": counts.get("added", 0),
            "outside_focus": counts.get("outside_focus", 0),
            "excluded_type": counts.get("excluded_type", 0),
            "checked": frozen["checked"],
        }
        if key in conf:
            c = conf[key]
            r.update(
                scope="会议分卷",
                status=c["status"],
                official=c["source_url"],
                catalogue_candidates=c.get("candidates"),
                catalogue_in_scope=c.get("included"),
                catalogue_exclusions=c.get("exclusions", {}),
                other_sources=c.get("additional_sources", []),
            )
            for field in (
                "official_live",
                "dblp_check",
                "evidence_kind",
                "source_checked_at",
                "last_refresh_error",
            ):
                if field in c:
                    r[field] = c[field]
        elif venue in registry:
            s = registry[venue]
            measures = reports[key]
            confirmed = [p for p, v in measures.items() if v["complete"] and v["seen"]]
            if "Publisher TOC" in confirmed:
                status = "已遍历出版方年度目录"
            elif "Crossref" in confirmed:
                status = "已遍历出版方登记题录"
            elif "Europe PMC" in confirmed or "DBLP" in confirmed:
                status = "已遍历书目索引"
            elif counts:
                status = "已收录部分题录，年度目录待核"
            else:
                status = "等待目录核对"
            r.update(
                scope="全刊研究及综述"
                if s["scope"] == "full"
                else "AI 与机器人相关研究及综述",
                status=status,
                official=s["official"],
                providers=measures,
            )
        else:
            r.update(
                scope="原论文库", status=previous.get(key, "本库收录"), official=""
            )
        result.append(r)
    return result


def save_coverage(out, rows, base_size, total):
    write_json(
        out / "coverage.json",
        dict(checked=now(), baseline=base_size, total=total, volumes=rows),
    )
    with (out / "coverage.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "来源",
                "年份",
                "网页归属篇数",
                "范围",
                "年度目录核对",
                "官网或权威清单",
                "对应原库",
                "来源匹配的新论文",
                "综合刊主题外",
                "文体排除",
                "来源目录候选",
                "来源目录纳入",
                "来源核对详情",
            ]
        )
        for r in rows:
            w.writerow(
                [
                    r[k]
                    for k in (
                        "venue",
                        "year",
                        "papers",
                        "scope",
                        "status",
                        "official",
                        "matched_local",
                        "added_by_source",
                        "outside_focus",
                        "excluded_type",
                    )
                ]
                + [
                    r.get("catalogue_candidates", ""),
                    r.get("catalogue_in_scope", ""),
                    json.dumps(
                        {
                            "来源": r.get("providers", r.get("other_sources", [])),
                            **(
                                {"逐篇复核的轨道": r["verified_tracks"]}
                                if r.get("verified_tracks")
                                else {}
                            ),
                        },
                        ensure_ascii=False,
                    ),
                ]
            )


def materialize(folder, stage):
    base_info = stage / "base.json"
    base = (
        ATLAS / read_json(base_info)["generation"]
        if base_info.exists()
        else baseline(folder)
    )
    if (stage / "validated.json").exists():
        ready = Path(read_json(stage / "validated.json")["snapshot"])
        if (ready / "manifest.json").exists():
            return ready
    if not (stage / "sources.json").exists():
        freeze_coverage(folder, stage)
    *_, version = frozen_classifier(folder, base)
    root = folder / "editions"
    root.mkdir(exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=".build-", dir=root))
    generation = "edition-" + str(time.time_ns())
    original = read_json(base / "manifest.json")
    old_count = original["total"]
    shutil.copyfile(base / "taxonomy.json", out / "taxonomy.json")
    shutil.copyfile(base / "atlas.sqlite", out / "atlas.sqlite")
    with closing(
        sqlite3.connect(
            (out / "atlas.sqlite").resolve().as_uri() + "?mode=rw", uri=True
        )
    ) as db:
        db.row_factory = sqlite3.Row
        # This database is assembled in a private, disposable directory. Only validated editions are renamed into place.
        db.executescript(
            "pragma journal_mode=off; pragma synchronous=off; pragma cache_size=-180000; pragma temp_store=memory;"
        )
        db.execute("pragma foreign_keys=on")
        db.execute(
            "attach database ? as stage",
            ((stage / "candidates.sqlite").resolve().as_uri() + "?mode=ro",),
        )
        db.execute(
            "attach database ? as labels",
            ((folder / "online-labels.sqlite").resolve().as_uri() + "?mode=ro",),
        )
        missing = db.execute(
            """select count(*) from stage.selected s left join labels.labels l on l.sig=s.sig and l.version=?
                       where s.reclass=1 and l.sig is null""",
            (version,),
        ).fetchone()[0]
        if missing:
            raise ValueError(f"{missing} classified papers still pending")
        count = (
            db.execute("select count(*) from stage.selected where base=0").fetchone()[0]
            + old_count
        )
        previous = {
            (r[0], r[1]): r[2]
            for r in db.execute("select venue,year,coverage from volumes")
        }
        for field in ("open_url", "article_kind", "evidence_source"):
            db.execute(
                f"alter table papers add column {field} text not null default ''"
            )
        # Old ordinals are also index positions in the vector matrix.
        db.execute("""create temp table imported as select s.*,coalesce(p.ordinal,-1) as ordinal
                      from stage.selected s left join papers p on p.id=s.id""")
        db.execute("create unique index temp.import_id on imported(id)")
        db.execute(
            """with numbered as (select id,? - 1 + row_number() over(order by id) v from imported where base=0)
                     update imported set ordinal=n.v from numbered n where imported.id=n.id""",
            (old_count,),
        )
        columns = (
            "title",
            "abstract",
            "year",
            "venue",
            "authors",
            "url",
            "doi",
            "arxiv",
            "text_kind",
            "track",
            "open_url",
            "article_kind",
            "evidence_source",
        )
        fields = ", ".join(f"{k}=json_extract(i.payload,'$.{k}')" for k in columns)
        db.execute(
            f"update papers set {fields} from imported i where i.base=1 and i.id=papers.id"
        )
        fields = ", ".join(f"json_extract(i.payload,'$.{k}')" for k in columns)
        db.execute(
            f"""insert into papers(ordinal,id,{",".join(columns)},pdf,scope_status,leaf,signal,evidence,score,margin,tags)
             select i.ordinal,i.id,{fields},'',coalesce(json_extract(i.payload,'$.scope_status'),'online_bibliography'),l.leaf,l.signal,l.evidence,l.score,l.margin,l.tags
             from imported i join labels.labels l on i.sig=l.sig and l.version=? where i.base=0""",
            (version,),
        )
        db.execute(
            """update papers set leaf=l.leaf,signal=l.signal,evidence=l.evidence,score=l.score,margin=l.margin,tags=l.tags
             from imported i join labels.labels l on i.sig=l.sig and l.version=?
             where i.base=1 and i.reclass=1 and i.id=papers.id""",
            (version,),
        )
        db.execute(
            "insert into sources(source,source_id,paper_id) select source,source_id,id from stage.linked"
        )
        if db.execute(
            "select 1 from stage.sqlite_master where name='local_files'"
        ).fetchone():
            db.execute("""insert into files(path,paper_id,sha) select f.path,f.id,f.sha from stage.local_files f
                       where not exists(select 1 from files old where old.path=f.path)""")
            db.execute("""update papers set pdf=f.path from (select id,min(path) as path from stage.local_files group by id) f
                       where papers.id=f.id and coalesce(papers.pdf,'')=''""")
        db.execute("insert into search_fts(search_fts) values('rebuild')")
        from .atlas_journal_fields import extend
        journal_taxonomy = extend(db, out, base, version)
        db.execute("delete from totals")
        db.execute("""insert into totals select p.venue,p.year,t.node,count(*) from papers p join paths t on t.leaf=p.leaf
                     group by p.venue,p.year,t.node""")
        volumes = {
            (r[0], r[1]): r[2]
            for r in db.execute("select venue,year,n from totals where node='root'")
        }
        coverage = coverages(folder, stage, volumes, previous)
        db.execute("delete from volumes")
        db.executemany(
            "insert into volumes values(?,?,?,?)",
            (
                (r["venue"], r["year"], r["papers"], r["status"])
                for r in coverage
                if r["papers"]
            ),
        )
        if (
            sum(volumes.values()) != count
            or db.execute("select count(distinct ordinal) from papers").fetchone()[0]
            != count
        ):
            raise ValueError("invalid count or ordinals")
        bad = db.execute("""select count(*) from totals t join nodes n on n.id=t.node and n.level<3
               where t.n<>(select coalesce(sum(c.n),0) from nodes k join totals c on c.node=k.id
                         and c.venue=t.venue and c.year=t.year where k.parent=t.node)""").fetchone()[
            0
        ]
        dangling = db.execute(
            "select count(*) from sources s left join papers p on s.paper_id=p.id where p.id is null"
        ).fetchone()[0]
        if (
            bad
            or dangling
            or db.execute("pragma foreign_key_check").fetchone()
            or db.execute("pragma quick_check").fetchone()[0] != "ok"
        ):
            raise ValueError("broken paper, bibliography or topic path in edition")
        old_vec = np.load(base / "vectors.npy", mmap_mode="r")
        mat = np.lib.format.open_memmap(
            out / "vectors.npy",
            mode="w+",
            dtype=old_vec.dtype,
            shape=(count, old_vec.shape[1]),
        )
        mat[:old_count] = old_vec
        n_vec = 0
        for i, v in db.execute(
            """select i.ordinal,l.vector from imported i join labels.labels l on i.sig=l.sig
                             and l.version=? where i.reclass=1 order by i.ordinal""",
            (version,),
        ):
            vec = np.frombuffer(v, dtype="<f4")
            if not np.isfinite(vec).all():
                raise ValueError("invalid embedding")
            mat[i] = vec
            n_vec += 1
        mat.flush()
        del mat, old_vec
        vectors = dict(
            original["vectors"],
            total=count,
            encoded=n_vec,
            fingerprint=digest([version, generation, count]),
        )
        write_json(out / "vectors.json", vectors)
        save_coverage(out, coverage, old_count, count)
        signals = dict(db.execute("select signal,count(*) from papers group by signal"))
        texts = dict(
            db.execute("select text_kind,count(*) from papers group by text_kind")
        )
        db.execute("analyze main")
        db.commit()

        def scalar(q):
            return db.execute(q).fetchone()[0]

        manifest = dict(
            original,
            generation=generation,
            updated=now(),
            snapshot=now(),
            unique=count,
            total=count,
            classified=count,
            online_added=count - old_count,
            baseline=base.name,
            baseline_total=old_count,
            source_rows=scalar("select count(*) from sources"),
            pdfs=scalar("select count(*) from papers where pdf<>''"),
            volumes=len(volumes),
            leaves=scalar("select count(distinct leaf) from papers"),
            domains=scalar(
                "select count(distinct node) from totals join nodes on node=id where level=1"
            ),
            tasks=scalar(
                "select count(distinct node) from totals join nodes on node=id where level=2"
            ),
            broken_paths=bad,
            unlinked_sources=dangling,
            unassigned=0,
            text_kinds=texts,
            signals=signals,
            vectors=vectors,
            sources=dict(
                db.execute("select source,count(*) from sources group by source")
            ),
            linked_files=scalar("select count(*) from files"),
            physical_files=original["physical_files"]
            + scalar("select count(*) from files")
            - original["linked_files"],
            open_links=scalar("select count(*) from papers where open_url<>''"),
            source_count=scalar("select count(distinct venue) from volumes"),
        )
    if journal_taxonomy:
        manifest["taxonomy"] = journal_taxonomy
    write_json(out / "manifest.json", manifest)
    final = root / generation
    out.rename(final)
    write_json(stage / "validated.json", {"snapshot": str(final), "total": count})
    print("Validated", count, "papers in", final, flush=True)
    return final
