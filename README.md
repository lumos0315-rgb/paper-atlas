# Paper Atlas · 论文主题地图与查新智能体

按年份和会议或期刊选出一批论文，点击词云从领域逐层查看研究任务、细分主题和论文名单。点击「出处词云」或桑基图的连线，可以看到某个主题来自哪些刊会，再回到对应论文。公开网页也支持中文方向、英文关键词、论文题名和 CSV 导出。[打开论文地图](https://lynchjames0315-paper-atlas.static.hf.space/) · [Hugging Face Space](https://huggingface.co/spaces/lynchjames0315/paper-atlas)

![从完整公开题录重建的 CVPR 2026 页面，左侧按主题展示 4,042 篇论文，右侧可切换研究出处](docs/topic-map.png)

**「找创新点」是第二个入口。** 本地 Qwen 把问题拆成检索词，从所选目录和开放学术来源找文献，读取可访问的摘要或正文，比对最相似的已有方法，提出可被实验推翻的研究假设。独立审查会核对引文与实验设计。证据不足或已有工作高度重合时，报告会说明原因，本轮保留的方向可以是零。访问公开实例的这个入口需要运营方提供的邀请码，后端离线或忙碌时会直接显示状态。

## 五分钟运行一个样例

使用 Linux 或 WSL、Python 3.12 或更新版本，以及带 FTS5 的 SQLite。下面的样例包含 22 篇真实论文，覆盖工业检测、机器人、气象等主题，保留公开目录的分类和论文链接。构建和浏览样例只用 Python 标准库。

```bash
git clone https://github.com/lumos0315-rgb/paper-atlas.git
cd paper-atlas
python3 -m paper_trends.public demo
python3 -m paper_trends.public serve
```

浏览器打开 [本地地图](http://127.0.0.1:8000/)。试试选择 **2026、CVPR**，点进一个词云，再点一篇论文查看出处。也可以清除刊会和年份筛选，搜索 `CutPaste`、`Diffusion Policy` 或 `weather forecasting`。

## 使用完整公开目录

```bash
python3 -m paper_trends.public fetch --output .atlas/full
python3 -m paper_trends.public serve --output .atlas/full
```

`fetch` 会先确定 Hugging Face Space 的提交版本，再按同一版本下载全部**公开题录和分类**，校验各期刊会议和主题的篇数，生成本地 SQLite 全文检索索引和静态网页。支持 `--snapshot-only` 只建索引，支持 `--revision <完整提交哈希>` 复现实验。版本和数据来源写入 `snapshot/manifest.json`，重复构建请指定新目录。论文卡片上的 DOI、原文页和可用的全文链接指向出版方或开放来源。公开包中的检索文本为题名；查新时按需在线读取摘要或正文。

例如，2026 年 12 月 8 日核对的版本有 **302,502 篇、39 个一级领域、140 个研究任务、613 个有论文的细分主题**。这些数字是该版本的收录量；某卷是否覆盖完整，可在网页「统计口径」查看。[对应的数据版本](https://huggingface.co/spaces/lynchjames0315/paper-atlas/tree/33716231e37d30c1a6e38a75747885a4b870fb09)

## 在自己的机器上运行创新点研究

1. 建立独立环境并安装研究依赖。

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -e '.[research]'
   ```

2. 在本机启动支持 Qwen 对话模板的 llama.cpp `llama-server`。服务需支持 `/props`、`/apply-template`、`/tokenize` 和 `/completion`。将下例里的模型路径换成自己有权使用的 GGUF。独立审查使用已登录的 Codex CLI，审核模型取自本机 Codex 配置，也可以通过 `PAPER_ATLAS_REVIEW_MODEL` 指定账号可用的模型。审查会把问题、候选方案和选中的公开证据片段发送给配置的审核服务，可能使用你的额度。

   ```bash
   llama-server -m /path/to/qwen.gguf --host 127.0.0.1 --port 8080 -c 16384 --jinja
   ```

3. 在另一个终端激活同一虚拟环境，从网页运行，或直接生成 Markdown 报告。

   ```bash
   paper-atlas serve --output .atlas/full --research
   ```

   启动时会提示**本机邀请码文件的位置**，运营者可自行读取。在网页「方向检索 → 找创新点」输入问题和邀请码，保存任务回执。命令行入口适合复现实验。

   ```bash
   paper-atlas atlas-ideas --snapshot .atlas/full/snapshot \
     --question '工业外观缺陷跨工厂后，怎样检验异常定位性能下降的原因？' \
     --output .atlas/ideas/factory-shift
   ```

   报告位于 `.atlas/ideas/factory-shift/report.md`。可以用 `--venue CVPR --year 2026` 限定目录检索范围，报告会区分目录内证据和外部查新资料。模型连接默认为 `http://127.0.0.1:8080`，可通过 `PAPER_ATLAS_QWEN_URL` 选择本机其他端口。`PAPER_ATLAS_HOME` 指定私有运行目录，默认在用户主目录下的 `.local/share/paper-atlas`。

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
