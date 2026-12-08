---
name: paper-trends
description: 按刊会、年份或研究领域查看论文热点，在 Paper Atlas 中核对层级分类、篇数、出处和代表性论文。
---

# Paper Atlas 论文热点

在「方向检索 → 找创新点」中填写自己的模型 API 地址、个人 Key 和模型 ID。先勾选论文，再按其在线摘要制作带出处的卡片，比较已有机制、核对反例并形成三条研究假设。从「选择论文」可返回原分类。「研究记录」把三份报告分别列出，逐项对齐挑战、具体做法和与所选研究的区别，并与详文、Markdown 共用编号。各级目录、方向结果和出处关联清单都支持跨页全选。研究进度保存在当前浏览器，重新打开后输入 Key 即可继续。

已有公开目录可用 `paper-atlas fetch --output .atlas/full` 冻结到本机。需要查看机制和界面时可用 `paper-atlas demo`，此处仅有 22 篇精选样例。使用已有快照时从 `snapshot/manifest.json` 读取版本，先核对所选年份和刊会在 `volumes` 中的收录数与覆盖说明。

用 `paper-atlas serve --output .atlas/full` 查看词云、出处关系、可下钻的细分主题和逐篇 CSV。自动分析可以只读查询 `snapshot/atlas.sqlite` 的 `papers`、`nodes`、`paths`、`totals` 与 `volumes`。每篇只计入一条主分类路径。生成占比时写明分母和所选范围，区分库内收录 与 全年官方发表总量；数据支持时给出题名和出处链接。

完整环境的 `paper-trends run --year 2026 --venue CVPR` 可基于自建归档生成热点报告，选配 `--domain` 限定领域。该命令需要原生归档和模型索引。公开题录用前述冻结快照即可查询。
