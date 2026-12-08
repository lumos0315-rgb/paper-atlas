import csv
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import numpy as np

from paper_trends.atlas_inventory import Inventory, PAPER_FIELDS
from paper_trends.atlas_http import source_relations
from paper_trends.atlas_search import has_required_names, required_names, snippets
from paper_trends.atlas_store import Atlas, publish, safe_url
from paper_trends.atlas_topics import Lexicon, node_id, published_topics, tree
from paper_trends.common import write_json


class AtlasTests(unittest.TestCase):
    def test_required_method_needs_source_evidence(self):
        qwen = Mock()
        qwen.ask.return_value = {
            "names": [{"mention": "扩散模型", "aliases": ["image generation"]}]
        }
        required = required_names(
            "只有少量图片，想用扩散模型合成缺陷作为训练数据", qwen
        )
        gan = {
            "title": "Few-shot Defect Image Generation",
            "abstract": "We train a data-efficient StyleGAN2 to generate defect examples.",
        }
        diffusion = {
            "title": "Conditional synthesis",
            "abstract": "Several baselines use generative networks. We train a conditional dif- fusion model on a few industrial examples.",
        }
        self.assertFalse(has_required_names(gan, required))
        self.assertTrue(has_required_names(diffusion, required))
        self.assertIn(
            "conditional dif- fusion model",
            snippets(diffusion, "industrial defects", required)[1],
        )
        qwen.ask.return_value = {"names": []}
        self.assertFalse(
            has_required_names(gan, required_names("想用扩散模型合成缺陷", qwen))
        )
        self.assertEqual(required_names("不使用扩散模型生成图像", qwen), [])
        self.assertEqual(required_names("扩散模型或 GAN 都可以", qwen), [])

    def test_revised_groups_keep_existing_fine_topic_links(self):
        rows = [
            ("数据挖掘", "社会与教育", "金融风险预测", "financial risk prediction"),
            (
                "数据挖掘",
                "社会与教育",
                "学习效果预测",
                "student performance prediction",
            ),
        ]
        ids = [node_id(r[:3]) for r in rows]
        nodes = tree(published_topics(rows), ids)
        self.assertEqual(
            [nodes[nodes[k]["parent"]]["label"] for k in ids],
            ["金融数据分析", "教育数据分析"],
        )
        self.assertEqual(nodes[ids[0]]["label"], "金融风险预测")

    def test_primary_task_precedes_comparison_datasets(self):
        lex = Lexicon(
            [
                ("工业检测", "质检", "产品检测", "industrial anomaly detection"),
                ("医学影像", "诊断", "病灶检测", "lesion detection"),
                ("具身智能", "控制", "机器人操作", "robot manipulation"),
                ("自动驾驶", "驾驶行为", "端到端驾驶", "driving planner"),
            ]
        )
        medical = np.zeros(4)
        lex.adjust(
            medical,
            "Medical Anomaly Detection",
            "We compare our setting to industrial anomaly detection on MVTec AD.",
        )
        self.assertGreater(medical[1], medical[0])
        driving = np.zeros(4)
        lex.adjust(
            driving,
            "Vision-Language-Action Models for Autonomous Driving",
            "We adapt a robot manipulation backbone to driving.",
        )
        self.assertGreater(driving[3], driving[2])
        inspection = np.zeros(4)
        lex.adjust(
            inspection,
            "Industrial Anomaly Detection",
            "Our method was inspired by medical image analysis.",
        )
        self.assertGreater(inspection[0], inspection[1])

    def test_identity_alias_and_unverified_source(self):
        inv = Inventory({"/sample.pdf", "/copy.pdf"})
        x = inv.add(
            "预印本",
            "x",
            {
                "id": "Xsample",
                "title": "A detailed independent paper about robots",
                "authors": "Jane Doe",
                "venue": "arXiv",
                "year": 2024,
                "arxiv": "2201.00001v2",
                "pdf": "/sample.pdf",
            },
            "same",
        )
        inv.add(
            "已发表",
            "a",
            {
                "id": "A123",
                "title": "A detailed independent paper about robots",
                "authors": "Jane Doe",
                "venue": "CVPR",
                "year": 2025,
                "doi": "10.1000/example",
                "arxiv": "2201.00001",
                "pdf": "/copy.pdf",
                "scope_status": "目录收录",
            },
            "same",
        )
        self.assertEqual(len(inv.items), 1)
        self.assertEqual(inv.items[x]["venue"], "CVPR")
        self.assertEqual(len(inv.files), 2)
        inv.add(
            "版本",
            "b",
            {
                "id": "B",
                "title": "A detailed independent paper about robots",
                "authors": "Jane Doe",
                "venue": "CVPR",
                "year": 2025,
                "doi": "10.1000/distinct",
            },
        )
        self.assertEqual(len(inv.items), 2)
        self.assertEqual(safe_url("javascript:alert(1)"), "")

    def test_counts_and_fts_use_unique_papers_with_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            out = folder / "fixture"
            out.mkdir()
            rows = [
                (
                    "气象",
                    "台风预报",
                    "台风强度预测",
                    "typhoon intensity|tropical cyclone",
                ),
                (
                    "气象",
                    "降水预报",
                    "降水临近预报",
                    "precipitation nowcasting|rain forecast",
                ),
            ]
            nodes = tree(rows)
            with closing(sqlite3.connect(folder / "inventory.sqlite")) as db:
                db.execute("create table records(" + ",".join(PAPER_FIELDS) + ")")
                db.executescript(
                    "create table sources(source,source_id,paper_id);create table files(path,paper_id,sha);create table editions(venue,year,coverage);"
                )
                for i, (venue, year, title) in enumerate(
                    [
                        ("CVPR", 2026, "Typhoon intensity"),
                        ("CVPR", 2025, "Precipitation nowcasting"),
                        ("TMLR", 2026, "Rain forecast"),
                    ]
                ):
                    item = dict(
                        id=str(i),
                        title=title,
                        abstract=title,
                        venue=venue,
                        year=year,
                        text_kind="abstract",
                    )
                    db.execute(
                        "insert into records values("
                        + ",".join("?" for _ in PAPER_FIELDS)
                        + ")",
                        [item.get(k, "") for k in PAPER_FIELDS],
                    )
                    db.execute(
                        "insert into sources values(?,?,?)", ("fixture", str(i), str(i))
                    )
                db.commit()
            with closing(sqlite3.connect(out / "labels.sqlite")) as db:
                db.execute("create table labels(id,leaf,signal,evidence,score,margin)")
                for i, n in enumerate((0, 1, 1)):
                    db.execute(
                        "insert into labels values(?,?,?,?,?,?)",
                        (str(i), node_id(rows[n][:3]), "明确", "sample", 0.8, 0.1),
                    )
                db.commit()
            write_json(
                out / "taxonomy.json",
                {
                    "nodes": list(nodes.values()),
                    "rows": rows,
                    "version": "test",
                    "curated": 2,
                    "qwen_discovered": 0,
                    "reused": 0,
                },
            )
            write_json(folder / "inventory-info.json", {"unique": 3, "linked_files": 0})
            write_json(out / "vectors.json", {})
            manifest = publish(folder, out, lambda *a, **k: None)
            self.assertEqual(manifest["unassigned"], 0)
            a = Atlas(out)
            with closing(a.db()) as db:
                view = a.topics(db, "CVPR", "2026", "root")
                self.assertEqual((view["total"], view["children"][0]["count"]), (1, 1))
                dom = view["children"][0]["id"]
                self.assertEqual(a.topics(db, "", "", dom)["node"]["count"], 3)
                relations = source_relations(a, db, "2026", dom)
                self.assertEqual(
                    relations["rows"],
                    [
                        ["CVPR", node_id(rows[0][:2]), 1],
                        ["TMLR", node_id(rows[1][:2]), 1],
                    ],
                )
                leaf = node_id(rows[1][:3])
                self.assertEqual(
                    source_relations(a, db, "", leaf)["rows"],
                    [
                        ["CVPR", leaf, 1],
                        ["TMLR", leaf, 1],
                    ],
                )
                listing = a.papers(db, "", "", node_id(rows[1][:2]), 2)
                self.assertEqual((listing["total"], listing["page"]), (2, 1))
                self.assertEqual(a.papers(db, "TMLR", "2025", "root", 1)["total"], 0)
                self.assertEqual(
                    db.execute(
                        "select rowid from search_fts where search_fts match 'typhoon'"
                    ).fetchone()[0],
                    0,
                )
            with (out / "papers.csv").open(encoding="utf-8-sig") as f:
                self.assertEqual(len(list(csv.reader(f))), 4)
