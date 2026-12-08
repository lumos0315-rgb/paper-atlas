import json
import sqlite3
import unittest
from datetime import date

from paper_trends.atlas_journals import SCHEMA
from paper_trends.atlas_tmlr import forum_id, ingest, parse


def item(ident, stamp="April 2025", title="A robust method", kind="nocertificate"):
    return (
        f'<li class="item {kind}"><h4><a><b>{title}</b></a></h4><p>'
        f"<i>J. Smith, Jr., A. Liu</i>, {stamp} <br>"
        f'[<a href="https://openreview.net/forum?id={ident}">openreview</a>] '
        f'[<a href="https://openreview.net/pdf?id={ident}">pdf</a>]</p></li>'
    )


def page(*items):
    return '<h1>Accepted papers</h1><ul class="list-papers">' + "".join(items) + "</ul>"


class TMLRTests(unittest.TestCase):
    def test_parse_dates_authors_and_verified_pdf(self):
        one = item("Forum_X", kind="survey")
        paper = parse(page(one, one))["Forum_X"]
        self.assertEqual(paper["publisher_month"], "2025-04")
        self.assertEqual(paper["authors"], "J. Smith, Jr.; A. Liu")
        self.assertEqual(paper["kind"], "review")
        self.assertEqual(paper["open_url"], "https://openreview.net/pdf?id=Forum_X")
        self.assertFalse(forum_id("https://fake.example.org/forum?id=Forum_X"))
        for bad in (
            one.replace("/pdf?id=Forum_X", "/pdf?id=Other"),
            one.replace("April 2025", ""),
            one.replace("https://openreview.net/forum", "https://example.org/forum"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(page(bad))
        with self.assertRaises(ValueError):
            parse(page(one, item("Forum_X", title="Conflicting title")))

    def test_cross_source_identity_and_atomic_refresh(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(SCHEMA)
        db.execute(
            "insert into records values('TMLR','journals/tmlr/OldName','DBLP',2025,?)",
            (
                json.dumps(
                    {
                        "url": "https://openreview.net/forum?noteId=other&id=ID_A",
                        "title": "Renamed title",
                    }
                ),
            ),
        )
        db.commit()
        papers = parse(page(item("ID_A"), item("ID_B", stamp="May 2025")))
        observed = date(2025, 6, 14)
        _, counts, matched = ingest(db, papers, 2025, observed, observed)
        self.assertEqual((counts[2025], matched[2025]), (2, 1))
        keys = lambda: dict(
            db.execute(
                "select json_extract(payload,'$.forum_id'), doi from records where provider='Publisher TOC'"
            )
        )
        self.assertEqual(
            keys(), {"ID_A": "journals/tmlr/OldName", "ID_B": "openreview:ID_B"}
        )
        # Once DBLP adds a new record, refreshing binds it without retaining the former provisional key.
        db.execute(
            "insert into records values('TMLR','journals/tmlr/NewName','DBLP',2025,?)",
            (json.dumps({"url": "https://openreview.net/forum?id=ID_B"}),),
        )
        db.commit()
        ingest(db, papers, 2025, observed, observed)
        self.assertEqual(
            keys(), {"ID_A": "journals/tmlr/OldName", "ID_B": "journals/tmlr/NewName"}
        )
        # The publisher only supplies a month. A historical mid-month query cannot erase a later acceptance.
        _, counts, _ = ingest(db, papers, 2025, date(2025, 5, 10), observed)
        self.assertEqual(counts[2025], 1)
        marks = dict(db.execute("select window,complete from sync"))
        self.assertEqual(marks, {"toc:2025-06-14": 1, "toc:2025-05-10": 0})
        self.assertEqual(len(keys()), 2)


if __name__ == "__main__":
    unittest.main()
