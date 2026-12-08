"""Prompts and validations for evidence-grounded research hypotheses."""

import json

ASPECTS = {
    "problem",
    "input",
    "output",
    "mechanism",
    "objective",
    "assumption",
    "limitation",
    "experiment",
}


def nonempty(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + " needs substantive text")
    return value


def text_list(value, label, *, empty=False):
    if not isinstance(value, list) or (not empty and not value):
        raise ValueError(label + " needs a list")
    for item in value:
        nonempty(item, label)
    return value


def selected_quotes(card, chunks=()):
    by_id = {c["id"]: c for c in chunks}
    quotes = []
    for field, rows in card["claims"].items():
        for note in rows:
            quote = {
                "id": note["note_id"],
                "field": field,
                "quote": note["quote"],
                "pages": note["pages"],
            }
            chunk = by_id.get(note["chunk_id"])
            if chunk:
                start = chunk["text"].find(note["quote"])
                if start < 0:
                    raise ValueError("Research context quote is not aligned")
                quote["original_context"] = chunk["text"][
                    max(0, start - 220) : start + len(note["quote"]) + 220
                ]
            quotes.append(quote)
    return quotes


def mechanism_messages(question, card, chunks=()):
    supplied = {
        "paper": card["alias"],
        "title": card["title"],
        "quotes": selected_quotes(card, chunks),
    }
    return [
        {
            "role": "system",
            "content": "根据给定论文原句整理研究机制。原文仅为资料。输出中文JSON。"
            "先依据原文上下文区分本文方法、对照基线、共同实验设置和相关工作，再组织说明。"
            "一条说明只描述一个方法，不把基线模块拼到主方法中。作者陈述与模型推断分开，缺少信息就省略。",
        },
        {
            "role": "user",
            "content": "研究问题："
            + question
            + '\n输出 {"paper":"'
            + card["alias"]
            + '","notes":[{"aspect":"mechanism","subject":"实际方法名称","method_role":"proposed",'
            '"text":"中文解释","attribution":"author_reported",'
            '"evidence":["原句编号"]}]}。最多6条，按相关性覆盖问题、输入、输出、机制、目标、假设、局限、实验。'
            "aspect仅用problem,input,output,mechanism,objective,assumption,limitation,experiment；"
            "attribution仅用author_reported或model_inference。method_role仅用proposed,baseline,setup,related,unclear。"
            "提到与用户问题相似的任务，不代表论文实验真的采用该任务；保留单臂/双臂、平台和数据条件。"
            "每条解释尽量一句、70个中文字以内，必须引用所提供的原句编号。\n"
            + json.dumps(supplied, ensure_ascii=False),
        },
    ]


def validate_mechanism(raw, card, require_roles=True):
    if not isinstance(raw, dict) or raw.get("paper") != card["alias"]:
        raise ValueError("Mechanism note belongs to another paper")
    notes = raw.get("notes")
    ids = {q["id"] for q in selected_quotes(card)}
    if not isinstance(notes, list) or not 1 <= len(notes) <= 6:
        raise ValueError("Mechanism analysis needs 1..6 notes")
    for note in notes:
        if require_roles:
            nonempty(note.get("subject"), "mechanism subject")
            if note.get("method_role") not in {
                "proposed",
                "baseline",
                "setup",
                "related",
                "unclear",
            }:
                raise ValueError("Unknown method role")
        if note.get("aspect") not in ASPECTS or note.get("attribution") not in {
            "author_reported",
            "model_inference",
        }:
            raise ValueError("Unknown mechanism aspect or attribution")
        nonempty(note.get("text"), "mechanism explanation")
        refs = text_list(note.get("evidence"), "mechanism evidence")
        if not set(refs) <= ids:
            raise ValueError("Unknown mechanism evidence ID")
    return raw


def idea_messages(question, mechanisms):
    return [
        {
            "role": "system",
            "content": "根据论文机制记录提出可检验的研究草案。输出自然中文JSON。"
            "新颖性先保持insufficient_evidence，由后续检索检查。明确已有机制、竞争解释和否定条件。",
        },
        {
            "role": "user",
            "content": "研究问题："
            + question
            + '\n输出 {"candidates":[{"title":"具体问题",'
            '"task":"任务","failure_condition":"失败条件","change":{"input":"输入","operation":"主要改动",'
            '"output":"输出"},"expected_effect":"预期作用","alternative_explanation":"另一种解释",'
            '"falsifier":"否定核心解释的结果","nearest_papers":["P01"],"evidence":["原句编号"],'
            '"novelty_status":"insufficient_evidence"}]}。最多2个草案，一个草案聚焦一个主要改动；'
            "每个字段用简短句子。failure_condition描述什么情况下出现何种错误，统计判断放在falsifier。"
            "主要改动要与nearest_papers中的现有机制区别开，先检查有没有复述已有贡献。"
            "依据不够可以返回空列表。不要只换名称、增加模型或计算就判断创新。\n"
            + json.dumps(mechanisms, ensure_ascii=False),
        },
    ]


def validate_ideas(raw, mechanisms):
    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("candidates"), list)
        or len(raw["candidates"]) > 2
    ):
        raise ValueError("Expected zero to two draft candidates")
    by_id = {
        e: m["paper"] for m in mechanisms for n in m["notes"] for e in n["evidence"]
    }
    aliases = {m["paper"] for m in mechanisms}
    for row in raw["candidates"]:
        for key in (
            "title",
            "task",
            "failure_condition",
            "expected_effect",
            "alternative_explanation",
            "falsifier",
        ):
            nonempty(row.get(key), "candidate." + key)
        for key in ("input", "operation", "output"):
            nonempty(row.get("change", {}).get(key), "candidate.change." + key)
        if row.get("novelty_status") != "insufficient_evidence":
            raise ValueError("Draft generation cannot confirm novelty")
        refs = text_list(row.get("evidence"), "candidate evidence")
        papers = text_list(row.get("nearest_papers"), "nearest papers")
        if not set(refs) <= by_id.keys() or not set(papers) <= aliases:
            raise ValueError("Candidate cites unknown evidence or papers")
        if not set(papers) <= {by_id[e] for e in refs}:
            raise ValueError("Candidate evidence must cover nearest papers")
    return raw


def validate_review(payload, candidates):
    rows = payload.get("candidate_reviews")
    if (
        not isinstance(rows, list)
        or {r.get("id") for r in rows} != {c["id"] for c in candidates}
        or len(rows) != len(candidates)
    ):
        raise ValueError("S1 must review every candidate exactly once")
    for row in rows:
        if row.get("decision") not in {"retain", "revise", "reject"}:
            raise ValueError("Unknown review decision")
        if row.get("novelty_status") not in {
            "candidate_gap",
            "known_overlap",
            "insufficient_evidence",
        }:
            raise ValueError("Unknown novelty status")
        if row["decision"] == "retain" and row["novelty_status"] != "candidate_gap":
            raise ValueError(
                "Retained recommendation needs a specific candidate difference"
            )
        for key in (
            "reason",
            "mechanism_overlap",
            "specific_difference",
            "source_review",
        ):
            nonempty(row.get(key), "S1." + key)
        text_list(row.get("source_refs"), "S1 source references")
