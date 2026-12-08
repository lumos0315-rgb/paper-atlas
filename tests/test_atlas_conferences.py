import gzip
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from paper_trends import atlas_conferences as atlas


class FakeMetadata:
    def __init__(self, body):
        self.body = body

    def get(self, url):
        if urlsplit(url).path.endswith(".pdf"):
            raise AssertionError("a catalogue reader requested a paper PDF")
        return self.body(url) if callable(self.body) else self.body


class ConferenceCatalogues(unittest.TestCase):
    def test_acl_tracks_and_open_links(self):
        xml = b"""<collection id="2025.acl"><volume id="long"><meta><booktitle>Annual Meeting of the Association for Computational Linguistics</booktitle></meta>
          <paper id="0"><title>Introduction</title></paper><paper id="1"><title>Test <i>paper</i></title><author><first>Jane</first><last>Smith</last></author><pdf/></paper>
          <paper id="2"><title>Another paper</title></paper></volume>
          <volume id="srw"><meta><booktitle>ACL Student Research Workshop</booktitle></meta><paper id="1"><title>Other track</title></paper></volume></collection>"""
        rows, audit = atlas.anthology("ACL", 2025, FakeMetadata(xml))
        self.assertEqual(
            (audit["candidates"], audit["included"], audit["excluded"]), (4, 2, 2)
        )
        self.assertEqual(rows[0]["authors"], ["Jane Smith"])
        self.assertEqual(
            rows[0]["open_url"], "https://aclanthology.org/2025.acl-long.1.pdf"
        )
        self.assertEqual(rows[1]["open_url"], "")
        xml = b"""<collection id="2025.findings"><volume id="emnlp"><meta><booktitle>Findings of EMNLP</booktitle></meta><paper id="1"><title>B</title></paper></volume><volume id="acl"><meta><booktitle>Findings of ACL</booktitle></meta><paper id="1"><title>A</title></paper></volume></collection>"""
        rows, _ = atlas.anthology("Findings of ACL", 2025, FakeMetadata(xml))
        self.assertEqual([r["title"] for r in rows], ["A"])
        self.assertEqual(
            atlas.anthology("Findings of ACL", 2020, None)[1]["status"], atlas.NOT_HELD
        )

    def test_auai_metadata_includes_articles_without_pdf(self):
        page = b"""<table><tr><td>1</td><td><h4>Title</h4>Ada Example, Yves Example<div class="collapse" id="paper7">Abstract</div></td></tr></table>"""
        rows, cov = atlas.old_uai(2017, FakeMetadata(page))
        self.assertEqual(cov["included"], 1)
        self.assertEqual(rows[0]["authors"], ["Ada Example", "Yves Example"])
        self.assertEqual(rows[0]["open_url"], "")
        self.assertEqual(rows[0]["abstract"], "Abstract")

    def test_pmlr_satellite_volume_is_not_the_main_conference(self):
        index = b"""<ul class="proceedings-list"><li><a href="v267">Volume 267</a> Proceedings of ICML 2025</li><li><a href="v292">Volume 292</a> TerraBytes at ICML 2025</li></ul>"""
        main = b"""<div class="paper"><span class="title">The method</span><a href="example25.html">abs</a></div>"""

        def page(url):
            if url.endswith("v267/"):
                return main
            if url == "https://proceedings.mlr.press/":
                return index
            self.fail("irrelevant satellite volume was fetched")

        rows, audit = atlas.pmlr("ICML", 2025, FakeMetadata(page))
        self.assertEqual(audit["included"], 1)
        self.assertEqual(rows[0]["source_url"], "https://proceedings.mlr.press/v267/")
        self.assertEqual(rows[0]["open_url"], "")

    def test_ieee_excludes_ral_and_front_matter(self):
        name = "2024 IEEE International Conference on Robotics and Automation (ICRA)"

        def reply(url):
            if "query.container-title" in parse_qs(urlsplit(url).query):
                return json.dumps(
                    {
                        "message": {
                            "items": [
                                {"DOI": "10.1109/icra.123", "container-title": [name]}
                            ]
                        }
                    }
                ).encode()
            rows = [
                dict(
                    DOI="10.1109/icra.123",
                    title=["A robot method"],
                    author=[{"given": "Ada", "family": "Lee"}],
                ),
                dict(
                    DOI="10.1109/lra.123",
                    title=["Conference presentation from RA-L"],
                    author=[{"family": "Lee"}],
                ),
                dict(DOI="10.1109/icra.991", title=["Table of Contents"]),
                dict(
                    DOI="10.1109/icra.992",
                    title=[
                        "Index of papers presented at ICRA 2024 and published in IEEE Robotics and Automation Letters"
                    ],
                ),
                dict(DOI="10.1109/icra.993", title=["ICRA 2024 Breaker Page"]),
                dict(
                    DOI="10.1109/icra.994",
                    title=[
                        "Using Non-Expert Data to Robustify Imitation Learning via Offline Reinforcement Learning"
                    ],
                ),
            ]
            for row in rows:
                row["container-title"] = [name]
            return json.dumps(
                {"message": {"items": rows, "total-results": len(rows)}}
            ).encode()

        rows, cov = atlas.ieee("ICRA", 2024, FakeMetadata(reply))
        self.assertEqual(
            [r["doi"] for r in rows], ["10.1109/icra.123", "10.1109/icra.994"]
        )
        self.assertEqual((cov["included"], cov["excluded"]), (2, 4))
        self.assertEqual(rows[0]["open_url"], "")

    def test_index_and_idempotent_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            source, index = out / "dblp-2026-12-01.xml.gz", out / "index.sqlite"

            def rec(key, title, doi, book="ICRA", pages="1-9"):
                return f'<inproceedings key="conf/icra/{key}"><author>Ren&eacute; Example 0001</author><title>{title}.</title><booktitle>{book}</booktitle><pages>{pages}</pages><ee>https://doi.org/{doi}</ee><crossref>conf/icra/2024</crossref></inproceedings>'

            xml = (
                "<dblp>"
                + " " * (1024 * 1024 - 9)
                + rec("A", "M&ouml;t&ion", "10.1109/icra.1").replace("&ion", "ion")
                + rec("B", "Robots", "10.1109/icra.2")
                + rec("C", "Workshop", "10.1109/icra.3", book="ICRA Workshop")
                + rec("D", "Brief", "10.1109/icra.4", pages="7-8")
                + "</dblp>"
            )
            with gzip.open(source, "wb") as stream:
                stream.write(xml.encode("latin-1"))
            atlas.dblp_cache(source, index)
            with sqlite3.connect(index) as db:
                rows = list(db.execute("select title,authors from entry order by id"))
                self.assertEqual(len(rows), 3)
                self.assertEqual(rows[0], ("Mötion", '["René Example"]'))
            target, audit = atlas.paths(out, "ICRA", 2024)
            base = atlas.record(
                "ICRA", 2024, "Mötion", [], "", "", "", "", "local", "official", ""
            )
            atlas.write(target, json.dumps(base) + "\n")
            atlas.jsonfile(audit, atlas.summary("ICRA", 2024, atlas.PUB, "", [base]))
            for _ in range(2):
                atlas.crosscheck("ICRA", 2024, out, index, source.name)
                merged = [json.loads(s) for s in target.read_text().splitlines()]
                self.assertEqual(
                    [r["doi"] for r in merged], ["10.1109/icra.1", "10.1109/icra.2"]
                )
                check = atlas.read(audit)["dblp_check"]
                self.assertEqual(
                    (
                        check["doi_enriched"],
                        check["matched"],
                        check["added"],
                        check["unresolved_index_only"],
                    ),
                    (1, 1, 1, 1),
                )

    def test_shared_programme_url_cannot_merge_different_titles(self):
        def paper(ident, title, doi=""):
            return atlas.record(
                "KDD",
                2026,
                title,
                [],
                "https://example.org/programme",
                "",
                doi,
                "",
                ident,
                "organizer",
                "https://example.org/programme",
            )

        matched, extra = atlas.merge_formal(
            [paper("a", "One"), paper("b", "Two", "10.1234/b")],
            [paper("c", "Three"), paper("d", "Two", "10.1234/not-b")],
        )
        self.assertFalse(matched)
        self.assertEqual(len(extra), 2)

    def test_archive_does_not_publish_unreviewed_recovery_download_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "archive.sqlite3"
            with sqlite3.connect(archive) as db:
                db.executescript("""create table editions (venue, year, source, state, coverage);
                    insert into editions values ('AAAI',2026,'https://ojs.aaai.org/','catalogued','publisher_deposited_metadata');
                    create table papers(id,filename,title,authors,landing,url,track,state,catalogued,venue,year);
                    insert into papers values (1,'10.1609_aaai.v40i1.123.pdf','One','[]','https://ojs.aaai.org/index.php/AAAI/article/view/123','https://arxiv.org/pdf/wrong','Research','available',1,'AAAI',2026);""")
            with patch.object(atlas, "ARCHIVE", archive):
                rows, _ = atlas.legacy("AAAI", 2026)
            self.assertEqual(rows[0]["doi"], "10.1609/aaai.v40i1.123")
            self.assertEqual(rows[0]["open_url"], "")
            self.assertEqual(rows[0]["local_id"], "A1")


if __name__ == "__main__":
    unittest.main()
