"""Classify a shared inventory into research tasks using local Qwen embeddings and evidence."""

from __future__ import annotations

import collections
import csv
import hashlib
import json
import math
import re
import sqlite3
from contextlib import closing

import faiss
import numpy as np

from .common import ROOT, digest, one_line, open_readonly, read_json, write_json
from .models import Embeddings, LocalQwen, model_configuration

TAXONOMY = ROOT / "assets/atlas-taxonomy.tsv"
ALGORITHM = "atlas-topic-3"
WORD = re.compile(r"[a-z0-9]+")
GENERIC = set(
    "a an the of at and with from on in for research method methods data model models learn learning deep neural network networks detection prediction recognition analysis approach based using system systems ai machine vision language image visual experimental efficient performance".split()
)


def terms(text):
    out = []
    for t in WORD.findall(text.lower()):
        if len(t) > 4 and t.endswith("ies"):
            t = t[:-3] + "y"
        elif (
            len(t) > 4
            and t.endswith("s")
            and not t.endswith(("ss", "sis", "ous", "ics"))
        ):
            t = t[:-1]
        out.append(t)
    return out


def node_id(path):
    return "t-" + digest(list(path))[:15] if path else "root"


def read_taxonomy(path=TAXONOMY):
    result = []
    seen = set()
    with path.open(encoding="utf-8-sig") as f:
        for no, row in enumerate(csv.reader(f, delimiter="\t"), 1):
            if not row or row[0].startswith("#"):
                continue
            if len(row) != 4 or not all(s.strip() for s in row):
                raise ValueError(f"主题词表第 {no} 行无效")
            entry = tuple(s.strip() for s in row)
            if entry[:3] in seen:
                raise ValueError(f"主题路径重复 {entry[:3]}")
            seen.add(entry[:3])
            result.append(entry)
    if not result:
        raise ValueError("主题表为空")
    return result


def published_topics(rows):
    edits = read_taxonomy(TAXONOMY.with_name("atlas-topic-names.tsv"))
    names = {(dom, original): (task, leaf) for dom, original, task, leaf in edits}
    if len(names) != len(edits):
        raise ValueError("同一细主题有多条命名修订")
    result = [
        (dom, *names.get((dom, leaf), (task, leaf)), aliases)
        for dom, task, leaf, aliases in rows
    ]
    if len({r[:3] for r in result}) != len(rows):
        raise ValueError("命名修订合并了不同的细主题")
    return result


def tree(rows, leaf_ids=None):
    nodes = {
        "root": {
            "id": "root",
            "parent": None,
            "label": "全部主题",
            "level": 0,
            "description": "当前范围内全部论文的主研究方向。",
        }
    }
    children = collections.defaultdict(list)
    if leaf_ids is None:
        leaf_ids = [node_id(r[:3]) for r in rows]
    for (dom, task, leaf, aliases), leaf_id in zip(rows, leaf_ids, strict=True):
        path = (dom, task, leaf)
        for i in range(1, 4):
            # Renaming or moving a fine topic keeps existing links and assignments valid.
            key = leaf_id if i == 3 else node_id(path[:i])
            parent = node_id(path[: i - 1])
            if key not in nodes:
                nodes[key] = {
                    "id": key,
                    "parent": parent,
                    "level": i,
                    "label": path[i - 1],
                    "description": "",
                }
                children[parent].append(path[i - 1])
        nodes[key]["description"] = (
            f"研究方向为{leaf}，属于{task}。相关术语包括 "
            + "、".join(aliases.split("|")[:2])
            + "。"
        )
    for key, kids in children.items():
        if key != "root":
            nodes[key]["description"] = (
                "包括"
                + "、".join(kids[:4])
                + ("等研究任务。" if len(kids) > 4 else "。")
            )
    return nodes


def prototypes(rows, folder, enc):
    key = digest(
        [model_configuration()["embedding_revision"], rows, "bilingual task probes v3"]
    )
    path = folder / ("prototypes-" + key[:16] + ".npy")
    if path.is_file():
        return np.load(path)
    probes = []
    for d, t, l, english in rows:
        plain = ", ".join(x.strip() for x in english.split("|") if x.strip())
        probes.extend(
            [
                plain,
                f"{d}。{t}。{l}。{plain}",
                "Instruct: Retrieve research papers whose main contribution solves the specified scientific problem.\nQuery: "
                + plain,
            ]
        )
    encoded = enc.encode(probes).reshape(len(rows), 3, -1)
    matrix = encoded[:, 0] * 0.45 + encoded[:, 1] * 0.23 + encoded[:, 2] * 0.32
    faiss.normalize_L2(matrix)
    np.save(path, matrix)
    return matrix


class Lexicon:
    def __init__(self, rows):
        self.rows = rows
        self.trie = {}
        phrases = collections.defaultdict(set)
        for i, (_, _, _, aliases) in enumerate(rows):
            for alias in aliases.split("|"):
                words = tuple(terms(alias))
                if words and any(w not in GENERIC for w in words):
                    phrases[words].add(i)
        count = len(rows)
        for phrase, leaves in phrases.items():
            node = self.trie
            for word in phrase:
                node = node.setdefault(word, {})
            distinct = len(set(phrase) - GENERIC)
            w = min(1.2, 0.47 + 0.16 * min(len(phrase), 4) + 0.07 * min(distinct, 3))
            if len(phrase) == 1 and len(phrase[0]) < 4:
                w *= 0.55
            w *= max(0.12, 1 - math.log(len(leaves)) / math.log(max(6, count**0.62)))
            node[None] = [(i, w) for i in leaves]
        # These applications have well-defined outcomes and easily confused visual proxies.
        self.guards = []
        for domain, positive, negative, absent_penalty in [
            (
                "气象",
                r"\bweather forecast|\bmeteorolog|\bweather predict|\bnowcast|precipitation|tropical cyclone|typhoon|hurricane|climate model|rainfall|atmospheric data assimilation|numerical weather|forecast.{0,15}weather|cloud forecast",
                r"rain removal|deraining|weather editing|adverse weather|weather-robust|point[ -]?cloud forecast|cloud computing",
                0.0,
            ),
            (
                "工业",
                r"industrial (?:visual|surface|image|manufactur|inspection|anomal|defect|quality)|surface defect|visual inspection|manufacturing defect|defect (?:image|generation|segmentation|localization)|mvtec|real-iad|fault diagnosis|machine fault|bearing fault|production line|predictive maintenance",
                r"software defect|source code defect|(?:medical|clinical)(?: image)? anomal|video anomal|anomaly detection in video|infrared small[ -]target|art[ie]facts? in (?:ai[ -]generated|generated|synthesized) (?:images?|videos?)|(?:generated|synthesized) (?:images?|videos?)[^.]{0,85}visual art[ie]facts?",
                0.023,
            ),
            (
                "具身",
                r"robot(?:ic)? manipulation|robot learning|embodied (?:agent|ai |navigation|question)|vision.language.action|bimanual|dexterous (?:manipulation|hand|grasp)|robot polic|robot navigation|quadruped|sim.to.real.{0,20}robot",
                r"robotic surgery|surgical robot|autonomous driving|self[ -]driving",
                0.0,
            ),
            (
                "医学影像",
                r"medical imag|medical anomal|clinical imag|histopatholog|radiolog|radiograph|computed tomography|magnetic resonance imag|whole[ -]slide imag",
                None,
                0.0,
            ),
            (
                "自动驾驶",
                r"autonomous driving|self[ -]driving|autonomous vehicles?|driverless|vehicle[ -]to[ -]everything|driving polic(?:y|ies)|driving planner",
                None,
                0.0,
            ),
        ]:
            idx = np.array(
                [i for i, row in enumerate(rows) if domain in row[0]], dtype=np.int64
            )
            if len(idx):
                self.guards.append(
                    (
                        idx,
                        re.compile(positive, re.I),
                        re.compile(negative, re.I) if negative else None,
                        absent_penalty,
                    )
                )

    def matches(self, text):
        tokens = terms(text)
        hits = {}
        for pos, t in enumerate(tokens):
            nd = self.trie.get(t)
            if nd is None:
                continue
            j = pos + 1
            while nd:
                for i, weight in nd.get(None, ()):
                    hits[i] = max(hits.get(i, 0), weight)
                if j >= len(tokens):
                    break
                nd = nd.get(tokens[j])
                j += 1
        return hits

    def adjust(self, scores, title, abstract):
        th = self.matches(title)
        ah = self.matches(abstract[:2100])
        for i, v in th.items():
            scores[i] += 0.102 * v
        for i, v in ah.items():
            scores[i] += 0.051 * v
        body = re.sub(r"-\s*\n\s*(?=[a-z])", "", abstract[:1900])
        body = " ".join(body.split())
        for ids, pos, neg, absent_penalty in self.guards:
            # A paper's stated task takes precedence over a comparison dataset in its abstract.
            if neg and neg.search(title):
                scores[ids] -= 0.12
            elif pos.search(title):
                scores[ids] += 0.055
            elif pos.search(body):
                scores[ids] += 0.025
            elif neg and neg.search(body):
                scores[ids] -= 0.08
            elif absent_penalty:
                scores[ids] -= absent_penalty
        return th, ah


def excerpt(row, aliases):
    title = row["title"]
    text = one_line(row["abstract"])
    if not text:
        return title
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?。])\s+", text[:3200])
        if len(s.strip()) > 30
    ]
    if not sentences:
        return text[:345]
    keys = set(terms(aliases)) - GENERIC

    def weight(s):
        tokens = set(terms(s))
        return len(keys & tokens) + 0.7 * bool(
            re.search(
                r"\b(we (?:propose|introduce|study|consider|present)|this (?:paper|work))\b",
                s,
                re.I,
            )
        )

    best = max(sentences, key=weight)
    return best[:420]


def seed_scores(inv, rows, mat, probes, lex, sampled):
    values = []
    indices = []
    for off in range(0, len(sampled), 450):
        idx = sampled[off : off + 450]
        score = mat[idx] @ probes.T
        for j, k in enumerate(idx):
            row = inv[int(k)]
            lex.adjust(score[j], row["title"], row["abstract"])
        top = np.partition(score, -2, axis=1)[:, -2:]
        values.extend((top[:, 1] - top[:, 0]).tolist())
        indices.extend(score.argmax(axis=1).tolist())
    return np.asarray(values), np.asarray(indices)


def discover_extensions(rows, books, mat, base, lex, folder, progress):
    """Find missing subtopics from uncertain semantic neighborhoods; freeze approved labels across updates."""
    key = digest(
        [ALGORITHM, "extensions1", rows, model_configuration()["embedding_revision"]]
    )[:18]
    output = folder / ("discovered-" + key + ".json")
    if output.is_file():
        return read_json(output)
    if len(books) < 5000:
        return []
    rng = np.random.default_rng(42)
    sampled = np.sort(rng.choice(len(books), min(30000, len(books)), replace=False))
    margins, baseline = seed_scores(books, rows, mat, base, lex, sampled)
    weak = np.flatnonzero(margins <= np.quantile(margins, 0.65))
    groups_n = min(150, max(16, len(weak) // 100))
    sample = np.ascontiguousarray(mat[sampled[weak]])
    kmeans = faiss.Kmeans(
        mat.shape[1], groups_n, niter=10, seed=42, spherical=True, verbose=False
    )
    kmeans.train(sample)
    _, ids = kmeans.index.search(sample, 1)
    parent_map = {node_id(r[:2]): r[:2] for r in rows}
    groups = []
    for group in range(groups_n):
        members = np.where(ids[:, 0] == group)[0]
        if len(members) < 15:
            continue
        center = kmeans.centroids[group]
        near = members[np.argsort(-(sample[members] @ center))]
        ref = sampled[
            weak[near[:4].tolist() + near[len(near) // 3 : len(near) // 3 + 2].tolist()]
        ]
        leaders = np.argsort(-(base @ center))[:5]
        parents = list(dict.fromkeys([rows[i][:2] for i in leaders]))
        groups.append(
            dict(
                i=group,
                papers=[books[int(j)]["title"][:170] for j in ref],
                nearby=[rows[i][2] for i in leaders],
                parents=[" / ".join(p) for p in parents],
            )
        )
    qwen = LocalQwen(folder)
    schema = {
        "type": "object",
        "properties": {
            "groups": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "i": {"type": "integer"},
                        "parent": {"type": "string"},
                        "label": {"type": "string"},
                        "english": {"type": "string"},
                    },
                    "required": ["i", "parent", "label", "english"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["groups"],
        "additionalProperties": False,
    }
    extensions = []
    existing = {r[2] for r in rows}
    try:
        for first in range(0, len(groups), 5):
            batch = groups[first : first + 5]
            reply = qwen.ask(
                "atlas_missing_topics",
                "你是计算机科学论文分类编辑。每组是同一语义邻域中心及边缘的论文。仅当至少四篇的共同研究目标明确，且附近既有细类没有准确覆盖它时，提出一个简洁中文细主题及3个精确英文检索短语，用|分隔。parent必须从该组parents原样选择，若这些父类均不合适或证据不足，将label留空。禁止把不相干主题用与或斜线拼接。i保留原编号。",
                batch,
                schema,
                1050,
            )
            by_i = {g["i"]: g for g in batch}
            for item in reply.get("groups", []):
                group = by_i.get(item.get("i"))
                lab = one_line(item.get("label"))
                eng = one_line(item.get("english"))
                parent = item.get("parent", "")
                if (
                    not group
                    or parent not in group["parents"]
                    or len(lab) < 3
                    or len(lab) > 21
                    or lab in existing
                    or not re.search("[a-zA-Z]{3}", eng)
                ):
                    continue
                path = tuple(parent.split(" / "))
                if node_id(path) not in parent_map:
                    continue
                extensions.append([*path, lab, eng])
                existing.add(lab)
            progress(
                "review_topics",
                reviewed=min(first + 5, len(groups)),
                groups=len(groups),
                added=len(extensions),
            )
    finally:
        qwen.close()
    write_json(output, extensions)
    return extensions


def grounded_prototypes(rows, books, mat, probes, lex, folder, progress):
    """Align topic descriptions with independently reranked examples from this archive."""
    version = digest(["grounded-2", rows, model_configuration()["embedding_revision"]])[
        :20
    ]
    cache = folder / ("grounded-" + version + ".npz")
    if cache.is_file():
        with np.load(cache) as f:
            return f["prototypes"], int(f["accepted"])
    if len(books) < 3000:
        return probes, 0
    import sys
    import torch
    from .common import RESEARCH, model_slot

    from embodied_research.retrieval import Reranker

    rng = np.random.default_rng(761)
    sample = np.sort(rng.choice(len(books), min(45000, len(books)), replace=False))
    pools = collections.defaultdict(list)
    for start in range(0, len(sample), 520):
        subset = sample[start : start + 520]
        scores = mat[subset] @ probes.T
        for s, k in zip(scores, subset, strict=True):
            row = books[int(k)]
            th, ah = lex.adjust(s, row["title"], row["abstract"])
            i = int(s.argmax())
            strength = float(s[i])
            gap = strength - float(np.partition(s, -2)[-2])
            if gap >= 0.018 or i in th or i in ah:
                pools[i].append((strength + min(0.075, gap), int(k)))
    with model_slot():
        # The corpus worker uses short 700-character exemplars with four pairs per batch.
        # The interactive reranker's larger 1024-token documents keep their normal headroom.
        device = (
            "cuda"
            if torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 2.2 * 2**30
            else "cpu"
        )
        try:
            judge = Reranker(device)
        except torch.OutOfMemoryError:
            torch.cuda.empty_cache()
            judge = Reranker("cpu")
        if judge.device == "cpu":
            torch.set_num_threads(8)
    ledger = sqlite3.connect(folder / "exemplar-cache.sqlite")
    ledger.execute(
        "create table if not exists examples(key text primary key,grades text)"
    )
    fitted = probes.copy()
    accepted = 0
    for i, row in enumerate(rows):
        candidates = sorted(pools.get(i, ()), reverse=True)[:9]
        if len(candidates) < 3:
            continue
        ix = [j for _, j in candidates]
        prompt = (
            "Scientific papers whose main research task is "
            + row[3].replace("|", "; ")
            + "."
        )
        descriptions = [
            books[k]["title"] + "\n" + books[k]["abstract"][:700] for k in ix
        ]
        identity = digest([version, prompt, descriptions])
        hit = ledger.execute(
            "select grades from examples where key=?", (identity,)
        ).fetchone()
        if hit:
            grades = json.loads(hit[0])
        else:
            with model_slot():
                try:
                    grades = judge.score(prompt, descriptions)
                except torch.OutOfMemoryError:
                    del judge
                    torch.cuda.empty_cache()
                    judge = Reranker("cpu")
                    torch.set_num_threads(8)
                    grades = judge.score(prompt, descriptions)
            ledger.execute(
                "insert into examples values(?,?)", (identity, json.dumps(grades))
            )
            ledger.commit()
        selected = [k for k, g in zip(ix, grades, strict=True) if g >= 0.65]
        if len(selected) >= 3:
            center = mat[selected].mean(axis=0)
            center /= max(np.linalg.norm(center), 1e-9)
            weight = min(0.38, 0.21 + 0.024 * len(selected))
            fitted[i] = (1 - weight) * probes[i] + weight * center
            accepted += len(selected)
        if i % 40 == 0:
            progress(
                "calibrate",
                topics=i + 1,
                total=len(rows),
                accepted=accepted,
                device=judge.device,
            )
    ledger.close()
    faiss.normalize_L2(fitted)
    tmp = cache.with_suffix(".partial")
    with tmp.open("wb") as f:
        np.savez(f, prototypes=fitted, accepted=np.array(accepted))
    tmp.replace(cache)
    return fitted, accepted


def classify(folder, out, progress):
    enc = Embeddings()
    rows = read_taxonomy()
    with closing(open_readonly(folder / "inventory.sqlite")) as src:
        books = list(
            src.execute("select id,title,abstract,text_kind from records order by id")
        )
    mat = np.load(out / "vectors.npy", mmap_mode="r")
    if len(mat) != len(books):
        raise ValueError("论文与语义向量行数不一致")
    faiss.omp_set_num_threads(6)
    base = prototypes(rows, folder, enc)
    suggestions = discover_extensions(
        rows, books, mat, base, Lexicon(rows), folder, progress
    )
    supplement = TAXONOMY.with_name("atlas-supplement.tsv")
    if supplement.exists():
        rows.extend(read_taxonomy(supplement))
    known = {r[2] for r in rows}
    # An uncertain neighborhood is evidence for a new label only if it names one task.
    extensions = [
        r
        for r in suggestions
        if r[2] not in known
        and len(r[2]) <= 13
        and not re.search(r"与|以及|和|及其|及|[、/]|^基于.*的", r[2])
        and r[2] not in r[:2]
        and len({one_line(s).lower() for s in r[3].split("|") if s.strip()}) >= 2
    ]
    reviewed = TAXONOMY.with_name("atlas-reviewed-discoveries.tsv")
    if reviewed.is_file():
        with reviewed.open(encoding="utf-8-sig") as f:
            matches = f.readline().strip() == "# source-sha256=" + digest(suggestions)
        if matches:
            extensions = [r for r in read_taxonomy(reviewed) if r[2] not in known]
    rows.extend([tuple(r) for r in extensions])
    probes = prototypes(rows, folder, enc)
    lex = Lexicon(rows)
    probes, anchors = grounded_prototypes(
        rows, books, mat, probes, lex, folder, progress
    )
    ids = [node_id(r[:3]) for r in rows]
    display = published_topics(rows)
    nodes = tree(display, ids)
    version = digest(
        [
            ALGORITHM,
            "task-context-2",
            rows,
            model_configuration()["embedding_revision"],
            hashlib.sha256(probes.tobytes()).hexdigest(),
        ]
    )
    cache = sqlite3.connect(folder / "class-cache.sqlite")
    cache.execute(
        "create table if not exists assignments_v2(key text primary key,leaf text,signal text,evidence text,score real,margin real,tags text)"
    )
    dest = sqlite3.connect(out / "labels.sqlite")
    dest.executescript(
        "drop table if exists labels;create table labels(id text primary key,leaf text,signal text,evidence text,score real,margin real,tags text);"
    )
    reused = 0
    for start in range(0, len(books), 640):
        pending = []
        assignments = []
        for i, book in enumerate(books[start : start + 640], start):
            key = digest([version, book["title"], book["abstract"], book["text_kind"]])
            v = cache.execute(
                "select leaf,signal,evidence,score,margin,tags from assignments_v2 where key=?",
                (key,),
            ).fetchone()
            if v:
                assignments.append((book["id"], *v))
                reused += 1
            else:
                pending.append((i, key, book))
        if pending:
            score = mat[[i for i, _, _ in pending]] @ probes.T
            saved = []
            for s, (_, key, b) in zip(score, pending, strict=True):
                title_hits, abstract_hits = lex.adjust(s, b["title"], b["abstract"])
                i = int(s.argmax())
                second = np.partition(s, -2)[-2]
                strength = float(s[i])
                gap = float(s[i] - second)
                signal = (
                    "较弱"
                    if b["text_kind"] == "title" or gap < 0.015
                    else "明确"
                    if gap >= 0.065
                    else "一般"
                )
                evidence = excerpt(b, rows[i][3])
                other_domains = {rows[i][0]}
                tags = []
                for j in sorted(
                    set(title_hits) | set(abstract_hits), key=lambda k: -s[k]
                ):
                    if rows[j][0] not in other_domains and s[j] >= strength - 0.10:
                        tags.append(ids[j])
                        other_domains.add(rows[j][0])
                        if len(tags) == 2:
                            break
                v = (
                    ids[i],
                    signal,
                    evidence,
                    round(strength, 5),
                    round(gap, 5),
                    json.dumps(tags),
                )
                saved.append((key, *v))
                assignments.append((b["id"], *v))
            cache.executemany(
                "insert or replace into assignments_v2 values(?,?,?,?,?,?,?)", saved
            )
            cache.commit()
        dest.executemany("insert into labels values(?,?,?,?,?,?,?)", assignments)
        dest.commit()
        if start % 12800 == 0:
            progress(
                "assign", done=start + len(assignments), total=len(books), reused=reused
            )
    dest.close()
    cache.close()
    write_json(
        out / "taxonomy.json",
        {
            "nodes": list(nodes.values()),
            "rows": display,
            "leaf_ids": ids,
            "version": digest([version, [r[:3] for r in display]]),
            "curated": len(rows) - len(extensions),
            "qwen_discovered": len(extensions),
            "verified_examples": anchors,
            "reused": reused,
        },
    )
