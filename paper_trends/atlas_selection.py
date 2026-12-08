"""Type-aware paper selection for the native Atlas HTTP server."""

from __future__ import annotations
import json
import re

CONFERENCES = set(
    "AAAI|ACL|ACM MM|AISTATS|CVPR|CoRL|ECCV|EMNLP|Findings of ACL|Findings of EMNLP|ICCV|ICLR|ICML|ICRA|IJCAI|IROS|KDD|NeurIPS|RSS|UAI".split(
        "|"
    )
)
ALIASES = {
    "TPAMI": "IEEE-TPAMI",
    "IEEE TNNLS": "IEEE-TNNLS",
    "IEEE T-RO": "IEEE-TRO",
    "IEEE T-ASE": "IEEE-TASE",
    "RA-L": "IEEE-RAL",
    "PACMSE": "ACM-PACMSE",
}


def label(v):
    return ALIASES.get(v, v)


def kind(v):
    if v in {"预印本", "出处待核", "arXiv"}:
        return "other"
    return "conference" if v in CONFERENCES else "journal"


def native_venue(atlas, name):
    return next(
        (v["venue"] for v in atlas.volumes if label(v["venue"]) == label(name)), name
    )


def add_where(where, clause):
    return where + (" and " if where else " where ") + clause


def where_scope(atlas, venue, year, node, source_type):
    where, values = atlas.filtered(venue, year, node)
    if source_type:
        eligible = sorted(
            {v["venue"] for v in atlas.volumes if kind(v["venue"]) == source_type}
        )
        where = add_where(
            where, "p.venue in (" + (",".join("?" for _ in eligible) or "NULL") + ")"
        )
        values = list(values) + eligible
    return where, values


def respond(name, atlas, db, args, search):
    venue = native_venue(atlas, args.get("venue", ""))
    year = args.get("year", "")
    node = args.get("node") or "root"
    stype = args.get("sourceType", "")
    if stype not in ("", "journal", "conference", "other"):
        raise ValueError("来源类型无效")
    if name == "refs":
        ids = json.loads(args.get("ids", "[]"))
        if (
            not isinstance(ids, list)
            or len(ids) > 250
            or not all(isinstance(i, str) for i in ids)
        ):
            raise ValueError("论文名单无效")
        rows = {
            r["id"]: atlas.row(r)
            for r in db.execute(
                "select * from papers where id in ("
                + (",".join("?" for _ in ids) or "NULL")
                + ")",
                ids,
            )
        }
        return [rows[i] for i in ids if i in rows]
    if name == "topics" and stype and not venue:
        skeleton = atlas.topics(db, venue, year, node)
        counts = {}
        for v, y, k, n in db.execute(
            "select venue,year,node,n from totals where node in ('root',?) or node in (select id from nodes where parent=?)",
            (node, node),
        ):
            if kind(v) == stype and (not year or str(y) == year):
                counts[k] = counts.get(k, 0) + n
        skeleton["total"] = counts.get("root", 0)
        skeleton["node"]["count"] = counts.get(node, 0)
        skeleton["children"] = [
            dict(
                c,
                count=counts[c["id"]],
                share=counts[c["id"]] / max(1, counts.get(node, 0)),
            )
            for c in skeleton["children"]
            if counts.get(c["id"])
        ]
        skeleton["children"].sort(key=lambda c: (-c["count"], c["label"]))
        return skeleton
    if name not in ("ids", "search", "papers") or name == "papers" and not stype:
        return None
    where, values = where_scope(atlas, venue, year, node, stype)
    q = args.get("q", "").strip()
    if q and name in ("ids", "search"):
        nearest = search.get(q, venue, year)
        topics = nearest.get("topics", [])
        topic_ids = [r["id"] for r in topics]
        tokens = re.findall(r"[a-zA-Z0-9]{2,}|[\u3400-\u9fff]+", q)[:24]
        tests = []
        extra = []
        if topic_ids:
            tests.append(
                "p.leaf in (select leaf from paths where node in ("
                + ",".join("?" for _ in topic_ids)
                + "))"
            )
            extra += topic_ids
        if tokens:
            tests.append(
                "p.ordinal in (select rowid from search_fts where search_fts match ?)"
            )
            extra.append(" OR ".join('"' + t + '"' for t in tokens))
        prior = [
            r["id"]
            for r in nearest.get("papers", [])
            if not stype or kind(r.get("venue")) == stype
        ]
        if prior:
            tests.append("p.id in (" + ",".join("?" for _ in prior) + ")")
            extra += prior
        query = add_where(where, "(" + (" or ".join(tests) or "0") + ")")
        matches = [
            r[0]
            for r in db.execute(
                "select p.id from papers p" + query + " order by p.year desc,p.id",
                [*values, *extra],
            )
        ]
        membership = set(matches)
        docs = list(dict.fromkeys([i for i in prior if i in membership] + matches))
        if name == "ids":
            return docs
        size = 12
        page = max(
            1, min(int(args.get("page", 1)), max(1, (len(docs) + size - 1) // size))
        )
        part = docs[(page - 1) * size : page * size]
        papers = respond("refs", atlas, db, {"ids": json.dumps(part)}, None)
        explain = {r["id"]: r.get("reason", "") for r in nearest.get("papers", [])}
        for p in papers:
            p["reason"] = explain.get(p["id"], "题名或主分类与检索方向匹配。")
        return dict(nearest, papers=papers, total=len(docs), page=page, page_size=size)
    if name == "ids":
        return [
            r[0]
            for r in db.execute(
                "select p.id from papers p" + where + " order by p.year desc,p.id",
                values,
            )
        ]
    total = db.execute("select count(*) from papers p" + where, values).fetchone()[0]
    page = max(1, min(int(args.get("page", 1)), max(1, (total + 19) // 20)))
    rows = [
        atlas.row(r)
        for r in db.execute(
            "select p.* from papers p"
            + where
            + " order by p.year desc,p.id limit 20 offset ?",
            [*values, (page - 1) * 20],
        )
    ]
    return dict(total=total, page=page, page_size=20, papers=rows)
