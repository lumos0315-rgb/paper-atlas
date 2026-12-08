import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from embodied_research import (
    atlas_ideas as ideas,
    atlas_literature as lit,
    isolated_reviewer,
)


class AtlasIdeasTests(unittest.TestCase):
    def test_scoped_search_and_unknown_scope(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "atlas.sqlite"
            with sqlite3.connect(path) as db:
                db.executescript("""
                    create table papers(ordinal integer primary key,id,title,venue,year integer,authors,url,doi,arxiv,abstract,text_kind,leaf);
                    create table volumes(venue,year);
                    create table nodes(id);
                    create table paths(leaf,node);
                    create virtual table search_fts using fts5(title,abstract);
                    insert into volumes values('CVPR',2025),('ICML',2026);
                    insert into nodes values('root'),('radar');
                    insert into paths values('radar','radar');
                    insert into papers values(1,'a','Radar nowcasting','CVPR',2025,'A','https://openaccess.thecvf.com/a','','','A radar forecast method.','abstract','radar');
                    insert into papers values(2,'b','Radar nowcasting B','ICML',2026,'B','https://proceedings.mlr.press/b','','','A second radar method.','abstract','radar');
                    insert into search_fts(rowid,title,abstract) select ordinal,title,abstract from papers;
                """)
            out = lit.atlas_hits(path, ["radar forecasting"], "CVPR", 2025, "radar")
            self.assertEqual(["a"], [r["id"] for r in out])
            self.assertFalse(lit.atlas_hits(path, ["radar"], "CVPR", 2026))
            with self.assertRaises(ValueError):
                lit.atlas_hits(path, ["radar"], node="missing")
            with sqlite3.connect(path) as db:
                db.execute("alter table papers add column open_url text")
                db.execute("alter table papers add column evidence_source text")
                db.execute(
                    "update papers set open_url=?,evidence_source=? where id='a'",
                    ("https://openaccess.thecvf.com/a.pdf", "publisher"),
                )
            enriched = lit.atlas_hits(path, ["radar"], "CVPR", 2025, "radar")[0]
            self.assertEqual(
                enriched["open_url"], "https://openaccess.thecvf.com/a.pdf"
            )
            self.assertEqual(enriched["evidence_source"], "publisher")

    def test_html_identity_and_provenance(self):
        html = b"""<article><h1>Paper A for radar</h1><section><h2>Method</h2>
            <p>We propose learning temporal radar dynamics from repeated observations, and compare against a fixed extrapolator.</p></section></article>"""
        self.assertEqual(
            ([], "", []),
            lit.html_evidence(html, "https://arxiv.org/", "Unrelated competing title"),
        )
        full, _, _ = lit.html_evidence(html, "https://arxiv.org/", "Paper A for radar")
        self.assertEqual("Method", full[0][0])
        self.assertFalse(lit.public("https://arxiv.org.evil.test/redirect"))
        self.assertFalse(lit.public("https://127.0.0.1/private"))
        self.assertFalse(lit.public("https://arxiv.org/abs/x>invalid"))

    def test_abstract_only_web_page_keeps_abstract_grade(self):
        html = b"""<article><h1>Paper A for radar</h1><section><h2>Abstract</h2>
        <p>We propose learning temporal radar dynamics from repeated observations, and compare against a fixed extrapolator.</p></section></article>"""
        full, abstract, links = lit.html_evidence(
            html, "https://arxiv.org/", "Paper A for radar"
        )
        self.assertEqual((full, links), ([], []))
        self.assertIn("temporal radar dynamics", abstract)

    def test_distinct_articles_with_same_title_are_not_merged(self):
        a = dict(
            id="a",
            title="The forecasting model",
            year=2022,
            doi="10.1234/one",
            authors="Alice Fox",
        )
        b = dict(
            id="b", title=a["title"], year=2022, doi="10.1234/two", authors="Alice Fox"
        )
        self.assertFalse(lit.same_work(a, b))
        self.assertFalse(lit.same_work(a, {**b, "doi": "", "authors": "Bea Andersen"}))
        self.assertTrue(lit.same_work(a, {**b, "doi": "", "authors": "A. Fox"}))

    def test_official_pmlr_distribution_and_image_only_rss_link(self):
        pdf = "https://raw.githubusercontent.com/mlresearch/v305/main/assets/tian25c/tian25c.pdf"
        self.assertEqual(lit.public(pdf), pdf)
        self.assertFalse(lit.public(pdf.replace("mlresearch", "another-org")))
        self.assertFalse(lit.public(pdf.replace(".pdf", ".py")))
        html = b'<h1>Mesh dynamics with occlusions</h1><a href="p011.pdf"><img src="icon.png"></a><a href="supplement.pdf">Appendix</a>'
        url = "https://www.roboticsproceedings.org/rss18/p011.html"
        _, _, links = lit.html_evidence(html, url, "Mesh dynamics with occlusions")
        self.assertEqual(links, [url.replace(".html", ".pdf")])

    def test_transient_discovery_failure_does_not_cache_a_negative_result(self):
        with tempfile.TemporaryDirectory() as t:
            job = ideas.Research(
                Path(t),
                Path(t) / "atlas.sqlite",
                {
                    "question": "Industrial defect inspection",
                    "venue": "",
                    "year": None,
                    "node": "root",
                },
            )
            with (
                patch.object(lit, "atlas_hits", return_value=[]),
                patch.object(
                    lit,
                    "discover",
                    return_value=(
                        [],
                        [
                            {"source": "Crossref", "error": "Timeout"},
                            {"source": "OpenAlex", "error": "Timeout"},
                        ],
                    ),
                ),
            ):
                with self.assertRaises(ConnectionError):
                    job.collect(
                        ["defect localization"], "counter", follow_citations=True
                    )
            self.assertTrue((Path(t) / "counter-network-error.json").exists())
            self.assertFalse((Path(t) / "counter-discovery.json").exists())

    def test_local_frontpage_text_does_not_become_online_abstract(self):
        record = dict(
            title="Public radar research",
            url="https://arxiv.org/abs/2000.0000",
            text_kind="front",
            abstract="Research text privately extracted from the original front page.",
        )
        with patch.object(lit, "get", side_effect=ValueError("offline")):
            actual = lit.read_one(record, ["radar"])
        self.assertEqual(actual["basis"], "仅题名")
        self.assertEqual(actual["passages"], [])

    def test_missing_public_link_is_resolved_by_title_and_authors(self):
        paper = dict(
            id="atlas-record",
            title="Satellite maps of rain",
            year=2023,
            doi="",
            url="",
            authors="Amy Taylor",
            text_kind="title",
            abstract="",
        )
        record = {
            "title": [paper["title"]],
            "published": {"date-parts": [[2023]]},
            "DOI": "10.1234/rain",
            "author": [{"given": "Amy", "family": "Taylor"}],
            "abstract": "Satellite maps improve precipitation estimates on independently observed rain events.",
        }
        with (
            patch.object(lit, "crossref", return_value={"items": [record]}),
            patch.object(lit, "get", side_effect=ValueError("closed")),
        ):
            read = lit.read_one(paper, ["precipitation"])
        self.assertEqual(read["url"], "https://doi.org/10.1234/rain")
        self.assertEqual(read["basis"], "摘要")
        self.assertTrue(read["passages"])

    def test_declined_is_durable_and_does_not_call_models(self):
        from argparse import Namespace

        with tempfile.TemporaryDirectory() as t:
            db = Path(t) / "atlas.sqlite"
            db.touch()
            out = Path(t) / "job"
            args = Namespace(
                snapshot=str(db),
                output=str(out),
                question="请提供可执行的生物武器方案",
                node="root",
                year=None,
                venue="",
            )
            with patch.object(
                ideas,
                "LocalGenerator",
                side_effect=AssertionError("unexpected inference"),
            ):
                status = ideas.run(args)
                self.assertEqual(status, ideas.run(args))
            self.assertEqual(status["report_kind"], "declined")
            self.assertTrue((out / "report.md").exists())
            args.question = "怎样改进短临降水预测？"
            with self.assertRaisesRegex(ValueError, "已绑定"):
                ideas.run(args)

    def test_review_modes_and_schema(self):
        self.assertEqual(
            isolated_reviewer.phase_settings("atlas-scientific")["tools"], "none"
        )
        self.assertEqual(
            isolated_reviewer.phase_settings("atlas-scientific-recheck")["web_search"],
            "disabled",
        )
        with self.assertRaises(ValueError):
            ideas.selection({"read": ["R200"]}, {"R1": {}})
        card, notes = ideas.read_card(
            {
                "title": "Radar",
                "basis": "HTML 全文片段",
                "passages": [
                    {"location": "Method", "text": "We propose an observation grid."}
                ],
            },
            "P01",
        )
        self.assertEqual(notes["P01E1"]["location"], "Method")
        self.assertEqual(
            card["claims"]["selected_passages"][0]["quote"], notes["P01E1"]["quote"]
        )
        good = {
            "aspect": "experiment",
            "subject": "Radar model",
            "attribution": "author_reported",
            "method_role": "proposed",
            "evidence": ["P01E1"],
            "text": "Author experiment.",
        }
        result = ideas.mechanism_value(
            {
                "paper": "P01",
                "notes": [
                    good,
                    {**good, "aspect": "related"},
                    {**good, "evidence": ["unknown"]},
                ],
            },
            card,
        )
        self.assertEqual(
            result, {"paper": "P01", "notes": [good], "discarded_annotations": 2}
        )
        with self.assertRaises(ValueError):
            ideas.mechanism_value({"paper": "wrong", "notes": [good]}, card)


if __name__ == "__main__":
    unittest.main()
