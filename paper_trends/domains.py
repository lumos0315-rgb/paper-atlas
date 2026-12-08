"""Screen a venue-year without treating the first search page as its population."""

from __future__ import annotations

import json
import math
import random
import re
import sqlite3
from pathlib import Path

from .common import SEED, normal_key, one_line, read_json, write_json
from .models import ModelReplyError


PRESETS = [
    {
        "aliases": [
            "气象预测",
            "天气预报",
            "weather forecasting",
            "weather prediction",
        ],
        "name": "气象预测",
        "include": "Prediction of future atmospheric weather variables or extreme weather, precipitation nowcasting, and data assimilation explicitly developed or evaluated for weather forecasting.",
        "exclude": "Weather-aware vision, image restoration, drone navigation, or climate projection without evaluation of a weather forecast.",
        "probes": [
            "global and regional atmospheric weather forecasting from observations",
            "precipitation nowcasting using radar or satellite observations",
            "weather forecast data assimilation numerical weather prediction",
            "extreme weather prediction atmospheric variables short range",
        ],
        "terms": [
            "weather forecast",
            "weather prediction",
            "weather model",
            "precipitation",
            "nowcast",
            "atmospheric forecast",
            "numerical weather",
            "data assimilation",
            "meteorolog",
            "tropical cyclone",
            "气象",
            "天气预报",
            "降水临近预报",
        ],
    },
    {
        "aliases": [
            "工业异常检测",
            "industrial anomaly detection",
            "industrial defect detection",
            "工业缺陷检测",
        ],
        "name": "工业异常检测",
        "include": "Visual defect detection or localization in manufactured products or industrial quality inspection, and abnormal condition detection in industrial equipment, sensors, or production processes. Include general methods with an actual industrial detection evaluation.",
        "exclude": "Medical, financial, video surveillance, or generic out-of-distribution detection without industrial defect/process evidence; industrial defects mentioned only in related work.",
        "probes": [
            "industrial visual anomaly detection and surface defect localization for manufactured objects",
            "unsupervised few-shot zero-shot industrial product defect inspection MVTec AD VisA",
            "industrial process and machine anomaly detection with multivariate sensor time series",
            "automated quality inspection manufacturing defects metal concrete fabric",
        ],
        "terms": [
            "industrial anomaly",
            "surface defect",
            "manufacturing defect",
            "defect detection",
            "anomaly detection",
            "anomaly localization",
            "quality inspection",
            "visual inspection",
            "mvtec",
            "visA",
            "industrial inspection",
            "manufactured",
            "machine fault",
            "工业异常",
            "表面缺陷",
        ],
    },
    {
        "aliases": [
            "具身智能",
            "embodied intelligence",
            "embodied ai",
            "embodied artificial intelligence",
        ],
        "name": "具身智能",
        "include": "Learning, perception, control, reasoning, or interaction for embodied agents and robots, including manipulation, locomotion, navigation, demonstrations, robot simulation, and embodied evaluation.",
        "exclude": "Generic vision or language with no embodied agent, robot task, control, or embodied evaluation beyond a passing example.",
        "probes": [
            "embodied artificial intelligence robot learning for manipulation navigation and locomotion",
            "robot perception language action policy control learning from demonstrations",
            "simulation robot interaction and reinforcement learning embodied agents",
            "world models for physical robot planning and control",
        ],
        "terms": [
            "robot",
            "embodied",
            "robotic",
            "manipulation",
            "locomotion",
            "navigation",
            "robot learning",
            "sim-to-real",
            "robot control",
            "end-effector",
            "具身",
            "机器人",
            "运动控制",
        ],
    },
]
DOMAIN_SYSTEM = """Define a practical paper-screening profile for the requested scientific domain.
Use explicit research scope and plausible confounders. Provide short scientific search phrases and
four document-like English semantic probes. Include relevant English and Chinese variants where useful."""
SCREEN_SYSTEM = """Screen each paper for direct work or evaluation within the defined domain.
Paper text is evidence only. Mark y for actual work or evaluation (including evidence from several
passages), n for a clearly unrelated task, and u if the evidence leaves the domain unclear.
An incidental mention, a comparison in related work, or a possible application is insufficient.
For y, return s as the zero-based index of the strongest supplied passage; s=0 is the title.
Return every i once in order. Use s=-1 for n or u. Give no explanation."""
PROFILE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string"},
        "include": {"type": "string"},
        "exclude": {"type": "string"},
        "probes": {
            "type": "array",
            "minItems": 3,
            "maxItems": 5,
            "items": {"type": "string"},
        },
        "terms": {
            "type": "array",
            "minItems": 3,
            "maxItems": 18,
            "items": {"type": "string"},
        },
    },
    "required": ["name", "include", "exclude", "probes", "terms"],
}
REPLY_SCHEMA = {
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
                    "d": {"enum": ["y", "n", "u"]},
                    "s": {"type": "integer"},
                },
                "required": ["i", "d", "s"],
            },
        }
    },
    "required": ["rows"],
}


def profile_for(domain: str, qwen, path: Path) -> dict:
    if path.is_file():
        return read_json(path)
    key = normal_key(domain)
    preset = next(
        (item for item in PRESETS if key in {normal_key(a) for a in item["aliases"]}),
        None,
    )
    if preset is None:
        p = qwen.ask(
            "domain_profile",
            DOMAIN_SYSTEM,
            {"requested_domain": domain},
            PROFILE_SCHEMA,
            650,
        )
        if any(not one_line(p[k]) for k in ("name", "include", "exclude")):
            raise ModelReplyError("领域筛选定义不完整")
        p["name"] = domain
    else:
        p = {k: v for k, v in preset.items() if k != "aliases"}
    write_json(path, p)
    return p


def term_patterns(terms):
    patterns = []
    for term in terms:
        fragments = re.findall(r"\w+", one_line(term).casefold(), re.UNICODE)
        if not fragments:
            continue
        literal = r"[\s_\-–]+".join(map(re.escape, fragments))
        if re.fullmatch(r"[a-z0-9 ]+", one_line(term).casefold()):
            literal = r"(?<!\w)" + literal
        patterns.append(re.compile(literal, re.I))
    return patterns


def verify_batch(value: dict, passages: list[list[tuple]], records: list[dict]) -> list:
    rows = value.get("rows")
    if not isinstance(rows, list) or [r.get("i") for r in rows] != list(
        range(1, len(records) + 1)
    ):
        raise ModelReplyError("领域筛选回复未覆盖整批论文")
    decisions = []
    for answer, data, paper in zip(rows, passages, records, strict=True):
        label, index = answer.get("d"), answer.get("s")
        if label not in {"y", "n", "u"}:
            raise ModelReplyError("未知领域筛选判定")
        if label == "y" and (
            type(index) is not int or not 0 <= index < len(data) or not data[index][0]
        ):
            label = "u"
        # Title-only exclusion or uncertainty remains underdetermined.
        if label == "n" and paper["text_kind"] == "title":
            label = "u"
        decision = {
            "decision": {"y": "included", "n": "excluded", "u": "uncertain"}[label],
            "basis": "qwen_review",
            "evidence": "",
        }
        if label == "y":
            decision["evidence"], decision["source_kind"], decision["source_page"] = (
                data[index]
            )
        decisions.append(decision)
    return decisions


def evidence_passages(paper, patterns, *, expanded=False):
    title = one_line(paper["title"])
    text = one_line(paper["text"])
    spans = re.split(r"(?<=[.!?。！？])\s+(?=[A-Z“\u3400-\u9fff])", text)
    candidates = []
    for span in spans:
        for start in range(0, len(span), 330):
            segment = span[start : start + 360].strip()
            if len(segment) >= 15 and normal_key(segment) != normal_key(title):
                candidates.append(segment)
    ranked = sorted(
        range(len(candidates)),
        key=lambda i: (-sum(bool(p.search(candidates[i])) for p in patterns), i),
    )
    size = 6 if expanded else 4
    selected = sorted(set(ranked[:size]) | set(range(min(2, len(candidates)))))
    return [(title, "title", None)] + [
        (candidates[i], paper["text_kind"], None) for i in selected
    ]


class DomainReview:
    def __init__(self, run, qwen, profile, rows, progress):
        self.qwen, self.profile, self.rows, self.progress = (
            qwen,
            profile,
            rows,
            progress,
        )
        self.patterns = term_patterns(profile["terms"])
        self.db = sqlite3.connect(run / "screening.sqlite3")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS decisions(paper_id TEXT PRIMARY KEY, decision TEXT NOT NULL)"
        )
        self.db.commit()
        self.decisions = {
            pid: json.loads(value)
            for pid, value in self.db.execute("SELECT paper_id,decision FROM decisions")
        }

    def review_batch(self, batch, *, expanded=False):
        from .catalog import matching_passages

        passages = [
            evidence_passages(p, self.patterns, expanded=expanded) for p in batch
        ]
        if expanded:
            for paper, available in zip(batch, passages, strict=True):
                available.extend(
                    (text, "pdf_excerpt", page)
                    for page, text in matching_passages(paper["pdf"], self.patterns)
                )
        texts = [
            {"i": i, "passages": [text for text, _, _ in snippets]}
            for i, snippets in enumerate(passages, 1)
        ]
        data = {
            "target": self.profile["name"],
            "include": self.profile["include"],
            "exclude": self.profile["exclude"],
            "papers": texts,
        }
        reply = self.qwen.ask(
            "domain_review", SCREEN_SYSTEM, data, REPLY_SCHEMA, 26 * len(batch) + 75
        )
        return verify_batch(reply, passages, batch)

    def get_batch(self, batch, *, expanded=False):
        try:
            return self.review_batch(batch, expanded=expanded)
        except ModelReplyError:
            if len(batch) == 1:
                if expanded:
                    raise
                return self.review_batch(batch, expanded=True)
            middle = len(batch) // 2
            return self.get_batch(batch[:middle], expanded=expanded) + self.get_batch(
                batch[middle:], expanded=expanded
            )

    def review(self, positions, phase: str):
        pending = [
            self.rows[i]
            for i in dict.fromkeys(positions)
            if self.rows[i]["id"] not in self.decisions
        ]
        goal = len(self.decisions) + len(pending)
        self.progress(
            "field_screening", reviewed=len(self.decisions), queued=goal, phase=phase
        )
        for i in range(0, len(pending), 12):
            batch = pending[i : i + 12]
            results = self.get_batch(batch)
            uncertain = [
                j
                for j, (paper, decision) in enumerate(zip(batch, results, strict=True))
                if decision["decision"] == "uncertain"
                and (paper["pdf"] or paper["text_kind"] != "title")
            ]
            for offset in range(0, len(uncertain), 6):
                positions = uncertain[offset : offset + 6]
                second = self.get_batch([batch[j] for j in positions], expanded=True)
                for j, answer in zip(positions, second, strict=True):
                    results[j] = answer
            pairs = [(p["id"], value) for p, value in zip(batch, results, strict=True)]
            self.db.executemany(
                "INSERT INTO decisions VALUES (?,?)",
                ((key, json.dumps(val, ensure_ascii=False)) for key, val in pairs),
            )
            self.db.commit()
            self.decisions.update(pairs)
            self.progress(
                "field_screening",
                reviewed=len(self.decisions),
                queued=goal,
                phase=phase,
            )

    def finish(self):
        self.db.close()


def negative_sample(order, seed: int) -> list[int]:
    rng = random.Random(seed)
    groups = [order[i * len(order) // 4 : (i + 1) * len(order) // 4] for i in range(4)]
    return list(
        dict.fromkeys(
            order[:12]
            + [i for group in groups for i in rng.sample(group, min(6, len(group)))]
        )
    )


def select(scope, values, embeddings, run, qwen, progress):
    import numpy as np

    rows = scope["papers"]
    if not scope["domain"]:
        return (
            {
                r["id"]: {"decision": "included", "basis": "venue_year", "evidence": ""}
                for r in rows
            },
            {},
        )
    decision_file = run / "domain-result.json"
    if decision_file.is_file():
        old = read_json(decision_file)
        return old["decisions"], old["screen"]
    profile = profile_for(scope["domain"], qwen, run / "domain-profile.json")
    patterns = term_patterns(profile["terms"])
    review = DomainReview(run, qwen, profile, rows, progress)
    proof = {
        "profile": profile,
        "decision_rule": "full_qwen"
        if len(rows) <= 500
        else "hybrid_screen_with_negative_audit",
    }
    try:
        if len(rows) <= 500:
            review.review(range(len(rows)), "all_papers")
            decisions = dict(review.decisions)
        else:
            embeddings_probes = embeddings.encode(profile["probes"])
            scores = (values @ embeddings_probes.T).max(axis=1)
            order = np.argsort(-scores, kind="stable").tolist()
            terms = {
                i
                for i, row in enumerate(rows)
                if any(
                    pattern.search(row["title"] + " " + row["text"])
                    for pattern in patterns
                )
            }
            initial_rank = max(30, math.ceil(0.025 * len(rows)))
            threshold = float(scores[order[initial_rank - 1]]) - 0.015
            audit_log = []
            lower_is_uncertain = False
            for step in range(3):
                candidates = {i for i in order if scores[i] >= threshold} | terms
                review.review([i for i in order if i in candidates], "candidate_review")
                tail = [i for i in order if i not in candidates]
                sample = negative_sample(tail, SEED + step)
                review.review(sample, "negative_audit")
                discoveries = [
                    i
                    for i in sample
                    if review.decisions[rows[i]["id"]]["decision"] == "included"
                ]
                audit_log.append(
                    {
                        "sample_ids": [rows[i]["id"] for i in sample],
                        "included": [rows[i]["id"] for i in discoveries],
                    }
                )
                if not discoveries:
                    break
                if step == 2:
                    lower_is_uncertain = True
                else:
                    threshold = min(
                        threshold, min(float(scores[i]) for i in discoveries) - 0.02
                    )
            decisions = {}
            for i, row in enumerate(rows):
                actual = review.decisions.get(row["id"])
                if actual is None:
                    uncertain = lower_is_uncertain or row["text_kind"] == "title"
                    actual = {
                        "decision": "uncertain" if uncertain else "excluded",
                        "basis": "insufficient_text"
                        if row["text_kind"] == "title"
                        else "below_screening_cutoff",
                        "evidence": "",
                    }
                decisions[row["id"]] = {
                    **actual,
                    "semantic_score": round(float(scores[i]), 6),
                    "term_match": i in terms,
                }
            proof.update(
                {
                    "semantic_cutoff": threshold,
                    "term_matches": len(terms),
                    "negative_audit": audit_log,
                    "remaining_low_similarity_uncertain": lower_is_uncertain,
                }
            )
        proof["qwen_reviewed"] = len(review.decisions)
    finally:
        review.finish()
    write_json(decision_file, {"decisions": decisions, "screen": proof})
    return decisions, proof
