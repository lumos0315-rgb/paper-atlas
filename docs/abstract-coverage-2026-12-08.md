# 公开网页摘要读取复测 · 2026-12-08

同一批 96 篇论文在 Hugging Face 正式域名的 Chromium 浏览器中各运行一次旧版和新版摘要读取器。两轮使用同一版公开论文目录，逐篇按稳定 ID 查询，只计入能给出匹配论文、摘要文本和出处的结果。摘要读取走真实学术网站，无需模型 Key。模型生成创新点的质量不在这项统计内。 [公开网页](https://lynchjames0315-paper-atlas.static.hf.space/?view=search#ideas) · [被测 Space 版本](https://huggingface.co/spaces/lynchjames0315/paper-atlas/tree/09119c3aac92262152e1f77f6e3cb0da469146d1)

样本覆盖目录中全部 75 个出处，其中有 20 个会议、53 个期刊和 2 个其他出处。样本包含已知失败案例和跨年份固定抽样。多数出处只测了一篇，表内计数只描述本批样本。

| 出处类型 | 抽查篇数 | 旧版取得摘要 | 新版取得摘要 |
| --- | ---: | ---: | ---: |
| 会议 | 30 | 15 | 30 |
| 期刊 | 64 | 46 | 57 |
| 其他出处 | 2 | 1 | 1 |
| 全部 | 96 | 62 | 88 |

## 逐个出处

| 出处 | 类型 | 抽查篇数 | 旧版取得摘要 | 新版取得摘要 | 新版实际读到的来源 |
| --- | --- | ---: | ---: | ---: | --- |
| AAAI | 会议 | 1 | 1 | 1 | OpenAlex 摘要 |
| ACL | 会议 | 2 | 2 | 2 | OpenAlex 摘要 |
| ACM MM | 会议 | 1 | 1 | 1 | OpenAlex 摘要 |
| AISTATS | 会议 | 1 | 0 | 1 | 论文来源摘要页 |
| CoRL | 会议 | 1 | 0 | 1 | 论文来源摘要页 |
| CVPR | 会议 | 2 | 2 | 2 | OpenAlex 摘要 |
| ECCV | 会议 | 5 | 0 | 5 | ECCV 官方日程摘要 |
| EMNLP | 会议 | 1 | 1 | 1 | OpenAlex 摘要 |
| Findings of ACL | 会议 | 1 | 1 | 1 | OpenAlex 摘要 |
| Findings of EMNLP | 会议 | 1 | 1 | 1 | OpenAlex 摘要 |
| ICCV | 会议 | 1 | 1 | 1 | OpenAlex 摘要 |
| ICLR | 会议 | 3 | 0 | 3 | DataCite 收录的 arXiv 作者摘要 |
| ICML | 会议 | 1 | 0 | 1 | 论文来源摘要页 |
| ICRA | 会议 | 2 | 2 | 2 | OpenAlex 摘要 |
| IJCAI | 会议 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| IROS | 会议 | 1 | 1 | 1 | OpenAlex 摘要 |
| KDD | 会议 | 1 | 1 | 1 | OpenAlex 摘要 |
| NeurIPS | 会议 | 2 | 0 | 2 | NeurIPS 官方日程摘要 |
| RSS | 会议 | 1 | 0 | 1 | DataCite 收录的 arXiv 作者摘要 |
| UAI | 会议 | 1 | 0 | 1 | 论文来源摘要页 |
| ACM-PACMSE | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| AGU-GRL | 期刊 | 2 | 2 | 2 | Crossref 出版方登记摘要 |
| Artificial Intelligence | 期刊 | 1 | 0 | 0 | 本次未取得 |
| Autonomous Robots | 期刊 | 1 | 0 | 1 | DataCite 收录的 arXiv 作者摘要 |
| Biomimetic Intelligence and Robotics | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| Computational Linguistics | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| IEEE-RAL | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| IEEE-TASE | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| IEEE-TGRS | 期刊 | 6 | 6 | 6 | OpenAlex 摘要 |
| IEEE-TIFS | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| IEEE-TII | 期刊 | 2 | 2 | 2 | OpenAlex 摘要 |
| IEEE-TIP | 期刊 | 2 | 2 | 2 | OpenAlex 摘要 |
| IEEE-TNNLS | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| IEEE-TPAMI | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| IEEE-TRO | 期刊 | 2 | 2 | 2 | OpenAlex 摘要 |
| IJCV | 期刊 | 1 | 0 | 1 | OpenAIRE 收录摘要 |
| IJRR | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Information | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| JAIR | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| JMLR | 期刊 | 1 | 0 | 1 | DataCite 收录的 arXiv 作者摘要 |
| Journal of Field Robotics | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Machine Learning | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| Nature | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Nature Biomedical Engineering | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Nature Biotechnology | 期刊 | 1 | 0 | 0 | 本次未取得 |
| Nature Climate Change | 期刊 | 1 | 0 | 1 | OpenAIRE 收录摘要 |
| Nature Communications | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Nature Computational Science | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Nature Electronics | 期刊 | 1 | 0 | 0 | 本次未取得 |
| Nature Geoscience | 期刊 | 2 | 0 | 0 | 本次未取得 |
| Nature Human Behaviour | 期刊 | 1 | 0 | 1 | OpenAIRE 收录摘要 |
| Nature Machine Intelligence | 期刊 | 1 | 0 | 1 | DataCite 收录的 arXiv 作者摘要 |
| Nature Materials | 期刊 | 1 | 0 | 1 | OpenAIRE 收录摘要 |
| Nature Medicine | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Nature Methods | 期刊 | 1 | 1 | 1 | OpenAIRE 收录摘要 |
| Nature Neuroscience | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| Neural Networks | 期刊 | 1 | 0 | 1 | DataCite 收录的 arXiv 作者摘要 |
| npj Digital Medicine | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| npj Robotics | 期刊 | 1 | 1 | 1 | OpenAlex 摘要 |
| Pattern Recognition | 期刊 | 1 | 0 | 1 | OpenAIRE 收录摘要 |
| Robotics and Autonomous Systems | 期刊 | 1 | 0 | 0 | 本次未取得 |
| Science | 期刊 | 1 | 0 | 0 | 本次未取得 |
| Science Advances | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Science Bulletin | 期刊 | 1 | 0 | 1 | OpenAIRE 收录摘要 |
| Science Immunology | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Science Robotics | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Science Signaling | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Science Translational Medicine | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| Sensors | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| SmartBot | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| TACL | 期刊 | 1 | 1 | 1 | Crossref 出版方登记摘要 |
| TMLR | 期刊 | 1 | 0 | 1 | OpenAIRE 收录摘要 |
| 中国科学：信息科学 | 期刊 | 2 | 2 | 2 | OpenAlex 摘要 |
| 出处待核 | 其他出处 | 1 | 0 | 0 | 本次未取得 |
| 预印本 | 其他出处 | 1 | 1 | 1 | DataCite 收录的 arXiv 作者摘要 |

## 本轮仍未取得摘要的论文

这些记录在本轮网页查询中缺少可核对的摘要。出版方、预印本与索引可提供不同版本，网站访问限制和限流也会影响结果。链接指向对应题录。

- Artificial Intelligence · [Classical logic, argument and dialectic](https://doi.org/10.1016/j.artint.2018.05.003)
- Nature Biotechnology · [Discovering value: women’s participation in university and commercial AI invention](https://doi.org/10.1038/s41587-023-02075-1)
- Nature Electronics · [A CMOS-integrated spintronic compute-in-memory macro for secure AI edge devices](https://www.nature.com/articles/s41928-023-00994-0)
- Nature Geoscience · [Formation of oxidized sulfur-rich magmas in Neoarchaean subduction zones](https://doi.org/10.1038/s41561-022-01071-5)
- Nature Geoscience · [High normal stress promoted supershear rupture during the 2023 Mw 7.8 Kahramanmaraş earthquake](https://doi.org/10.1038/s41561-025-01893-z)
- Robotics and Autonomous Systems · [Real-time reduction of hand motion tremors and preservation of trajectory structure using Bi-LSTM network and leap motion](https://doi.org/10.1016/j.robot.2026.105686)
- Science · [AI-driven robots are making new materials, improving solar cells and other technologies](https://doi.org/10.1126/science.aba5361)
- 出处待核 · [Trade-offs in LLM Compute for Reasoning-Intensive Information Retrieval](https://openreview.net/forum?id=3TplyuzvBd)
