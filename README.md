# Paper Atlas · 论文主题地图与查新智能体

按年份和会议或期刊选出一批论文，点击词云从领域逐层查看研究任务、细分主题和论文名单。点击「出处词云」或桑基图的连线，可以看到某个主题来自哪些刊会，再回到对应论文。公开网页也支持中文方向、英文关键词、论文题名和 CSV 导出。[打开论文地图](https://lynchjames0315-paper-atlas.static.hf.space/) · [Hugging Face Space](https://huggingface.co/spaces/lynchjames0315/paper-atlas)

![从完整公开题录重建的 CVPR 2026 页面，左侧按主题展示 4,042 篇论文，右侧可切换研究出处](docs/topic-map.png)

**「方向检索 → 找创新点」** 使用你指定的远程 Qwen。先在各级目录或方向检索中勾选论文，再填写模型 API 地址、个人 Key 和模型 ID。浏览器分批把名单交给模型，读取所选论文的在线摘要，展示带原句和出处的卡片。报告包含三条可验证的研究假设及各自的挑战、创新性、对照和证伪条件。切页保留进度，刷新后可重新输入 Key 续跑。所有摘要均缺失时，先补摘要。

每条创新点优先列出两至三组有摘要依据的挑战、做法和对照。只有一组时省略小编号。运行时可停止并续跑，也可退出并在默认折叠的「历史使用记录」查看已保存的卡片与报告。三条创新点全部完成后，自动取消本次名单的勾选，期间新选的其他论文会保留。[连接与续跑说明](docs/hosting.md)

## 五分钟运行一个样例

使用 Linux 或 WSL、Python 3.12 或更新版本，以及带 FTS5 的 SQLite。下面的样例包含 22 篇真实论文，覆盖工业检测、机器人、气象等主题，保留公开目录的分类和论文链接。构建和浏览样例只用 Python 标准库。

```bash
git clone https://github.com/lumos0315-rgb/paper-atlas.git
cd paper-atlas
python3 -m paper_trends.public demo
python3 -m paper_trends.public serve
```

浏览器打开 [本地地图](http://127.0.0.1:8000/)。试试选择 **2026、CVPR**，点进一个词云，再点一篇论文查看出处。也可以清除刊会和年份筛选，搜索 `CutPaste`、`Diffusion Policy` 或 `weather forecasting`。公开网页会核对英文术语的关键词组合，双引号可指定题名短语。库内没有可靠匹配时，点击「查库外论文」可检索 Crossref 或 OpenAIRE，按当前年份展示经题名核对的 DOI。

## 使用完整公开目录

```bash
python3 -m paper_trends.public fetch --output .atlas/full
python3 -m paper_trends.public serve --output .atlas/full
```

`fetch` 会先确定 Hugging Face Space 的提交版本，再按同一版本下载全部**公开题录和分类**，校验各期刊会议和主题的篇数，生成本地 SQLite 全文检索索引和静态网页。支持 `--snapshot-only` 只建索引，支持 `--revision <完整提交哈希>` 复现实验。版本和数据来源写入 `snapshot/manifest.json`，重复构建请指定新目录。论文卡片上的 DOI、原文页和可用的全文链接指向出版方或开放来源。公开包中的检索文本为题名与主题。网页研究按已勾选论文在线读取摘要。

2026 年 12 月 8 日的正式目录包含 **364,664 篇论文、44 个一级领域、162 个研究任务和 650 个有论文的细分主题**。IEEE-TIP、IEEE-TII、IEEE-TRO、Science Bulletin、Nature Geoscience、AGU-GRL、IEEE-TGRS、IEEE-TIFS 和《中国科学：信息科学》中文版均覆盖 2017–2026 十个年份。每卷的收录数和来源核对口径可在网页「统计口径」查看。[对应的数据版本](https://huggingface.co/spaces/lynchjames0315/paper-atlas/tree/bec867f619eb1be019dd9de289e8e4d1ba582dba)

## 使用自己的 Qwen

在网页输入兼容 OpenAI Chat Completions 的 API 地址和模型 ID。默认模型 ID 为 `qwen3.8-27b-5090`，服务需向网站来源开放 CORS。个人 Key 只发给所填的模型服务。「研究记录」位于本次研究的阅读卡片与三份详文之间。每个编号对应同一项挑战、方案和与已有研究的区别，网页和下载报告使用相同编号。[服务器设置和预检命令](docs/hosting.md)

复现早期命令行研究时，可以继续使用原生 `paper-atlas atlas-ideas` 命令。该入口在本地快照和运行目录保存证据，使用原本的模型及独立审查服务。网页的勾选摘要流程实现在随站发布的浏览器模块中。[网页研究流程](assets/atlas-web/study.js)

## 采集、分类和发布自己的地图

- 期刊表及其全刊或主题筛选口径在 `assets/atlas-journals.tsv`。采集器可单独运行，例如更新 TPAMI 的 2025 年题录。会议采集器支持按刊会、年份范围核对官方节目或论文集，并记录覆盖情况。[期刊表](assets/atlas-journals.tsv) · [会议采集器](paper_trends/atlas_conferences.py)

  ```bash
  python -m pip install -e '.[catalogues]'
  python -m paper_trends.atlas_journals --source TPAMI --start-year 2025 --end 2025-12-31
  python -m paper_trends.atlas_conferences --venues CVPR --since 2025 --until 2025 --verify-legacy
  ```

- 分类分为**领域 → 研究任务 → 细分主题**。每篇论文计入一个主类，可保留辅助标签。自建分类和聚类报告的依赖见 `analysis`；原始归档构建、向量索引与增量采集发布需要本机归档和对应模型。公开题录快照可以直接用于浏览和查新。完整分类词表、命名映射和增量更新入口均在仓库中。[分类词表](assets/atlas-taxonomy.tsv) · [展示名称](assets/atlas-topic-names.tsv) · [增量更新](paper_trends/atlas_online_update.py)
- 将现有快照导出到新的静态目录，可把该目录作为自己的静态 Hugging Face Space 发布。要在公网网页上连接自建研究服务，见部署说明。[自托管和研究网关](docs/hosting.md)

  ```bash
  python -m paper_trends.public export --snapshot .atlas/full/snapshot --output .atlas/site
  ```

## 仓库导览与测试

| 路径 | 内容 |
| --- | --- |
| [paper_trends](paper_trends) | 题录采集、去重、分类、搜索、统计和发布 |
| [embodied_research](embodied_research) | Qwen 问题分析、文献证据、近邻反查、审稿与报告 |
| [assets/atlas-web](assets/atlas-web) | 中文词云网页、出处桑基图、方向搜索和研究交互 |
| [.agents/skills](.agents/skills) | 可安装的论文热点、创新点研究两个 skill |
| [examples/catalogue](examples/catalogue) | 用于快速入门和回归测试的真实论文样例 |

两个 skill 的入口分别是 [论文热点](.agents/skills/paper-trends/SKILL.md) 和 [创新点研究](.agents/skills/embodied-research/SKILL.md)。可以直接查看指令，也可以将所需 skill 的整个目录放进自己的 Codex skills 目录，例如 `~/.codex/skills/`。在使用环境中另行安装本仓库的命令行和对应依赖。

```bash
python -m pip install -e '.[research,catalogues,test]'
python -m pytest -q
```

**许可证状态**　项目自有源码已公开，项目许可证待维护者确认。现阶段的代码可见性不构成 MIT、Apache 等开源授权。仓库内第三方字体和 JavaScript 组件沿用各自许可，论文及模型的权利归各自权利人。[第三方说明](THIRD_PARTY.md)
