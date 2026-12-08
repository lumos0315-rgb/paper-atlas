"""Publish an internally consistent snapshot and expose the same counts to every view."""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, urlsplit

from .atlas_bibliography import author_names, doi_value, open_full_text_url, public_url
from .common import RUNS, now, open_readonly, read_json, write_json

ATLAS = RUNS / "atlas"
PAGE_SIZE = 20


def active_snapshot(archive=ATLAS):
    if archive == ATLAS and os.environ.get("PAPER_ATLAS_SNAPSHOT"):
        return Path(os.environ["PAPER_ATLAS_SNAPSHOT"]).expanduser().resolve()
    live = RUNS / "online-metadata/live.json"
    if archive == ATLAS and live.is_file():
        return Path(read_json(live)["snapshot"])
    return archive / read_json(archive / "current.json")["generation"]


COVERAGE = {
    "official_accepted_list_scope_checked": "已核对录用清单",
    "official_proceedings_index_checked": "已核对论文集目录",
    "official_proceedings_volumes_checked": "已核对论文集卷次",
    "official_programme_scope_checked": "已核对会议节目清单",
    "official_track_lists_checked": "已核对会议轨道清单",
    "official_programme_html_scope_unverified": "本库收录，节目范围待核",
    "publisher_deposited_metadata": "本库收录，来源为出版商元数据",
    "publisher_metadata_scope_needs_crosscheck": "本库收录，出版范围待核",
}
SCHEMA = """
create table nodes(id text primary key,parent text,label text not null,level integer not null,description text not null);
create table paths(leaf text not null,node text not null,primary key(leaf,node));
create index path_node on paths(node,leaf);
create table papers(ordinal integer primary key,id text unique not null,title text not null,abstract text not null,
 year integer not null,venue text not null,authors text,url text,doi text,arxiv text,pdf text,text_kind text,
 scope_status text,track text,leaf text not null references nodes(id),signal text not null,evidence text not null,score real,margin real,tags text not null);
create index paper_leaf on papers(leaf,ordinal);
create index paper_scope on papers(venue,year,leaf);
create index paper_year on papers(year,leaf);
create virtual table search_fts using fts5(title,abstract,content='papers',content_rowid='ordinal',tokenize='porter unicode61');
create table volumes(venue text,year integer,count integer,coverage text,primary key(venue,year));
create table totals(venue text,year integer,node text,n integer not null,primary key(venue,year,node));
create index total_node on totals(node,year,venue);
"""


def report_coverage(venue, stored):
    if venue == "预印本":
        return "本库收录的预印本"
    if venue == "出处待核":
        return "本库收录，正式出处待核"
    return COVERAGE.get(stored, "本库收录，全年覆盖尚未核对")


def safe_url(url):
    try:
        parsed = urlsplit(url or "")
        return (
            url
            if parsed.scheme in ("https", "http")
            and parsed.hostname
            and not parsed.username
            else ""
        )
    except ValueError:
        return ""


def publish(folder, out, progress):
    spec = read_json(out / "taxonomy.json")
    snap = read_json(folder / "inventory-info.json")
    if (out / "atlas.sqlite").is_file():
        manifest = read_json(out / "manifest.json")
        write_json(
            folder / "current.json",
            {"generation": out.name, "updated": manifest["updated"]},
        )
        return manifest
    path = out / "atlas.partial"
    if path.exists():
        path.unlink()
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=rwc", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        db.executescript(
            "pragma journal_mode=delete;pragma synchronous=normal;pragma foreign_keys=on;"
            + SCHEMA
        )
        db.execute(
            "attach database ? as inv",
            ((folder / "inventory.sqlite").resolve().as_uri() + "?mode=ro",),
        )
        db.execute(
            "attach database ? as a",
            ((out / "labels.sqlite").resolve().as_uri() + "?mode=ro",),
        )
        db.executemany(
            "insert into nodes values(:id,:parent,:label,:level,:description)",
            spec["nodes"],
        )
        nodes = {n["id"]: n for n in spec["nodes"]}
        for n in spec["nodes"]:
            if n["level"] == 3:
                parent = n["id"]
                while parent:
                    db.execute("insert into paths values(?,?)", (n["id"], parent))
                    parent = nodes[parent]["parent"]
        progress("publish", step="逐篇统计")
        tag_column = (
            "l.tags"
            if any(r[1] == "tags" for r in db.execute("pragma a.table_info(labels)"))
            else "'[]'"
        )
        db.execute(f"""insert into papers select row_number() over(order by r.id)-1,r.id,r.title,r.abstract,r.year,r.venue,
                   r.authors,r.url,r.doi,r.arxiv,r.pdf,r.text_kind,r.scope_status,r.track,l.leaf,l.signal,l.evidence,l.score,l.margin,{tag_column}
                   from inv.records r join a.labels l on l.id=r.id order by r.id""")
        db.executescript("""create table sources as select * from inv.sources;create index sources_paper on sources(paper_id);
                          create table files as select * from inv.files;create index files_paper on files(paper_id);""")
        db.execute("insert into search_fts(search_fts) values('rebuild')")
        db.execute("""insert into totals select p.venue,p.year,t.node,count(*) from papers p join paths t on t.leaf=p.leaf
                     group by p.venue,p.year,t.node""")
        for row in list(
            db.execute("""select t.venue,t.year,t.n,e.coverage from totals t left join inv.editions e
                               on t.venue=e.venue and t.year=e.year where t.node='root'""")
        ):
            db.execute(
                "insert into volumes values(?,?,?,?)",
                (row[0], row[1], row[2], report_coverage(row[0], row[3])),
            )
        total = db.execute("select count(*) from papers").fetchone()[0]
        unlinked = db.execute(
            "select count(*) from files f left join papers p on p.id=f.paper_id where p.id is null"
        ).fetchone()[0]
        unlinked_src = db.execute(
            "select count(*) from sources s left join papers p on p.id=s.paper_id where p.id is null"
        ).fetchone()[0]
        count_errors = db.execute("""select count(*) from totals t join nodes n on n.id=t.node and n.level<3 where
             t.n<>(select coalesce(sum(c.n),0) from nodes k join totals c on c.node=k.id and c.venue=t.venue and c.year=t.year where k.parent=t.node)""").fetchone()[
            0
        ]
        source_missing = db.execute(
            "select count(*) from inv.records i left join papers p on p.id=i.id where p.id is null"
        ).fetchone()[0]
        assert total == snap["unique"] and not any(
            [unlinked, unlinked_src, count_errors, source_missing]
        ), (total, snap, unlinked, unlinked_src, count_errors, source_missing)
        assert (
            snap["linked_files"]
            == db.execute("select count(*) from files").fetchone()[0]
        )
        assert len(list(db.execute("pragma foreign_key_check"))) == 0
        assert db.execute("pragma quick_check").fetchone()[0] == "ok"
        db.execute("analyze main")
        db.commit()

        def scalar(query):
            return db.execute(query).fetchone()[0]

        manifest = {
            **snap,
            "generation": out.name,
            "updated": now(),
            "total": total,
            "classified": total,
            "domains": scalar(
                "select count(distinct n.id) from totals t join nodes n on n.id=t.node where level=1"
            ),
            "tasks": scalar(
                "select count(distinct n.id) from totals t join nodes n on n.id=t.node where level=2"
            ),
            "leaves": scalar("select count(distinct leaf) from papers"),
            "pdfs": scalar("select count(*) from papers where pdf<>''"),
            "volumes": scalar("select count(*) from volumes"),
            "unassigned": source_missing,
            "broken_paths": count_errors,
            "unlinked_files": unlinked,
            "unlinked_sources": unlinked_src,
            "text_kinds": dict(
                db.execute("select text_kind,count(*) from papers group by text_kind")
            ),
            "signals": dict(
                db.execute("select signal,count(*) from papers group by signal")
            ),
            "taxonomy": {
                k: spec[k]
                for k in (
                    "version",
                    "curated",
                    "qwen_discovered",
                    "verified_examples",
                    "reused",
                )
                if k in spec
            },
            "vectors": read_json(out / "vectors.json"),
        }
        with (out / "papers.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "论文编号",
                    "题名",
                    "年份",
                    "刊会或来源",
                    "领域",
                    "任务",
                    "细主题",
                    "证据来源",
                    "归类信号",
                    "依据",
                    "原文链接",
                    "本地PDF可用",
                    "交叉标签",
                ]
            )
            for r in db.execute("""select p.id,p.title,p.year,p.venue,d.label,t.label,n.label,p.text_kind,p.signal,p.evidence,p.url,p.pdf<>'',p.tags from papers p
                               join nodes n on n.id=p.leaf join nodes t on t.id=n.parent join nodes d on d.id=t.parent order by p.ordinal"""):
                w.writerow(
                    [
                        *tuple(r)[:-1],
                        " / ".join(nodes[k]["label"] for k in json.loads(r[-1])),
                    ]
                )
    write_json(out / "manifest.json", manifest)
    path.replace(out / "atlas.sqlite")
    write_json(
        folder / "current.json",
        {"generation": out.name, "updated": manifest["updated"]},
    )
    progress("complete", total=total, leaves=manifest["leaves"], generation=out.name)
    return manifest


def scope_filters(venue, year, alias="p"):
    parts = []
    params = []
    if venue:
        parts.append(f"{alias}.venue=?")
        params.append(venue)
    if year:
        parts.append(f"{alias}.year=?")
        params.append(int(year))
    return parts, params


class Atlas:
    def __init__(self, folder):
        self.folder = folder
        self.manifest = read_json(folder / "manifest.json")
        with closing(self.db()) as c:
            self.nodes = {r["id"]: dict(r) for r in c.execute("select * from nodes")}
            self.volumes = [
                dict(r)
                for r in c.execute("select * from volumes order by venue,year desc")
            ]
        self.pathmap = {}
        for key in self.nodes:
            chain = []
            k = key
            while k and k != "root":
                n = self.nodes[k]
                chain.append({"id": k, "label": n["label"]})
                k = n["parent"]
            self.pathmap[key] = list(reversed(chain))

    def db(self):
        return open_readonly(self.folder / "atlas.sqlite")

    def check_scope(self, venue, year):
        if year and not str(year).isdigit():
            raise ValueError("年份无效")
        if venue and not any(v["venue"] == venue for v in self.volumes):
            raise ValueError("选择的来源不在本库清单中")

    def scope_note(self, venue, year):
        if not venue:
            return "本库去重论文"
        match = [
            v
            for v in self.volumes
            if v["venue"] == venue and (not year or v["year"] == int(year))
        ]
        kinds = {v["coverage"] for v in match}
        return next(iter(kinds)) if len(kinds) == 1 else "按本库所选来源统计"

    def topics(self, db, venue, year, key):
        if key not in self.nodes:
            raise KeyError("分类不存在")
        parts, params = scope_filters(venue, year, "t")
        where = " and " + " and ".join(parts) if parts else ""
        counts = dict(
            db.execute(
                "select t.node,sum(t.n) from totals t join nodes n on n.id=t.node where (t.node in (?, 'root') or n.parent=?)"
                + where
                + " group by t.node",
                (key, key, *params),
            )
        )
        n = int(counts.get(key, 0))
        node = {**self.nodes[key], "count": n}
        children = []
        for k, v in self.nodes.items():
            if v["parent"] == key and counts.get(k, 0):
                children.append(
                    {
                        **v,
                        "count": counts[k],
                        "share": counts[k] / n,
                        "leaf": v["level"] == 3,
                    }
                )
        children.sort(key=lambda x: (-x["count"], x["label"]))
        return {
            "node": node,
            "ancestors": [{"id": "root", "label": "全部主题"}, *self.pathmap[key][:-1]]
            if key != "root"
            else [],
            "children": children,
            "total": counts.get("root", 0),
            "coverage": self.scope_note(venue, year),
        }

    def filtered(self, venue, year, node):
        if node not in self.nodes:
            raise KeyError("分类不存在")
        parts, ps = scope_filters(venue, year)
        if node != "root":
            parts.append("p.leaf in (select leaf from paths where node=?)")
            ps.append(node)
        return (" where " + " and ".join(parts) if parts else ""), ps

    def row(self, r):
        path = self.pathmap[r["leaf"]]
        columns = set(r.keys())

        def field(key):
            return (r[key] or "") if key in columns else ""

        link = public_url(field("url"), field("doi"), field("arxiv"))
        tags = json.loads(field("tags") or "[]")
        return {
            "id": r["id"],
            "title": r["title"],
            "year": r["year"],
            "venue": r["venue"],
            "path": path,
            "tags": [{"id": k, "label": self.nodes[k]["label"]} for k in tags],
            "evidence": r["evidence"],
            "signal": r["signal"],
            "source": r["text_kind"],
            "scope_status": r["scope_status"],
            "url": link,
            "authors": author_names(field("authors")),
            "doi": doi_value(field("doi")) or doi_value(field("url")),
            "open_url": open_full_text_url(field("open_url")),
            "article_kind": field("article_kind"),
            "evidence_source": field("evidence_source"),
            "pdf": "/paper/" + quote(r["id"], safe="") + "/pdf" if r["pdf"] else "",
        }

    def papers(self, db, venue, year, node, page):
        where, params = self.filtered(venue, year, node)
        total = db.execute("select count(*) from papers p" + where, params).fetchone()[
            0
        ]
        page = max(1, min(page, max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)))
        result = [
            self.row(r)
            for r in db.execute(
                "select * from papers p"
                + where
                + " order by p.year desc,p.id limit ? offset ?",
                (*params, PAGE_SIZE, (page - 1) * PAGE_SIZE),
            )
        ]
        return {"total": total, "page": page, "page_size": PAGE_SIZE, "papers": result}
