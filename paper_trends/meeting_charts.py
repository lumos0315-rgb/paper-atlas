"""Render a compact, projection-ready chart set from a completed conference report."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

import matplotlib

matplotlib.use("Agg")

from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.colors import to_rgb
from matplotlib.font_manager import FontProperties
from matplotlib.patches import FancyBboxPatch, Rectangle
from matplotlib.textpath import TextToPath

from .common import FONT, read_json, write_json


PAGE = (16, 9)
DPI = 240
BACKGROUND = "#F1F5F4"
INK = "#182F37"
HEADER = "#143640"
MUTED = "#50676E"
ON_HEADER = "#C6DCD9"
WHITE = "#FFFFFF"
TRACK = "#E3ECEC"
PALETTE = (
    "#087773",
    "#4166A2",
    "#985673",
    "#7861A3",
    "#9B6234",
    "#3F795C",
    "#B0574D",
    "#437A96",
    "#706931",
    "#655D88",
    "#3A6560",
    "#9C5644",
)
MARGIN = 0.045
GUTTER = 0.016
DETAIL_TOP = 0.774
DETAIL_BOTTOM = 0.112
SECTION_GAP = 0.006
HEADER_LINE = 0.017
BODY_LINE = 0.018
TEXT_METRICS = TextToPath()


@dataclass(frozen=True)
class TopicRow:
    topic_id: str
    lines: tuple[str, ...]
    count: int
    height: float


@dataclass(frozen=True)
class Section:
    parent_id: str
    label: tuple[str, ...]
    color: str
    rows: tuple[TopicRow, ...]
    heading_height: float

    @property
    def height(self):
        return self.heading_height + sum(row.height for row in self.rows) + SECTION_GAP


def blend(a, b, ratio):
    return tuple(
        (1 - ratio) * x + ratio * y for x, y in zip(to_rgb(a), to_rgb(b), strict=True)
    )


@lru_cache(maxsize=8192)
def measure(text, size, bold_latin=False):
    prop = (
        FontProperties(family="DejaVu Sans", weight="bold", size=size)
        if bold_latin
        else FontProperties(fname=str(FONT), size=size)
    )
    width, _, _ = TEXT_METRICS.get_text_width_height_descent(text, prop, ismath=False)
    return width / (PAGE[0] * 72)


def lines_for(text, width, size):
    text = " ".join(text.split())
    parts = re.findall(r"[A-Za-z0-9][A-Za-z0-9./_+-]*|\s+|.", text)
    lines = []
    line = ""
    for part in parts:
        if measure(line + part, size) <= width:
            line += part
            continue
        if line.strip():
            lines.append(line.strip())
        line = part.lstrip()
        while line and measure(line, size) > width:
            cut = max(
                i for i in range(1, len(line)) if measure(line[:i], size) <= width
            )
            lines.append(line[:cut])
            line = line[cut:]
    if line.strip():
        lines.append(line.strip())
    return tuple(lines)


def load_topics(run):
    summary = read_json(run / "summary.json")
    manifest = read_json(run / "manifest.json")
    parents = sorted(summary["topics"], key=lambda r: (-r["count"], r["id"]))
    total = summary["classified"]
    if not parents or total != summary["included"] or total != manifest["classified"]:
        raise ValueError("需要一份已经为所有纳入论文完成分类的会议报告")
    fine = {}
    for j, parent in enumerate(parents):
        parent["color"] = PALETTE[j % len(PALETTE)]
        parent["children"].sort(key=lambda r: (-r["count"], r["id"]))
        if parent["count"] != sum(row["count"] for row in parent["children"]):
            raise ValueError(f"主方向 {parent['id']} 的汇总篇数不一致")
        for row in parent["children"]:
            if row["id"] in fine or not row["label"].strip() or row["count"] <= 0:
                raise ValueError(f"细主题 {row['id']} 的名称、编号或篇数有误")
            fine[row["id"]] = {
                **row,
                "parent_id": parent["id"],
                "color": parent["color"],
            }
    if len(set(p["id"] for p in parents)) != len(parents):
        raise ValueError("主方向编号重复")
    counts = Counter()
    paper_ids = set()
    with (run / "papers.csv").open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["domain_decision"] != "included":
                continue
            topic = fine.get(row["subtopic_id"])
            if (
                topic is None
                or row["topic_id"] != topic["parent_id"]
                or row["id"] in paper_ids
                or row["subtopic"] != topic["label"]
            ):
                raise ValueError(f"论文 {row['id']} 的细主题不明确或上下级不匹配")
            counts[topic["id"]] += 1
            paper_ids.add(row["id"])
    if (
        counts != {key: row["count"] for key, row in fine.items()}
        or sum(counts.values()) != total
        or len(fine) != summary["fine_themes"]
    ):
        raise ValueError("逐篇清单、主题表和图表的计数不一致")
    return summary, manifest, parents, fine


def new_page():
    fig = plt.figure(figsize=PAGE, dpi=DPI, facecolor=BACKGROUND)
    ax = fig.add_axes((0, 0, 1, 1), xlim=(0, 1), ylim=(0, 1))
    ax.set_axis_off()
    return fig, ax


def text(
    ax, x, y, label, size, *, color=INK, align="left", weight="normal", latin=False
):
    font = (
        FontProperties(family="DejaVu Sans", weight=weight)
        if latin
        else FontProperties(fname=str(FONT))
    )
    return ax.text(
        x,
        y,
        label,
        color=color,
        fontsize=size,
        fontproperties=font,
        ha=align,
        va="center",
        linespacing=1.04,
        parse_math=False,
        zorder=4,
    )


def rect(ax, x, y, width, height, color):
    ax.add_patch(Rectangle((x, y), width, height, facecolor=color, edgecolor="none"))


def card(ax, x, y, width, height):
    ax.add_patch(
        FancyBboxPatch(
            (x, y),
            width,
            height,
            boxstyle="round,pad=0.0,rounding_size=0.014",
            facecolor=WHITE,
            edgecolor="#D9E5E4",
            linewidth=0.85,
        )
    )


def overview(summary, manifest, parents, fine):
    fig, ax = new_page()
    venue = f"{summary['scope']['venue']} {summary['scope']['year']}"
    n = summary["classified"]
    leaders = sorted(fine.values(), key=lambda r: (-r["count"], r["id"]))[:10]
    rect(ax, 0, 0.804, 1, 0.196, HEADER)
    text(ax, MARGIN, 0.924, venue, 34, color=WHITE, weight="bold", latin=True)
    text(
        ax,
        MARGIN + measure(venue, 34, True) + 0.024,
        0.919,
        "研究热点总览",
        24,
        color=WHITE,
    )
    text(ax, MARGIN, 0.858, "基于本地会议论文档案", 13, color=ON_HEADER)
    for x, value, label in zip(
        (0.615, 0.765, 0.907),
        (n, len(parents), len(fine)),
        ("已归类论文", "主方向", "细主题"),
        strict=True,
    ):
        text(
            ax,
            x,
            0.925,
            f"{value:,}",
            27,
            color=WHITE,
            align="center",
            weight="bold",
            latin=True,
        )
        text(ax, x, 0.861, label, 12, color=ON_HEADER, align="center")

    card(ax, MARGIN, 0.109, 0.542, 0.658)
    card(ax, 0.604, 0.109, 0.351, 0.658)
    text(ax, 0.066, 0.723, "主方向构成", 20)
    text(ax, 0.066, 0.687, "每段代表一个细主题", 11.3, color=MUTED)
    text(ax, 0.562, 0.687, "篇数 / 全会占比", 11.3, color=MUTED, align="right")
    max_parent = parents[0]["count"]
    left_step = min(0.059, 0.499 / len(parents))
    bar_x, bar_width = 0.266, 0.204
    for j, parent in enumerate(parents):
        y = 0.650 - (j + 0.5) * left_step
        label = "\n".join(lines_for(parent["label"], 0.182, 13))
        text(ax, 0.066, y, label, 13)
        rect(ax, bar_x, y - 0.010, bar_width, 0.020, TRACK)
        pos = bar_x
        for k, child in enumerate(parent["children"]):
            block_width = bar_width * child["count"] / max_parent
            shade = blend(parent["color"], WHITE, (0.02, 0.23, 0.39, 0.15)[k % 4])
            rect(ax, pos, y - 0.010, block_width, 0.020, shade)
            pos += block_width
        text(
            ax,
            0.562,
            y,
            f"{parent['count']:,}  /  {parent['count'] / n:.1%}",
            11.5,
            align="right",
            latin=True,
        )

    text(ax, 0.625, 0.723, "篇数前十的细主题", 20)
    text(ax, 0.933, 0.687, "篇数", 11.3, color=MUTED, align="right")
    right_step = min(0.064, 0.514 / len(leaders))
    for j, row in enumerate(leaders):
        y = 0.654 - j * right_step
        label = "\n".join(lines_for(row["label"], 0.255, 12.5))
        text(ax, 0.625, y - 0.010, label, 12.5)
        text(
            ax,
            0.933,
            y - 0.010,
            f"{row['count']:,}",
            12,
            align="right",
            weight="bold",
            latin=True,
        )
        bar_y = y - 0.035
        rect(ax, 0.625, bar_y, 0.308, 0.004, TRACK)
        rect(
            ax,
            0.625,
            bar_y,
            0.308 * row["count"] / leaders[0]["count"],
            0.004,
            row["color"],
        )

    coverage = summary["coverage"]
    source = f"本地档案快照 {manifest['created'][:10]}"
    if coverage["title_only"]:
        source += f"   ·   {coverage['title_only']:,} 篇仅有题名，已按可见材料归类"
    else:
        source += f"   ·   摘要 {coverage['abstracts']:,} 篇，正文前页 {coverage['front_texts']:,} 篇"
    text(ax, MARGIN, 0.053, source, 10.8, color=MUTED)
    text(ax, 0.955, 0.053, "每篇论文计入一个细主题", 10.8, color=MUTED, align="right")
    return fig, [r["id"] for r in leaders]


def column_width(number):
    return (1 - 2 * MARGIN - (number - 1) * GUTTER) / number


def pack_columns(parents, column_count, size):
    width = column_width(column_count)
    room = DETAIL_TOP - DETAIL_BOTTOM
    columns = [[]]
    used = 0.0
    for parent in parents:
        rows = []
        for row in parent["children"]:
            label = lines_for(row["label"], width - 0.057, size)
            height = 0.028 + BODY_LINE * (len(label) - 1)
            rows.append(TopicRow(row["id"], label, row["count"], height))
        offset = 0
        while offset < len(rows):
            title = parent["label"] + ("（续）" if offset else "")
            label = lines_for(title, width - 0.029, 12.1)
            heading = 0.034 + HEADER_LINE * (len(label) - 1)
            take = 0
            height = heading + SECTION_GAP
            for row in rows[offset:]:
                if used + height + row.height > room + 1e-9:
                    break
                height += row.height
                take += 1
            if not take and not columns[-1]:
                raise ValueError(f"主题名称太长，无法排版 {parent['id']}")
            if take < min(2, len(rows) - offset) and columns[-1]:
                columns.append([])
                used = 0.0
                continue
            section = Section(
                parent["id"],
                label,
                parent["color"],
                tuple(rows[offset : offset + take]),
                heading,
            )
            columns[-1].append(section)
            used += section.height
            offset += take
            if offset < len(rows):
                columns.append([])
                used = 0.0
    return columns


def layout_details(parents):
    options = []
    for ncol, size in ((3, 12.5), (4, 11.7)):
        cols = pack_columns(parents, ncol, size)
        pages = (len(cols) + ncol - 1) // ncol
        options.append((pages, -size, cols))
    number, neg_size, cols = min(options, key=lambda p: (p[0], p[1]))
    base, extra = divmod(len(cols), number)
    pages = []
    index = 0
    for i in range(number):
        count = base + (i < extra)
        pages.append(cols[index : index + count])
        index += count
    return pages, -neg_size


def detail_page(summary, columns, number, page_count, size, scale):
    fig, ax = new_page()
    venue = f"{summary['scope']['venue']} {summary['scope']['year']}"
    rows = [r for col in columns for group in col for r in group.rows]
    rect(ax, 0, 0.833, 1, 0.167, HEADER)
    text(ax, MARGIN, 0.928, venue, 29, color=WHITE, weight="bold", latin=True)
    text(
        ax,
        MARGIN + measure(venue, 29, True) + 0.022,
        0.926,
        "细主题分布",
        24,
        color=WHITE,
    )
    text(
        ax,
        MARGIN,
        0.869,
        f"本图 {len(rows)} 个细主题  ·  {sum(r.count for r in rows):,} 篇  ·  全会共 {summary['fine_themes']} 个细主题",
        12.5,
        color=ON_HEADER,
    )
    text(
        ax,
        0.955,
        0.920,
        f"{number} / {page_count}",
        25,
        color=WHITE,
        align="right",
        weight="bold",
        latin=True,
    )
    width = column_width(len(columns))
    for j, col in enumerate(columns):
        x = MARGIN + j * (width + GUTTER)
        card(ax, x, 0.102, width, 0.703)
        inner_x = x + 0.012
        right = x + width - 0.012
        text(ax, right, 0.786, "篇数", 10.3, color=MUTED, align="right")
        y = DETAIL_TOP
        for group in col:
            h = group.heading_height - 0.003
            rect(
                ax,
                inner_x - 0.004,
                y - h,
                right - inner_x + 0.008,
                h,
                blend(group.color, WHITE, 0.88),
            )
            rect(ax, inner_x - 0.004, y - h, 0.003, h, group.color)
            text(
                ax, inner_x + 0.003, y - h / 2, "\n".join(group.label), 12.1, color=INK
            )
            y -= group.heading_height
            for row in group.rows:
                mid = y - row.height / 2 + 0.002
                text(ax, inner_x, mid, "\n".join(row.lines), size)
                text(
                    ax,
                    right,
                    mid,
                    f"{row.count:,}",
                    size,
                    align="right",
                    weight="bold",
                    latin=True,
                )
                bar_y = y - row.height + 0.003
                span = right - inner_x
                rect(ax, inner_x, bar_y, span, 0.0025, TRACK)
                rect(ax, inner_x, bar_y, span * row.count / scale, 0.0025, group.color)
                y -= row.height
            y -= SECTION_GAP
    text(
        ax,
        MARGIN,
        0.052,
        f"同色表示同一主方向  ·  各图使用统一条尺 0–{scale:,} 篇",
        11,
        color=MUTED,
    )
    return fig, rows


def save_page(fig, base, pdf):
    result = []
    try:
        for suffix in ("png", "svg"):
            destination = base.with_suffix("." + suffix)
            temp = destination.with_suffix(".partial")
            options = {"metadata": {"Date": None}} if suffix == "svg" else {}
            fig.savefig(temp, format=suffix, dpi=DPI, facecolor=BACKGROUND, **options)
            temp.replace(destination)
            result.append(destination.name)
        pdf.savefig(fig, facecolor=BACKGROUND)
    finally:
        plt.close(fig)
    return result


def render(run, output):
    summary, manifest, parents, fine = load_topics(run)
    pages, size = layout_details(parents)
    all_rows = [
        r for page in pages for col in page for section in col for r in section.rows
    ]
    if Counter(r.topic_id for r in all_rows) != dict.fromkeys(fine, 1):
        raise ValueError("细主题分布图必须恰好列出每一个细主题")
    if sum(row.count for row in all_rows) != summary["classified"]:
        raise ValueError("细主题分布图和逐篇表的总篇数不一致")
    output.mkdir(parents=True, exist_ok=True)
    conference = f"{summary['scope']['venue']}-{summary['scope']['year']}"
    pdf_name = (
        re.sub(r"[^A-Za-z0-9-]+", "-", conference).strip("-") + "-research-themes.pdf"
    )
    pdf_path = output / pdf_name
    temp_pdf = pdf_path.with_suffix(".partial")
    colors = {r["id"]: r["color"] for r in parents}
    scale = max(row["count"] for row in fine.values())
    with matplotlib.rc_context(
        {
            "svg.fonttype": "path",
            "svg.hashsalt": "conference-meeting-charts",
            "pdf.fonttype": 3,
            "text.parse_math": False,
        }
    ):
        with PdfPages(
            temp_pdf,
            metadata={
                "Title": conference + " research themes",
                "Subject": "Complete fine-topic breakdown",
                "Creator": "paper-trends",
                "CreationDate": None,
            },
        ) as pdf:
            fig, leaders = overview(summary, manifest, parents, fine)
            files = save_page(fig, output / "01-overview", pdf)
            details = []
            for j, page in enumerate(pages, 1):
                fig, rows = detail_page(summary, page, j, len(pages), size, scale)
                images = save_page(fig, output / f"{j + 1:02d}-fine-themes-{j}", pdf)
                details.append(
                    {
                        "images": images,
                        "topic_ids": [r.topic_id for r in rows],
                        "papers": sum(row.count for row in rows),
                    }
                )
    temp_pdf.replace(pdf_path)
    data = {
        "scope": summary["scope"],
        "source_run": run.name,
        "classified": summary["classified"],
        "main_topics": len(parents),
        "fine_topics": len(fine),
        "overview": files,
        "overview_highlights": leaders,
        "detail": details,
        "pdf": pdf_name,
        "pixels": [int(d * DPI) for d in PAGE],
        "detail_bar_scale": scale,
        "colors": colors,
    }
    write_json(output / "figures.json", data)
    return data


def main():
    parser = argparse.ArgumentParser(description="将论文热点的完整分类压缩成横版汇报图")
    parser.add_argument("run", type=Path, help="已完成分析的运行目录")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    output = args.out or args.run / "meeting"
    result = render(args.run, output)
    print(
        f"{result['classified']} 篇，{result['fine_topics']} 个细主题，{1 + len(result['detail'])} 张图"
    )
    print(output / result["pdf"])


if __name__ == "__main__":
    main()
