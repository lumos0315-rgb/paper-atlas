"""Extend the frozen AI taxonomy for the broad journals using their actual research objects."""

from __future__ import annotations
import re
import numpy as np
from .common import ROOT, digest, read_json, write_json
from .models import Embeddings
from .atlas_topics import node_id, read_taxonomy

EARTH = {"AGU-GRL", "Nature Geoscience"}
JOURNALS = EARTH | {
    "Science Bulletin",
    "IEEE-TGRS",
    "IEEE-TIFS",
    "IEEE-TII",
    "中国科学：信息科学",
}


def extend(db, out, base, label_version):
    venues = sorted(JOURNALS)
    marks = ",".join("?" for _ in venues)
    if not db.execute(
        f"select 1 from papers where venue in ({marks}) limit 1", venues
    ).fetchone():
        return None
    rows = read_taxonomy(ROOT / "assets/atlas-journal-topics.tsv")
    taxonomy = read_json(out / "taxonomy.json")
    known = {n["id"]: n for n in taxonomy["nodes"]}
    leaves = []
    for row in rows:
        path = ["root"]
        for level in (1, 2, 3):
            ident = node_id(row[:level])
            if ident not in known:
                n = dict(
                    id=ident,
                    parent=path[-1],
                    label=row[level - 1],
                    level=level,
                    description=row[level - 1] + "方向的论文。",
                )
                known[ident] = n
                taxonomy["nodes"].append(n)
                db.execute(
                    "insert or ignore into nodes(id,parent,label,level,description) values(:id,:parent,:label,:level,:description)",
                    n,
                )
            path.append(ident)
        if ident not in taxonomy["leaf_ids"]:
            taxonomy["rows"].append(list(row))
            taxonomy["leaf_ids"].append(ident)
        db.executemany(
            "insert or ignore into paths(leaf,node) values(?,?)",
            [(ident, ancestor) for ancestor in path],
        )
        leaves.append(ident)
    probes = np.asarray(
        Embeddings().encode([r[2] + ". " + r[3].replace("|", "; ") for r in rows])
    )
    patterns = [
        re.compile(
            "|".join(
                re.escape(t)
                if not t.isascii()
                else r"(?<![a-z])" + re.escape(t) + r"(?:s|es)?(?![a-z])"
                for t in row[3].split("|")
            ),
            re.I,
        )
        for row in rows
    ]
    old_vectors = np.load(base / "vectors.npy", mmap_mode="r")
    reader = db.execute(
        f"""select p.ordinal,p.venue,p.title,p.abstract,p.leaf,p.score,l.vector from papers p
        left join imported i on i.id=p.id left join labels.labels l on l.sig=i.sig and l.version=?
        where p.venue in ({marks}) order by p.ordinal""",
        [label_version, *venues],
    )
    ai_leaves = {r: path[0] for r, path in zip(taxonomy["leaf_ids"], taxonomy["rows"])}
    masks = {}
    for venue in venues:
        allowed = (
            {"地球科学", "行星与空间科学"}
            if venue in EARTH | {"IEEE-TGRS"}
            else (
                {"信息安全"}
                if venue == "IEEE-TIFS"
                else {"工业系统", "信息安全"}
                if venue == "IEEE-TII"
                else {r[0] for r in rows}
            )
        )
        masks[venue] = np.asarray([r[0] in allowed for r in rows])
    while batch := reader.fetchmany(400):
        vecs = np.stack(
            [
                np.frombuffer(r[6], dtype="<f4")
                if r[6] is not None
                else old_vectors[r[0]]
                for r in batch
            ]
        )
        scores = vecs @ probes.T
        edits = []
        for record, score in zip(batch, scores):
            ordinal, venue, title, abstract, old, previous, _ = record
            score[~masks[venue]] = -10
            title_hit = np.asarray([bool(p.search(title)) for p in patterns])
            body_hit = np.asarray([bool(p.search(abstract[:3000])) for p in patterns])
            score += 0.30 * title_hit + 0.09 * body_hit
            best = int(score.argmax())
            earth_native = venue in EARTH and ai_leaves.get(old) not in {"遥感", "气象"}
            if not (
                title_hit[best]
                or earth_native
                or (body_hit[best] and score[best] >= float(previous or 0))
            ):
                continue
            margin = float(score[best] - np.partition(score, -2)[-2])
            strength = (
                "明确"
                if title_hit[best] and margin >= 0.075
                else "一般"
                if title_hit[best] or body_hit[best]
                else "较弱"
            )
            edits.append(
                (
                    leaves[best],
                    strength,
                    title[:350],
                    float(score[best]),
                    margin,
                    ordinal,
                )
            )
        db.executemany(
            "update papers set leaf=?,signal=?,evidence=?,score=?,margin=? where ordinal=?",
            edits,
        )
    taxonomy["version"] = digest([taxonomy["version"], rows, "journal-fields-v1"])
    taxonomy["curated"] = len(taxonomy["rows"]) - taxonomy.get("qwen_discovered", 0)
    write_json(out / "taxonomy.json", taxonomy)
    return {
        k: taxonomy[k]
        for k in (
            "version",
            "curated",
            "qwen_discovered",
            "verified_examples",
            "reused",
        )
        if k in taxonomy
    }
