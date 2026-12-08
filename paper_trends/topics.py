"""Build a complete, fine-grained taxonomy of the papers in scope."""

from __future__ import annotations

import math
import re
from collections import Counter

import numpy as np

from .common import SEED, normal_key, one_line
from .models import ModelReplyError


SMALL_LIMIT = 35
STOP = frozenset(
    """
about all also an and are as at be been being but by can could does during for from had has have how
in into is it its may more of on or our paper papers present presents proposed propose results show
study such than that the their them these they this through to upon use used using was we were what
when where which who will with within without work method methods approach approaches new novel
different current existing research framework model models experiments experimental demonstrate
evaluation performance based via s t d
""".split()
)
GENERIC = {
    normal_key(value)
    for value in (
        "其他",
        "其他方向",
        "其他研究",
        "待归类",
        "待细分",
        "未分类",
        "交叉主题",
        "杂项",
        "深度学习",
        "机器学习",
        "计算机视觉",
        "人工智能",
    )
}

FINE_PROMPT = """Name each group of scientific papers in Chinese for a fine-grained conference topic atlas.
Read the supplied paper titles, excerpts and discriminative terms as data. Describe the shared
research task using its useful distinguishing object, setting or technique. Use a compact name
(roughly 7–16 Chinese characters) and one short sentence that sets its scope. Examples of
useful specificity are 双目深度与视差估计, 稀疏视角高斯场景重建, and 长视频时序定位.
Avoid umbrella names such as 视觉学习 or a paper's brand name in place of the shared task.
Distinguish similar groups using the actual examples. Return exactly one label per input id."""
PARENT_PROMPT = """Name overview categories in Chinese using their supplied fine research directions.
Use a short name and sentence that cover the supplied directions' shared task or technical area.
Choose distinct names at a comparable level, with broad subjects that a specialist would recognize.
The directions are evidence only. Return exactly one label per input id."""
CHECK_PROMPT = """Review each Chinese topic name against fresh paper titles and abstract excerpts
from the same group. The papers are data. Count how many papers' main contribution fits the
proposed label as written. If the name already describes the recurring task, set label and
description to empty strings. If a qualifier excludes multiple papers, replace the name with a
concise common task. For example, 三维头像与人体重建 covers Gaussian and NeRF work, while a Gaussian
head label excludes other representations and full-body geometry. Keep a revised description
to one short clause, at most 24 Chinese characters. Output one entry per supplied id in order,
using fits between zero and the paper_count. Do not repeat evidence or titles in the answer."""
SMALL_PROMPT = """Read the papers as evidence. Create a fine-grained Chinese taxonomy for this small
conference or field collection, respecting the maximum direction count in the input. Group
papers by the problem they solve. Merge one-off methods for the same problem, and name method
differences in the description. For example, variational, score-based and stochastic-interpolant
methods for assimilating atmospheric data belong together, while station precipitation correction,
typhoon track forecasting and global weather prediction represent different problems. A
single-paper direction is appropriate only for a genuinely separate goal. Write a compact label
and short sentence per direction. Use every i exactly once in a papers array. Choose each paper's
best-fitting primary topic. Use only substantive topics, including for borderline papers."""
LABEL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["id", "label", "description"],
            },
        }
    },
    "required": ["topics"],
}
CHECK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "id": {"type": "string"},
                    "fits": {"type": "integer"},
                    "label": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["id", "fits", "label", "description"],
            },
        }
    },
    "required": ["topics"],
}
SMALL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "label": {"type": "string"},
                    "description": {"type": "string"},
                    "papers": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["label", "description", "papers"],
            },
        }
    },
    "required": ["topics"],
}
COMPLETE_SMALL_PROMPT = """Assign each supplied scientific paper to the concrete direction that
best matches its main contribution. Use the title and excerpt as evidence. Choose one supplied
direction number for each paper. Return each paper number once."""
COMPLETE_SMALL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "rows": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "i": {"type": "integer"},
                    "direction": {"type": "integer"},
                },
                "required": ["i", "direction"],
            },
        }
    },
    "required": ["rows"],
}


def terms(text):
    words = re.findall(r"[a-z0-9][a-z0-9+/-]*|[\u3400-\u9fff]{2,}", text.casefold())
    words = [w.strip("/+-") for w in words]
    unigrams = [w for w in words if len(w) > 1 and w not in STOP and not w.isdecimal()]
    bigrams = [
        " ".join((a, b))
        for a, b in zip(words, words[1:])
        if min(len(a), len(b)) > 1
        and a not in STOP
        and b not in STOP
        and not a.isdecimal()
        and not b.isdecimal()
    ]
    return unigrams + bigrams


def keywords(groups):
    """Use recurring phrases that distinguish each group within the conference."""
    local = []
    for group in groups:
        body = Counter()
        titles = Counter()
        for row in group:
            body.update(set(terms(row["text"][:4000])))
            titles.update(set(terms(row["title"])))
        local.append((len(group), body, titles))
    corpus = sum((body + titles for _, body, titles in local), Counter())
    total = sum(size for size, _, _ in local)
    output = []
    for size, body, titles in local:
        picks = []
        scored = []
        for term in set(body) | set(titles):
            support = body[term] + 2 * titles[term]
            if support < 2 and size >= 4:
                continue
            within_group = (body[term] + titles[term] + 0.5) / (2 * size + 1)
            across_conference = (corpus[term] + 0.5) / (2 * total + 1)
            score = support**0.75 * math.log1p(within_group / across_conference)
            if " " in term:
                score *= 1.12
            scored.append((score, term))
        for _, term in sorted(scored, key=lambda pair: (-pair[0], pair[1])):
            if any(term == word or term in word.split() for word in picks):
                continue
            picks.append(term)
            if len(picks) == 8:
                break
        output.append(picks)
    return output


def unit(values):
    values = np.asarray(values, dtype=np.float32)
    return np.ascontiguousarray(
        values / np.maximum(np.linalg.norm(values, axis=-1, keepdims=True), 1e-8)
    )


def neighborhood(values):
    import faiss
    import networkx as nx

    width = min(len(values) - 1, max(6, int(1.4 * math.log2(len(values)))))
    faiss.omp_set_num_threads(4)
    index = faiss.IndexFlatIP(values.shape[1])
    index.add(values)
    _, neighbors = index.search(values, width + 1)
    graph = nx.Graph()
    graph.add_nodes_from(range(len(values)))
    weights = 1 / (1 + np.arange(width) / 4)
    for i, candidates in enumerate(neighbors):
        other = [int(j) for j in candidates if j != i][:width]
        for j, weight in zip(other, weights, strict=True):
            previous = graph.get_edge_data(i, j, default={}).get("weight", 0.0)
            graph.add_edge(i, j, weight=previous + float(weight))
    return graph, index, weights


def partition(graph, values, total):
    import networkx as nx

    n = len(values)
    target = 23 if n >= 1000 else 14 if n >= 130 else 8
    target = max(5, round(target * (n / total) ** 0.40))
    minimum = 5 if n >= 600 else 3
    resolutions = (
        (3, 6, 9, 12, 17, 23, 32) if n >= 1000 else (0.8, 1.3, 2, 3, 4.5, 6.5, 9)
    )
    results, diagnostics = [], []
    for resolution in resolutions:
        groups = [
            sorted(group)
            for group in nx.community.louvain_communities(
                graph,
                resolution=resolution,
                seed=SEED,
            )
        ]
        sizes = np.array([len(g) for g in groups])
        median = float(np.median(sizes))
        tiny = int(sizes[sizes < minimum].sum())
        fit = sum(np.linalg.norm(values[g].mean(axis=0)) * len(g) for g in groups) / n
        loss = (
            abs(math.log(median / target))
            + 0.45 * abs(math.log(len(groups) * target / n))
            + 2 * tiny / n
            - 0.35 * fit
        )
        extra = {
            "resolution": resolution,
            "groups": len(groups),
            "median_size": median,
            "minimum_size": int(sizes.min()),
            "maximum_size": int(sizes.max()),
            "small_group_papers": tiny,
            "mean_centroid_similarity": round(float(fit), 6),
            "loss": round(float(loss), 6),
        }
        diagnostics.append(extra)
        results.append((loss, resolution, groups))
    _, chosen, groups = min(results, key=lambda row: (row[0], row[1]))
    retained = [g for g in groups if len(g) >= minimum]
    reassigned = set()
    if retained:
        centers = unit([values[g].mean(axis=0) for g in retained])
        for group in groups:
            if len(group) < minimum:
                best = int(np.argmax(unit(values[group].mean(axis=0)) @ centers.T))
                retained[best].extend(group)
                reassigned.update(group)
        groups = retained
    count_before_merge = len(groups)
    if len(groups) > 1:
        from scipy.cluster.hierarchy import fcluster, linkage

        centroids = unit([values[g].mean(axis=0) for g in groups])
        tree = linkage(centroids, method="complete", metric="euclidean")
        near = fcluster(tree, t=math.sqrt(2 * 0.025), criterion="distance")
        combined = {}
        for label, group in zip(near, groups, strict=True):
            combined.setdefault(int(label), []).extend(group)
        groups = list(combined.values())
    groups = sorted((sorted(g) for g in groups), key=lambda g: (-len(g), g[0]))
    return (
        groups,
        reassigned,
        {
            "selected_resolution": chosen,
            "target_median_size": target,
            "resolution_trials": diagnostics,
            "small_group_reassigned": len(reassigned),
            "near_identical_groups_merged": count_before_merge - len(groups),
        },
    )


def paper_evidence(qwen, paper, tokens):
    return {"title": paper["title"], "excerpt": qwen.clip(paper["text"], tokens)}


def valid_name(name):
    key = normal_key(name)
    return bool(
        key and key not in GENERIC and not re.fullmatch(r"(?:主题|方向|topic)\d+", key)
    )


def request_labels(qwen, batch, context, prompt, stage):
    reply = qwen.ask(
        stage,
        prompt,
        {**context, "groups": [g["input"] for g in batch]},
        LABEL_SCHEMA,
        94 * len(batch) + 65,
    )
    result = reply.get("topics", [])
    by_id = {row.get("id"): row for row in result}
    if len(result) != len(batch) or set(by_id) != {g["id"] for g in batch}:
        raise ModelReplyError("Qwen 主题命名回复缺少分组或编号重复")
    for group in batch:
        candidate = by_id[group["id"]]
        group["label"] = one_line(candidate["label"]).strip("。")
        group["description"] = one_line(candidate["description"])
        group["label_basis"] = "qwen"


def name_groups(qwen, groups, scope, *, fine, progress):
    stage = "fine_topic_labels" if fine else "overview_topic_labels"
    context = {"conference": scope["venue"], "field": scope["domain"]}
    prompt = FINE_PROMPT if fine else PARENT_PROMPT
    used = set()
    batch_size = 10 if fine else 6
    for start in range(0, len(groups), batch_size):
        batch = groups[start : start + batch_size]
        progress("topics", phase=stage, reviewed=start, queued=len(groups))
        try:
            request_labels(qwen, batch, context, prompt, stage)
        except ModelReplyError:
            for group in batch:
                try:
                    request_labels(qwen, [group], context, prompt, stage)
                except ModelReplyError:
                    group.update(label="", description="", label_basis="keywords")
        for group in batch:
            cues = group["keywords"]
            if not valid_name(group["label"]):
                words = cues[:3] or [group["sample"][0]["title"]]
                group.update(label=" · ".join(words), label_basis="keywords")
            name = group["label"]
            if normal_key(name) in used:
                for cue in cues + [group["sample"][0]["title"]]:
                    choice = f"{name} · {cue}"
                    if normal_key(choice) not in used:
                        group["label"] = choice
                        break
            if normal_key(group["label"]) in used:
                group["label"] = f"{name} · {group['id']}"
            if not group["description"]:
                group["description"] = (
                    "代表论文涉及"
                    + "、".join(cues[:4] or [group["sample"][0]["title"]])
                    + "。"
                )
            used.add(normal_key(group["label"]))
    progress("topics", phase=stage, reviewed=len(groups), queued=len(groups))


def select_examples(member_ids, values, rows):
    vector_set = values[member_ids]
    order = np.argsort(-(vector_set @ unit(vector_set.mean(axis=0))), kind="stable")
    sorted_ids = [member_ids[int(i)] for i in order]
    positions = dict.fromkeys(
        [0, min(1, len(order) - 1), len(order) // 2, (3 * len(order)) // 4]
    )
    return [rows[sorted_ids[p]] for p in positions]


def evidence_record(row):
    return {
        key: row.get(key, "")
        for key in (
            "id",
            "title",
            "url",
            "pdf",
            "text_kind",
            "text_paper_id",
            "text_url",
        )
    }


def complete_small(proposed, data, qwen):
    remaining = set(range(1, len(data) + 1))
    mentions = Counter(i for group in proposed for i in group["papers"])
    for group in proposed:
        group["papers"] = [
            i for i in group["papers"] if i in remaining and mentions[i] == 1
        ]
        remaining.difference_update(group["papers"])
    if not remaining:
        return
    directions = [
        {"direction": i, "label": group["label"], "scope": group["description"]}
        for i, group in enumerate(proposed, 1)
    ]
    reply = qwen.ask(
        "small_topic_completion",
        COMPLETE_SMALL_PROMPT,
        {"directions": directions, "papers": [p for p in data if p["i"] in remaining]},
        COMPLETE_SMALL_SCHEMA,
        24 * len(remaining) + 50,
    )
    results = reply.get("rows", [])
    if sorted(r["i"] for r in results) != sorted(remaining) or any(
        not 1 <= r["direction"] <= len(proposed) for r in results
    ):
        raise ModelReplyError("补全归类的论文编号或细主题编号不一致")
    for row in results:
        proposed[row["direction"] - 1]["papers"].append(row["i"])


def code_small(scope, decisions, indices, qwen, progress):
    rows = scope["papers"]
    data = []
    for number, pos in enumerate(indices, 1):
        r = rows[pos]
        item = paper_evidence(qwen, r, 80)
        item.update(
            i=number,
            field_evidence=qwen.clip(decisions[r["id"]].get("evidence") or "", 30),
        )
        data.append(item)
    progress("topics", phase="small_scope_coding", reviewed=0, queued=len(indices))
    groups = []
    maximum = min(len(indices), round(1.5 * math.sqrt(len(indices))))
    for attempt in range(2):
        hint = (
            ""
            if attempt == 0
            else "Combine related techniques into task families and account for each numbered paper."
        )
        try:
            reply = qwen.ask(
                "small_topic_assignment",
                SMALL_PROMPT,
                {
                    "field": scope["domain"],
                    "maximum_directions": maximum,
                    "hint": hint,
                    "papers": data,
                },
                SMALL_SCHEMA,
                580 + 20 * len(data),
            )
        except ModelReplyError:
            continue
        proposed = reply.get("topics", [])
        if (
            not 1 <= len(proposed) <= maximum
            or any(
                not valid_name(g["label"]) or not one_line(g["description"])
                for g in proposed
            )
            or len({normal_key(g["label"]) for g in proposed}) != len(proposed)
        ):
            continue
        try:
            complete_small(proposed, data, qwen)
        except ModelReplyError:
            continue
        proposed = [group for group in proposed if group["papers"]]
        for group in sorted(
            proposed, key=lambda g: (-len(g["papers"]), min(g["papers"]))
        ):
            members = [indices[i - 1] for i in sorted(group["papers"])]
            groups.append(
                {
                    "id": f"F{len(groups) + 1:03d}",
                    "members": members,
                    "sample": [rows[i] for i in members[:4]],
                    "label": one_line(group["label"]),
                    "description": one_line(group["description"]),
                    "label_basis": "qwen",
                }
            )
        break
    basis = "qwen_read"
    if not groups:
        from scipy.cluster.hierarchy import cut_tree, linkage

        from .models import Embeddings

        basis = "small_semantic_assignment"
        pairs = [rows[i]["title"] + "\n" + rows[i]["text"] for i in indices]
        values = unit(Embeddings().encode(pairs))
        labels = (
            cut_tree(linkage(values, method="ward"), n_clusters=[maximum]).ravel()
            if len(values) > 1
            else np.zeros(1, dtype=int)
        )
        for i, label in enumerate(sorted(set(labels.tolist())), 1):
            key = f"F{i:03d}"
            positions = [j for j, c in enumerate(labels) if c == label]
            members = [indices[j] for j in positions]
            groups.append(
                {
                    "id": key,
                    "members": members,
                    "sample": [rows[j] for j in members[:4]],
                    "input": {"id": key, "papers": [data[j] for j in positions[:4]]},
                }
            )
        for group, cues in zip(
            groups, keywords([g["sample"] for g in groups]), strict=True
        ):
            group["keywords"] = cues
        name_groups(qwen, groups, scope, fine=True, progress=progress)
    for group, cues in zip(
        groups, keywords([[rows[i] for i in g["members"]] for g in groups]), strict=True
    ):
        group["keywords"] = cues
    strengths = {
        rows[i]["id"]: {
            "basis": basis,
            "strength": "weak" if rows[i]["text_kind"] == "title" else "medium",
        }
        for i in indices
    }
    progress(
        "topics", phase="small_scope_coding", reviewed=len(indices), queued=len(indices)
    )
    return groups, strengths


def code_large(scope, indices, vectors, qwen, progress):
    rows = scope["papers"]
    usable = [i for i in indices if rows[i]["text_kind"] != "title"]
    core = usable if len(usable) > SMALL_LIMIT else indices
    core_set = set(core)
    outside = [i for i in indices if i not in core_set]
    values = unit(vectors[core])
    progress("topics", phase="semantic_neighborhoods")
    graph, index, weights = neighborhood(values)
    leaves, reassigned, diagnostics = partition(graph, values, len(indices))
    centers = unit([values[group].mean(axis=0) for group in leaves])
    fit_labels = np.empty(len(values), dtype=int)
    for j, group in enumerate(leaves):
        fit_labels[group] = j
    all_vectors = unit(vectors[indices])
    scores = all_vectors @ centers.T
    _, nearest = index.search(all_vectors, len(weights))
    for i, neigh in enumerate(nearest):
        ballots = np.bincount(fit_labels[neigh], weights=weights, minlength=len(leaves))
        scores[i] += 0.12 * ballots / weights.sum()
    positions = {i: p for p, i in enumerate(indices)}
    chosen = scores.argmax(axis=1)
    chosen[[positions[i] for i in core]] = fit_labels
    core_positions = {i: j for j, i in enumerate(core)}
    strengths = {}
    members = [[core[j] for j in g] for g in leaves]
    for i in outside:
        members[int(chosen[positions[i]])].append(i)
    for p, i in enumerate(indices):
        j = int(chosen[p])
        own = float(scores[p, j])
        scores[p, j] = -np.inf
        alt = int(scores[p].argmax())
        margin = own - float(scores[p, alt]) if len(leaves) > 1 else None
        title_only = rows[i]["text_kind"] == "title"
        moved = core_positions.get(i) in reassigned
        basis = (
            "title_similarity"
            if title_only
            else "neighbor_reassignment"
            if moved
            else "semantic_community"
        )
        if title_only or (margin is not None and margin < 0):
            strength = "weak"
        elif not moved and margin is not None and margin >= 0.035:
            strength = "strong"
        else:
            strength = "medium"
        strengths[rows[i]["id"]] = {
            "basis": basis,
            "strength": strength,
            "margin": None if margin is None else round(margin, 5),
            "alternative": f"F{alt + 1:03d}" if margin is not None else "",
        }
    groups = []
    keyword_sets = keywords([[rows[core[j]] for j in g] for g in leaves])
    for j, cluster in enumerate(leaves):
        key = f"F{j + 1:03d}"
        sample = select_examples([core[i] for i in cluster], vectors, rows)
        groups.append(
            {
                "id": key,
                "members": members[j],
                "sample": sample,
                "keywords": keyword_sets[j],
                "input": {
                    "id": key,
                    "terms": keyword_sets[j],
                    "papers": [paper_evidence(qwen, row, 45) for row in sample],
                },
            }
        )
    name_groups(qwen, groups, scope, fine=True, progress=progress)
    diagnostics.update(
        {
            "core_papers": len(core),
            "title_only_assigned_after_clustering": len(outside),
            "neighbor_count": len(weights),
            "graph_edges": graph.number_of_edges(),
        }
    )
    return groups, strengths, diagnostics


def build_overview(leaves, scope, vectors, qwen, progress):
    if len(leaves) <= 6 or vectors is None:
        labels = np.zeros(len(leaves), dtype=int)
    else:
        from scipy.cluster.hierarchy import cut_tree, linkage

        umbrella_count = min(12, max(2, round(math.sqrt(len(leaves)) * 0.87)))
        centers = unit([vectors[g["members"]].mean(axis=0) for g in leaves])
        labels = cut_tree(
            linkage(centers, method="ward"), n_clusters=[umbrella_count]
        ).ravel()
    groups = []
    for ind in sorted(set(labels.tolist())):
        children = [g for g, j in zip(leaves, labels, strict=True) if j == ind]
        children.sort(key=lambda g: (-len(g["members"]), g["id"]))
        cover = sum(len(g["members"]) for g in children)
        sample = [g["sample"][0] for g in children[:3]]
        cues = [g["label"] for g in children]
        groups.append(
            {"children": children, "count": cover, "sample": sample, "keywords": cues}
        )
    groups.sort(key=lambda g: (-g["count"], g["children"][0]["id"]))
    for i, group in enumerate(groups, 1):
        key = f"T{i:02d}"
        group.update(id=key, input={"id": key, "directions": group["keywords"]})
    if len(groups) == 1 and scope["domain"]:
        groups[0].update(
            label=scope["domain"],
            label_basis="scope",
            description="本次分析中纳入的专题论文及其具体研究方向。",
        )
    else:
        name_groups(qwen, groups, scope, fine=False, progress=progress)
    return groups


def review_replies(qwen, data):
    field = CHECK_SCHEMA["properties"]["topics"]
    schema = {
        **CHECK_SCHEMA,
        "properties": {
            "topics": {**field, "minItems": len(data), "maxItems": len(data)}
        },
    }
    try:
        rows = qwen.ask(
            "fine_label_review",
            CHECK_PROMPT,
            {"groups": data},
            schema,
            125 * len(data) + 85,
        ).get("topics", [])
    except ModelReplyError:
        rows = []
    expected = {row["id"]: row["paper_count"] for row in data}
    found = {
        r["id"]: r
        for r in rows
        if r["id"] in expected and 0 <= r["fits"] <= expected[r["id"]]
    }
    if len(found) == len(expected) or len(data) == 1:
        return found
    missing = [row for row in data if row["id"] not in found]
    middle = (len(missing) + 1) // 2
    for batch in (missing[:middle], missing[middle:]):
        if batch:
            found.update(review_replies(qwen, batch))
    return found


def review_taxonomy(scope, model, qwen, progress):
    leaves = sorted(
        (c for main in model["topics"] for c in main["children"]), key=lambda c: c["id"]
    )
    prior = {
        r["id"]: r
        for r in model.get("label_review", [])
        if r["status"] != "review_response_missing"
    }
    pending = [child for child in leaves if child["id"] not in prior]
    if not pending:
        return
    rows = {row["id"]: row for row in scope["papers"]}
    members = {}
    for pid, group in model["sub_assignments"].items():
        members.setdefault(group, []).append(rows[pid])
    used = {normal_key(child["label"]) for child in leaves}
    samples = {}
    for child in pending:
        group = members[child["id"]]
        written = set(
            child.get("label_sample_ids") or [p["id"] for p in child["representatives"]]
        )
        eligible = [p for p in group if p["id"] not in written]
        sample = [p for p in eligible if p["text_kind"] != "title"] or eligible or group
        sample.sort(key=lambda p: p["id"])
        sample = [
            sample[i]
            for i in np.linspace(0, len(sample) - 1, min(5, len(sample)), dtype=int)
        ]
        samples[child["id"]] = sample
    revised = False
    for start in range(0, len(pending), 12):
        batch = pending[start : start + 12]
        progress(
            "topics",
            phase="fine_label_review",
            reviewed=len(leaves) - len(pending) + start,
            queued=len(leaves),
        )
        data = [
            {
                "id": c["id"],
                "label": c["label"],
                "cues": c["keywords"][:5],
                "paper_count": len(samples[c["id"]]),
                "papers": [paper_evidence(qwen, p, 27) for p in samples[c["id"]]],
            }
            for c in batch
        ]
        checked = review_replies(qwen, data)
        for child in batch:
            identifier = child["id"]
            reply = checked.get(identifier)
            old_label = child["label"]
            state = {
                "id": identifier,
                "original_label": old_label,
                "paper_ids": [p["id"] for p in samples[identifier]],
            }
            if not reply:
                prior[identifier] = {
                    **state,
                    "label": old_label,
                    "status": "review_response_missing",
                }
                continue
            label = one_line(reply["label"]).strip("。")
            description = one_line(reply["description"])
            status = "kept"
            if valid_name(label) and description and normal_key(label) not in used:
                used.remove(normal_key(old_label))
                used.add(normal_key(label))
                child.update(
                    label=label, description=description, label_basis="qwen_reviewed"
                )
                status = "revised"
                revised = True
            prior[identifier] = {
                **state,
                "label": child["label"],
                "initial_fit_count": reply["fits"],
                "status": status,
            }
    model["label_review"] = [prior[child["id"]] for child in leaves]
    progress(
        "topics", phase="fine_label_review", reviewed=len(leaves), queued=len(leaves)
    )
    parents = model["topics"]
    if revised:
        for group in parents:
            group["keywords"] = [c["label"] for c in group["children"]]
        if len(parents) > 1 or not scope["domain"]:
            overview = [
                {
                    "id": p["id"],
                    "input": {"id": p["id"], "directions": p["keywords"]},
                    "keywords": p["keywords"],
                    "sample": p["representatives"],
                }
                for p in parents
            ]
            name_groups(qwen, overview, scope, fine=False, progress=progress)
            for parent, renamed in zip(parents, overview, strict=True):
                parent.update(
                    {k: renamed[k] for k in ("label", "description", "label_basis")}
                )


def discover(scope, decisions, vectors, qwen, progress):
    rows = scope["papers"]
    indices = [
        i
        for i, row in enumerate(rows)
        if decisions[row["id"]]["decision"] == "included"
    ]
    usable = sum(rows[i]["text_kind"] != "title" for i in indices)
    empty = {
        "included": len(indices),
        "usable": usable,
        "topics": [],
        "assignments": {},
        "sub_assignments": {},
        "assignment_signals": {},
        "diagnostics": {},
        "state": "empty",
    }
    if not indices:
        return empty
    if len(indices) <= SMALL_LIMIT:
        leaves, signals = code_small(scope, decisions, indices, qwen, progress)
        diagnostics = {"core_papers": len(indices)}
        strategy = "qwen_small_scope_coding"
        vectors = None
    else:
        leaves, signals, diagnostics = code_large(
            scope, indices, vectors, qwen, progress
        )
        strategy = "semantic_neighbor_communities"
    parents = build_overview(leaves, scope, vectors, qwen, progress)
    topics, assignments, sub = [], {}, {}
    for parent in parents:
        seen = []
        for child in parent["children"]:
            members = child["members"]
            child_id = child["id"]
            for i in members:
                assignments[rows[i]["id"]] = parent["id"]
                sub[rows[i]["id"]] = child_id
            weak = sum(signals[rows[i]["id"]]["strength"] == "weak" for i in members)
            seen.append(
                {
                    k: child[k]
                    for k in ("id", "label", "description", "label_basis", "keywords")
                }
                | {
                    "count": len(members),
                    "weak_assignments": weak,
                    "title_only": sum(rows[i]["text_kind"] == "title" for i in members),
                    "label_sample_ids": [p["id"] for p in child["sample"]],
                    "representatives": [
                        evidence_record(p) for p in child["sample"][:3]
                    ],
                }
            )
        topics.append(
            {
                k: parent[k]
                for k in (
                    "id",
                    "label",
                    "description",
                    "label_basis",
                    "keywords",
                    "count",
                )
            }
            | {
                "children": seen,
                "weak_assignments": sum(g["weak_assignments"] for g in seen),
                "title_only": sum(g["title_only"] for g in seen),
                "representatives": [evidence_record(p) for p in parent["sample"]],
            }
        )
    diagnostics["fine_topic_count"] = len(leaves)
    diagnostics["fine_topic_median_size"] = float(
        np.median([len(g["members"]) for g in leaves])
    )
    return {
        **empty,
        "topics": topics,
        "assignments": assignments,
        "sub_assignments": sub,
        "assignment_signals": signals,
        "diagnostics": diagnostics,
        "strategy": strategy,
        "state": "grouped",
    }
