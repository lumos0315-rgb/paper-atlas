"""Render Markdown, chart images, and checkable counts from the same rows."""

from __future__ import annotations

import collections
import csv
import io
import re
from pathlib import Path
from urllib.parse import urlparse

from .charts import COLORS, bars, donut, wrap
from .common import one_line, write_json, write_text


COVERAGE_LABELS = {
    "official_proceedings_index_checked": "官方论文集索引",
    "official_proceedings_volumes_checked": "官方论文集卷次",
    "official_accepted_list_scope_checked": "官方录用论文清单",
    "official_programme_scope_checked": "官方会议日程清单",
}


def md(value: str) -> str:
    return re.sub(r"([\\\[\]|<>*_])", r"\\\1", one_line(value))


def source_link(row: dict, *, text: bool = False) -> str:
    url = row.get("text_url" if text else "url", "")
    if urlparse(url).scheme in {"https", "http"}:
        url = url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
        return f"[{md(row['id'])}]({url})"
    if row.get("pdf"):
        return f"[{md(row['id'])}](<{row['pdf']}>)"
    return "`" + str(row["id"]).replace("`", "") + "`"


def csv_file(path: Path, fieldnames: list[str], rows):
    def format_value(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "@", "+", "-")):
            return "'" + value
        return value

    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: format_value(row.get(k, "")) for k in fieldnames})
    write_text(path, "\ufeff" + stream.getvalue())


def shares(rows: list[dict], denominator: int) -> list[dict]:
    if not denominator:
        return rows
    units = [1000 * row["count"] // denominator for row in rows]
    total = round(1000 * sum(row["count"] for row in rows) / denominator)
    order = sorted(
        range(len(rows)), key=lambda i: (-(1000 * rows[i]["count"] % denominator), i)
    )
    for i in order[: total - sum(units)]:
        units[i] += 1
    return [
        {
            **row,
            "share": round(100 * row["count"] / denominator, 6),
            "display_share": u / 10,
        }
        for row, u in zip(rows, units, strict=True)
    ]


def child_rows(topic: dict) -> list[dict]:
    return shares(topic["children"], topic["count"])


def assemble(scope, decisions, discovered):
    counts = collections.Counter(v["decision"] for v in decisions.values())
    if set(decisions) != {p["id"] for p in scope["papers"]}:
        raise ValueError("会议论文清单与筛选结果不一致")
    included = {
        key for key, value in decisions.items() if value["decision"] == "included"
    }
    assigned = discovered["assignments"]
    sub = discovered["sub_assignments"]
    signals = discovered["assignment_signals"]
    if set(assigned) != included or set(sub) != included or set(signals) != included:
        raise ValueError("所有纳入论文都必须有一个主方向、一个细主题及归类依据")
    topics = [
        {**row, "color": COLORS[i % len(COLORS)]}
        for i, row in enumerate(discovered["topics"])
    ]
    parent_counts = {topic["id"]: topic["count"] for topic in topics}
    leaves = [c for t in topics for c in t["children"]]
    leaf_counts = {c["id"]: c["count"] for c in leaves}
    child_parents = {c["id"]: t["id"] for t in topics for c in t["children"]}
    if (
        len(parent_counts) != len(topics)
        or len(leaf_counts) != len(leaves)
        or collections.Counter(assigned.values()) != parent_counts
        or collections.Counter(sub.values()) != leaf_counts
        or any(child_parents.get(cid) != assigned[pid] for pid, cid in sub.items())
        or any(
            s.get("alternative") and s["alternative"] not in leaf_counts
            for s in signals.values()
        )
    ):
        raise ValueError("主题篇数、备选主题或论文的上下级归属不一致")
    return shares(topics, len(included)), counts


def fine_rows(topics, denominator):
    rows = [
        {
            **child,
            "parent": topic["label"],
            "parent_id": topic["id"],
            "color": topic["color"],
        }
        for topic in topics
        for child in topic["children"]
    ]
    rows.sort(key=lambda row: (-row["count"], row["id"]))
    return shares(rows, denominator)


def write_csvs(run, scope, decisions, model, topics):
    flat, names = [], {}
    for row in topics:
        names[row["id"]] = row["label"]
        flat.append(
            {
                **row,
                "level": "overview",
                "parent_id": "",
                "denominator": model["included"],
                "whole_share": row["share"],
            }
        )
        for child in child_rows(row):
            names[child["id"]] = child["label"]
            flat.append(
                {
                    **child,
                    "level": "fine",
                    "parent_id": row["id"],
                    "denominator": row["count"],
                    "whole_share": round(100 * child["count"] / model["included"], 6),
                }
            )
    for row in flat:
        row["representative_ids"] = " | ".join(
            p["id"] for p in row.get("representatives", [])
        )
        row["keywords"] = " | ".join(row.get("keywords", []))
    csv_file(
        run / "topics.csv",
        [
            "id",
            "label",
            "level",
            "parent_id",
            "count",
            "denominator",
            "share",
            "display_share",
            "whole_share",
            "weak_assignments",
            "title_only",
            "label_basis",
            "description",
            "keywords",
            "representative_ids",
        ],
        flat,
    )
    papers = []
    for row in scope["papers"]:
        pid = row["id"]
        decision = decisions[pid]
        main = model["assignments"].get(pid, "")
        sub = model["sub_assignments"].get(pid, "")
        signal = model["assignment_signals"].get(pid, {})
        evidence = decision.get("evidence")
        in_title = (
            evidence
            and one_line(evidence).casefold() in one_line(row["title"]).casefold()
        )
        alternative = signal.get("alternative", "")
        papers.append(
            {
                **row,
                "domain_decision": decision["decision"],
                "basis": decision["basis"],
                "evidence": evidence,
                "evidence_source": "title" if in_title else decision.get("source_kind"),
                "evidence_page": decision.get("source_page"),
                "semantic_score": decision.get("semantic_score"),
                "term_match": decision.get("term_match"),
                "topic_id": main,
                "topic": names.get(main, ""),
                "subtopic_id": sub,
                "subtopic": names.get(sub, ""),
                "assignment_basis": signal.get("basis"),
                "assignment_strength": signal.get("strength"),
                "assignment_margin": signal.get("margin"),
                "alternative_subtopic_id": alternative,
                "alternative_subtopic": names.get(alternative, ""),
            }
        )
    csv_file(
        run / "papers.csv",
        [
            "id",
            "title",
            "year",
            "venue",
            "source",
            "track",
            "url",
            "pdf",
            "doi",
            "arxiv",
            "text_kind",
            "text_paper_id",
            "text_url",
            "domain_decision",
            "basis",
            "evidence",
            "evidence_source",
            "evidence_page",
            "semantic_score",
            "term_match",
            "topic_id",
            "topic",
            "subtopic_id",
            "subtopic",
            "assignment_basis",
            "assignment_strength",
            "assignment_margin",
            "alternative_subtopic_id",
            "alternative_subtopic",
        ],
        papers,
    )


def coverage_notes(scope, screen, counts, strengths, included):
    c = scope["coverage"]
    notes = [
        f"- 本地会议清单去重后 {c['unique_papers']:,} 篇，其中可定位 PDF {c['pdfs']:,} 篇，"
        f"有摘要 {c['abstracts']:,} 篇，正文前页 {c['front_texts']:,} 篇，仅题名 {c['title_only']:,} 篇。"
    ]
    if scope["editions"]:
        edition = scope["editions"][0]
        source = COVERAGE_LABELS.get(edition.get("coverage"), "会议论文清单")
        notes.append(
            f"- 录用范围按本地记录的{source}核对。其他轨道 {c['secondary_tracks']:,} 篇，"
            f"归档范围待核 {c['unverified_scope_rows']:,} 条，清单外的本地文件 {c['local_files_outside_catalogue']:,} 条。"
        )
        if c["unlabelled_main_track"]:
            notes.append(
                f"- {c['unlabelled_main_track']:,} 条无单独轨道标记，按本地录用清单口径纳入。"
            )
    if scope["domain"] and c["unique_papers"]:
        notes.append(
            f"- 领域筛选纳入 {included:,} 篇、排除 {counts['excluded']:,} 篇、"
            f"领域相关性证据不足 {counts['uncertain']:,} 篇。专题图表以纳入的 {included:,} 篇为分母。"
        )
        if screen.get("qwen_reviewed"):
            notes.append(
                f"- 本地 Qwen 逐篇判读领域相关性 {screen['qwen_reviewed']:,} 篇，判定和出处见逐篇清单。"
            )
    if included:
        notes.append(
            f"- 每篇纳入论文计入一个细主题，并由细主题汇总到主方向。归类信号弱 {strengths['weak']:,} 篇，"
            "对应论文仍计入其具体主题。逐篇表同时保留归类依据及可用的备选方向。"
        )
    return notes


def write_report(
    run: Path, scope: dict, decisions: dict, screen: dict, model: dict, snapshot: dict
):
    topics, counts = assemble(scope, decisions, model)
    n = counts["included"]
    fine = fine_rows(topics, n)
    strengths = collections.Counter(
        v["strength"] for v in model["assignment_signals"].values()
    )
    title = f"{scope['year']} {md(scope['venue'])}" + (
        f" · {md(scope['domain'])}" if scope["domain"] else ""
    )
    lines = [
        f"# {title} 研究热点",
        "",
        f"本地档案快照 {snapshot['created']}。统计单位为去重后的论文。",
        "",
    ]
    files = []
    if n:
        top = fine[:12]
        median = model["diagnostics"]["fine_topic_median_size"]
        lines += [
            f"纳入并归类 **{n:,} 篇**，共 **{len(fine):,} 个细主题**，"
            f"每个细主题的篇数中位数为 **{median:g}**。",
            "",
            "## 细分热点",
            "",
            f"篇数最多的细主题是**{md(top[0]['label'])}**，共 {top[0]['count']:,} 篇。"
            f"{md(top[0]['description'])}",
            "",
        ]
        displayed = (
            f"前 {len(top)} 个细主题"
            if len(top) < len(fine)
            else f"{len(fine)} 个细主题"
        )
        files += bars(
            scope,
            top,
            n,
            model["usable"],
            run,
            subtitle=f"{displayed}  ·  共 {len(fine):,} 个细主题  ·  {n:,} 篇",
        )
        lines += ["![细分热点按论文篇数排序](topics-bar.png)", ""]
        if len(topics) > 1:
            files += bars(
                scope,
                topics,
                n,
                model["usable"],
                run,
                file="topics-overview-bar",
                subtitle=f"{len(topics)} 个主方向  ·  {n:,} 篇",
            )
            if scope["detail"]:
                lines += ["![主方向概览](topics-overview-bar.png)", ""]
        if 2 <= len(fine) <= 6:
            files += donut(scope, fine, n, model["usable"], run, subtitle="细主题占比")
            lines += ["![细主题占比](topics-donut.png)", ""]
        elif 2 <= len(topics) <= 8:
            files += donut(
                scope, topics, n, model["usable"], run, subtitle="主方向占比"
            )
        detail = next((topic for topic in topics if len(topic["children"]) > 1), None)
        if scope["detail"] and detail and len(topics) > 1:
            children = child_rows(detail)
            title_detail = wrap(
                f"{scope['year']} {scope['venue']} · {detail['label']}", 76
            )
            files += bars(
                scope,
                children[:12],
                detail["count"],
                detail["count"] - detail["title_only"],
                run,
                file="topics-detail",
                title=title_detail,
                highlight=detail["color"],
                subtitle=f"细主题篇数前 {min(len(children), 12)} 项  ·  组内 {detail['count']:,} 篇",
            )
            lines += ["![主方向内细主题](topics-detail.png)", ""]
    elif not scope["coverage"]["unique_papers"]:
        years = "、".join(map(str, scope["available_years"])) or "暂无可核对的会议届次"
        lines += [f"本地此会议的可见年份为 {years}。所选届次可纳入论文为 0 篇。", ""]
    else:
        lines += [
            f"所选领域确认纳入 0 篇，领域相关性证据不足 {counts['uncertain']:,} 篇。",
            "",
        ]
    lines += [
        "## 范围与口径",
        "",
        *coverage_notes(scope, screen, counts, strengths, n),
        "",
    ]
    if n:
        whole = {r["id"]: r["display_share"] for r in fine}
        lines += ["## 完整主题表", ""]
        for topic in topics:
            lines += [
                f"### {md(topic['label'])} · {topic['count']:,} 篇",
                "",
                md(topic["description"]),
                "",
                "| 细主题 | 篇数 | 总占比 | 信号弱 | 代表论文 |",
                "|---|---:|---:|---:|---|",
            ]
            for child in child_rows(topic):
                references = child["representatives"][: 3 if n <= 35 else 1]
                citation = "；".join(
                    f"{md(p['title'])} {source_link(p, text=True)}" for p in references
                )
                lines.append(
                    f"| {md(child['label'])} | {child['count']:,} | {whole[child['id']]:.1f}% |"
                    f" {child['weak_assignments']:,} | {citation} |"
                )
            lines.append("")
    lines.append(
        "[逐篇归类 CSV](papers.csv) · [完整主题统计 CSV](topics.csv) · [运行记录](manifest.json)"
    )
    write_csvs(run, scope, decisions, model, topics)
    result = {
        "report": "report.md",
        "charts": files,
        "scope_papers": scope["coverage"]["unique_papers"],
        "included": n,
        "classified": len(model["sub_assignments"]),
        "themes": len(topics),
        "fine_themes": len(fine),
        "weak_assignments": strengths["weak"],
        "report_kind": model["state"],
    }
    write_json(
        run / "summary.json",
        {
            "scope": {k: scope[k] for k in ("year", "venue", "domain")},
            "coverage": scope["coverage"],
            "screening": dict(counts),
            "strengths": dict(strengths),
            "topics": topics,
            "fine_topics": fine,
            "state": model["state"],
            **result,
        },
    )
    write_text(run / "report.md", "\n".join(lines) + "\n")
    return result
