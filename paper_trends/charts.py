"""Presentation figures with stable colours and real publication counts."""

from __future__ import annotations

import unicodedata
from pathlib import Path

from .common import FONT


COLORS = (
    "#287587",
    "#905476",
    "#3C826D",
    "#9D6032",
    "#5269A2",
    "#915B47",
    "#737E37",
    "#66608B",
    "#3279A4",
    "#83583F",
    "#46685C",
    "#A1585D",
)
INK = "#20303D"
SECONDARY = "#506273"
LIGHT = "#E2E9ED"


def wrap(value: str, width: int) -> str:
    lines, line, occupied = [], "", 0
    for ch in value:
        size = 2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1
        if occupied + size > width:
            lines.append(line.rstrip())
            line, occupied = "", 0
        line += ch
        occupied += size
    return "\n".join(lines + [line.rstrip()])


def heading(scope: dict, count: int, usable: int):
    domain = " · " + scope["domain"] if scope["domain"] else ""
    title = wrap(f"{scope['year']} {scope['venue']}{domain}", 76)
    overview = (
        f"研究热点分布   |   {count:,} 篇纳入统计   |   {usable:,} 篇可用摘要或原文前页"
    )
    return title, overview


def chart_base(scope, rows, n, usable, *, subtitle=None, title=None):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.font_manager import FontProperties, fontManager

    if not FONT.is_file():
        raise FileNotFoundError(f"中文绘图字体缺失 {FONT}")
    fontManager.addfont(str(FONT))
    prop = FontProperties(fname=str(FONT))
    fig = plt.figure(figsize=(12, 6.75), facecolor="white")
    original, overview = heading(scope, n, usable)
    detailed = title or original
    fig.text(
        0.065,
        0.925,
        detailed,
        ha="left",
        va="top",
        fontproperties=prop,
        fontsize=23,
        color=INK,
    )
    lines = detailed.count("\n") + 1
    fig.text(
        0.067,
        0.859 - (lines - 1) * 0.051,
        subtitle or overview,
        ha="left",
        va="top",
        color=SECONDARY,
        fontproperties=prop,
        fontsize=11.5,
    )
    f = scope["coverage"]
    caption = (
        f"本地论文档案   ·   该届会议目录 {f['unique_papers']:,} 篇，"
        f"其中 {f['pdfs']:,} 篇可定位 PDF   ·   本图分母 {n:,} 篇"
    )
    fig.text(
        0.067,
        0.045,
        caption,
        ha="left",
        va="bottom",
        color=SECONDARY,
        fontproperties=prop,
        fontsize=9.4,
    )
    return fig, prop, 0.79 - (lines - 1) * 0.051


def save(fig, run: Path, name: str) -> list[str]:
    from matplotlib import rc_context
    import matplotlib.pyplot as plt

    files = []
    try:
        with rc_context({"svg.fonttype": "path", "svg.hashsalt": "paper-trends-v1"}):
            for ext in ("png", "svg"):
                target = run / f"{name}.{ext}"
                temp = target.with_suffix(".partial")
                kwargs = {"metadata": {"Date": None}} if ext == "svg" else {}
                fig.savefig(temp, format=ext, dpi=300, facecolor="white", **kwargs)
                temp.replace(target)
                files.append(target.name)
    finally:
        plt.close(fig)
    return files


def bars(
    scope,
    topics,
    n,
    usable,
    run,
    *,
    file="topics-bar",
    title=None,
    subtitle=None,
    highlight=None,
):
    from matplotlib.ticker import MaxNLocator, PercentFormatter
    from matplotlib.colors import to_rgb

    fig, font, top = chart_base(
        scope, topics, n, usable, title=title, subtitle=subtitle
    )
    dense = len(topics) >= 10
    ax = fig.add_axes(
        (0.367 if dense else 0.327, 0.158, 0.505 if dense else 0.545, top - 0.158)
    )
    shares = [100 * row["count"] / n for row in topics]
    colors = [
        row.get("color") or COLORS[i % len(COLORS)] for i, row in enumerate(topics)
    ]
    if highlight:
        base = to_rgb(highlight)
        colors = [
            tuple(1 - (1 - v) * (1 - min(i, 4) * 0.10) for v in base)
            for i in range(len(topics))
        ]
    ax.barh(range(len(topics)), shares, height=0.58, color=colors, zorder=3)
    ax.set_yticks(
        range(len(topics)),
        labels=[wrap(row["label"], 33 if dense else 30) for row in topics],
        fontproperties=font,
        fontsize=9.5 if dense else 10.7,
        color=INK,
    )
    ax.invert_yaxis()
    right = max(shares, default=0)
    ax.set_xlim(0, right * 1.20 if right else 1)
    ax.xaxis.set_major_formatter(
        PercentFormatter(xmax=100, decimals=1 if right < 10 else 0)
    )
    ax.xaxis.set_major_locator(MaxNLocator(5))
    ax.tick_params(axis="x", colors=SECONDARY, labelsize=9, length=0)
    ax.tick_params(axis="y", length=0, pad=12)
    ax.set_axisbelow(True)
    ax.grid(axis="x", color=LIGHT, linewidth=0.8)
    for spine in ax.spines.values():
        spine.set_visible(False)
    for i, row in enumerate(topics):
        ax.text(
            shares[i] + right * 0.020,
            i,
            f"{row['count']:,} 篇  {row['display_share']:.1f}%",
            va="center",
            color=INK,
            fontproperties=font,
            fontsize=9.6 if dense else 10.5,
            clip_on=False,
        )
    return save(fig, run, file)


def donut(scope, topics, n, usable, run, *, subtitle="研究主题占比"):
    from matplotlib.patches import Rectangle

    fig, font, top = chart_base(scope, topics, n, usable, subtitle=subtitle)
    pie = fig.add_axes((0.082, 0.14, 0.385, top - 0.14))
    colors = [row["color"] for row in topics]
    pie.pie(
        [row["count"] for row in topics],
        startangle=90,
        counterclock=False,
        colors=colors,
        wedgeprops={"width": 0.27, "edgecolor": "white", "linewidth": 1.5},
    )
    pie.text(
        0,
        0.09,
        f"{n:,}",
        fontproperties=font,
        fontsize=32,
        color=INK,
        ha="center",
        va="center",
    )
    pie.text(
        0,
        -0.18,
        "纳入论文",
        fontproperties=font,
        fontsize=12,
        color=SECONDARY,
        ha="center",
    )
    legend = fig.add_axes((0.53, 0.16, 0.40, top - 0.16))
    legend.axis("off")
    span = min(0.17, 0.86 / len(topics))
    base = 0.5 + span * (len(topics) - 1) / 2
    for i, row in enumerate(topics):
        y = base - i * span
        legend.add_patch(
            Rectangle(
                (0.01, y - 0.022),
                0.047,
                0.043,
                transform=legend.transAxes,
                color=row["color"],
                lw=0,
            )
        )
        legend.text(
            0.085,
            y,
            wrap(row["label"], 24),
            va="center",
            fontsize=10.7,
            fontproperties=font,
            color=INK,
        )
        legend.text(
            0.985,
            y,
            f"{row['count']:,} 篇  {row['display_share']:.1f}%",
            ha="right",
            va="center",
            fontsize=10.5,
            fontproperties=font,
            color=INK,
        )
    return save(fig, run, "topics-donut")
