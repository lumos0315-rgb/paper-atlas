---
name: paper-trends
description: 按刊会、年份或研究领域查看论文热点，在 Paper Atlas 中核对层级分类、篇数、出处和代表性论文。
---

# Paper Atlas 论文热点

已有公开目录可用 `paper-atlas fetch --output .atlas/full` 冻结到本机。需要查看机制和界面时可用 `paper-atlas demo`，此处仅有 22 篇精选样例。使用已有快照时从 `snapshot/manifest.json` 读取版本，先核对所选年份和刊会在 `volumes` 中的收录数与覆盖说明。

用 `paper-atlas serve --output .atlas/full` 查看词云、出处关系、可下钻的细分主题和逐篇 CSV。自动分析可以只读查询 `snapshot/atlas.sqlite` 的 `papers`、`nodes`、`paths`、`totals` 与 `volumes`。每篇只计入一条主分类路径。生成占比时写明分母和所选范围，区分库内收录 与 全年官方发表总量；数据支持时给出题名和出处链接。

完整环境的 `paper-trends run --year 2026 --venue CVPR` 可基于自建归档生成热点报告，选配 `--domain` 限定领域。该命令需要原生归档和模型索引。公开题录用前述冻结快照即可查询。
