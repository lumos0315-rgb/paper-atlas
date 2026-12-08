# Scholarly sources

| 标识 | 来源 | 接入方式 | 允许访问的域名 | 入口与用途 |
| --- | --- | --- | --- | --- |
| arxiv | arXiv | 通用搜索、公开全文 | export.arxiv.org,arxiv.org | [API](https://info.arxiv.org/help/api/user-manual.html) 查预印本、初次发表日期和版本，与每日下载共用请求间隔。 |
| openalex | OpenAlex | 通用搜索、引用追踪 | api.openalex.org,openalex.org | [说明](https://help.openalex.org/api/) 查跨会议近邻、参考文献与公开全文位置。可选环境变量 OPENALEX_API_KEY。 |
| crossref | Crossref | 搜索补位、版本核对 | api.crossref.org,doi.org | [说明](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) 按题名、会议或 DOI 查正式出版记录。DOI 落地页用于识别论文。 |
| openreview | OpenReview | 定向搜索、公开全文 | api2.openreview.net,openreview.net | [API](https://docs.openreview.net/getting-started/using-the-api) 查 ICLR 等会议公开投稿。直连接口按账户权限使用，可设置 OPENREVIEW_TOKEN；无权限时查其他学术索引。 |
| semanticscholar | Semantic Scholar | 论文标识与引文 | api.semanticscholar.org,www.semanticscholar.org | [Academic Graph](https://www.semanticscholar.org/product/api) 按已知 DOI 或 arXiv 编号查公开全文和引用。可选 SEMANTIC_SCHOLAR_API_KEY。 |
| dblp | DBLP | 书目核对 | dblp.org | [计算机书目](https://dblp.org/) 查名称、作者、会议与正式版本。 |
| pmlr | PMLR | 会议定向、公开全文 | proceedings.mlr.press | [论文集](https://proceedings.mlr.press/) 查 CoRL、ICML、AISTATS 等公开论文。 |
| rss | Robotics Science and Systems | 会议定向、公开全文 | roboticsproceedings.org,www.roboticsproceedings.org | [RSS 论文集](https://www.roboticsproceedings.org/) 查机器人操作、感知与规划。 |
| neurips | NeurIPS | 会议定向、公开全文 | proceedings.neurips.cc,papers.nips.cc,papers.neurips.cc | [论文集](https://proceedings.neurips.cc/) 查学习机制和近邻。 |
| cvf | CVF Open Access | 会议定向、公开全文 | openaccess.thecvf.com | [论文集](https://openaccess.thecvf.com/) 查 CVPR、ICCV 和 WACV 的视觉与三维方法。 |
| ieee | IEEE Xplore | 会议定向、书目核对、公开全文 | ieeexplore.ieee.org | [数字图书馆](https://ieeexplore.ieee.org/) 查 ICRA、IROS、RA-L、T-RO 发表信息。公开版使用学术索引标注的开放 PDF，其他版本可由用户提供。 |
| openvla | OpenVLA | 项目与论文 | openvla.github.io | [项目](https://openvla.github.io/) 核对动作接口、模型和论文链接。 |
| oxe | Open X-Embodiment | 项目与论文 | robotxembodiment.github.io | [项目](https://robotxembodiment.github.io/) 核对跨机器人数据组成与论文。 |
| droid | DROID | 项目与论文 | droid-dataset.github.io | [项目](https://droid-dataset.github.io/) 核对真实操作数据和采集设置。 |
| libero | LIBERO | 项目与论文 | libero-project.github.io | [项目](https://libero-project.github.io/) 及[基准论文](https://arxiv.org/abs/2306.03310)用于核对持续学习、跨任务迁移和评测设置。 |
| robotwin | RoboTwin | 项目与论文 | robotwin-platform.github.io | [官方文档](https://robotwin-platform.github.io/doc/)列出[原版论文](https://arxiv.org/abs/2504.13059)和[2.0 论文](https://arxiv.org/abs/2506.18088)。2.0 提供 50 个双臂任务，可核对演示数据生成、场景随机化和泛化实验。挑战赛有独立论文，按题补查。 |
| cosmos | NVIDIA Cosmos | 项目与论文 | www.nvidia.com,research.nvidia.com | [项目](https://www.nvidia.com/en-us/ai/cosmos/) 核对世界基础模型和公开资料。 |
| chinaxiv | ChinaXiv | 中文文献线索 | chinaxiv.org,www.chinaxiv.org | [预印本平台](https://chinaxiv.org/) 按题名核对中文预印本。 |
| agibot | AgiBot World | 项目与论文 | agibot-world.com,www.agibot-world.com | [项目](https://agibot-world.com/) 核对智元具身数据集及论文。 |
