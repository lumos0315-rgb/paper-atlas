---
name: embodied-research
description: 根据研究问题，用本地 Qwen 在 Paper Atlas 题录和公开文献中查新、对比最近邻，形成有出处、可证伪的创新点与实验设计。
---

# 用公开文献检验研究想法

使用者给出一个研究方向、具体问题或实验设想时，保留其约束和比较对象。已有刊会、年份或主题范围时，将其作为目录筛选条件，报告中说明用于查新的外部材料。

安装此仓库的 `research` 依赖，准备目录快照，并启用本机 Qwen 和已授权的独立审核服务。命令行示例为 `paper-atlas atlas-ideas --snapshot .atlas/full/snapshot --question '……' --output .atlas/ideas/my-question`。支持 `--venue`、`--year` 和 `--node`。输出目录绑定问题和快照；新问题用新目录。

以 `report.md`、任务状态和随附证据为依据，区分题名、摘要及核实的正文原句。总结最近已有方法、假设与它的具体差异、可操作的对照和可能推翻它的观测结果。尊重独立审查结论，包括本轮零个保留方向。遇到证据不足、来源不可达或审核中断时，说明具体缺口。
