import unittest

import numpy as np

from paper_trends.catalog import canonical_venue, classify_track, deduplicate
from paper_trends.domains import verify_batch
from paper_trends.models import ModelReplyError
from paper_trends.report import assemble, shares
from paper_trends.topics import (
    complete_small,
    discover,
    neighborhood,
    partition,
    review_replies,
    unit,
)


def paper(
    identifier,
    *,
    doi="",
    arxiv="",
    title="A Paper",
    authors="Jane Author",
    text_kind="title",
):
    return {
        "id": identifier,
        "title": title,
        "authors": authors,
        "doi": doi,
        "arxiv": arxiv,
        "pdf": "",
        "text_kind": text_kind,
        "text": "abstract text" if text_kind == "abstract" else "",
        "text_url": "https://example.org/" + identifier,
        "text_paper_id": identifier,
    }


class ArchiveTests(unittest.TestCase):
    def test_conference_aliases_and_tracks(self):
        self.assertEqual(canonical_venue(" NIPS "), "NeurIPS")
        self.assertEqual(canonical_venue("ACMMM"), "ACM MM")
        self.assertEqual(canonical_venue("Conference on Robot Learning"), "CoRL")
        self.assertEqual(classify_track("NeurIPS.cc/2026/Conference"), "main")
        self.assertEqual(
            classify_track("NeurIPS.cc/2026/Evaluations_and_Datasets_Track"),
            "secondary",
        )
        self.assertEqual(
            classify_track("NeurIPS.cc/2026/Position_Paper_Track"), "secondary"
        )
        self.assertEqual(classify_track(""), "unspecified")

    def test_deduplicate_keeps_proceedings_and_reference_for_later_abstract(self):
        first = paper("A1")
        second = paper(
            "X2",
            doi="https://doi.org/10.9/example",
            arxiv="2510.00000v2",
            text_kind="abstract",
        )
        third = paper("X3", doi="10.9/example", title="A Paper, revised")
        result, removed = deduplicate([first, second, third])
        self.assertEqual([record["id"] for record in result], ["A1"])
        self.assertEqual(result[0]["text_paper_id"], "X2")
        self.assertEqual(result[0]["text_kind"], "abstract")
        self.assertEqual([row["kept"] for row in removed], ["A1", "A1"])

    def test_conflicting_dois_remain_distinct(self):
        result, removed = deduplicate(
            [paper("a", doi="10.9/one"), paper("b", doi="10.9/two")]
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(removed, [])


class EvidenceTests(unittest.TestCase):
    def test_validate_local_passage_index_and_title_only(self):
        p = [
            paper("P0", text_kind="abstract"),
            paper("P1"),
            paper("P2", text_kind="abstract"),
        ]
        passages = [
            [
                ("A", "title", None),
                ("weather forecasting from satellite data", "pdf_excerpt", 4),
            ],
            [("B", "title", None)],
            [("C", "title", None), ("surface recovery in fog", "abstract", None)],
        ]
        value = {
            "rows": [
                {"i": 1, "d": "y", "s": 1},
                {"i": 2, "d": "n", "s": -1},
                {"i": 3, "d": "y", "s": 3},
            ]
        }
        checked = verify_batch(value, passages, p)
        self.assertEqual(
            [r["decision"] for r in checked], ["included", "uncertain", "uncertain"]
        )
        self.assertEqual(
            checked[0]["evidence"], "weather forecasting from satellite data"
        )
        self.assertEqual(checked[0]["source_page"], 4)

    def test_reject_incomplete_reply_without_reassigning_ids(self):
        with self.assertRaises(ModelReplyError):
            verify_batch(
                {"rows": [{"i": 2, "d": "y", "s": 0}]},
                [[("test", "title", None)]],
                [paper("p")],
            )


class ThemeTests(unittest.TestCase):
    def test_label_review_recovers_a_truncated_batch(self):
        class Review:
            def ask(self, stage, prompt, payload, schema, cap):
                items = payload["groups"]
                if len(items) > 1:
                    raise ModelReplyError("output truncated")
                return {
                    "topics": [
                        {
                            "id": items[0]["id"],
                            "fits": 1,
                            "label": "",
                            "description": "",
                        }
                    ]
                }

        sample = [{"id": f"F{i}", "paper_count": 1} for i in range(3)]
        self.assertEqual(set(review_replies(Review(), sample)), {"F0", "F1", "F2"})

    def test_small_completion_resolves_an_omission_and_an_ambiguous_duplicate(self):
        class Assign:
            def ask(self, stage, prompt, payload, schema, cap):
                if [paper["i"] for paper in payload["papers"]] != [2, 3]:
                    raise AssertionError(
                        "Only papers missing a unique topic need completion"
                    )
                return {"rows": [{"i": 2, "direction": 1}, {"i": 3, "direction": 2}]}

        groups = [
            {"label": "大气同化", "description": "吸收观测", "papers": [1, 2]},
            {"label": "降水预测", "description": "估计后续降水", "papers": [2]},
        ]
        complete_small(groups, [{"i": i} for i in range(1, 4)], Assign())
        self.assertEqual([g["papers"] for g in groups], [[1, 2], [3]])

    def test_graph_preserves_distinct_tasks_and_all_rows(self):
        rng = np.random.default_rng(42)
        directions = np.repeat(np.eye(3), 20, axis=0)
        values = unit(directions + rng.normal(0, 0.015, directions.shape))
        graph, _, _ = neighborhood(values)
        found, _, _ = partition(graph, values, len(values))
        self.assertEqual(len(found), 3)
        self.assertEqual(sorted(i for group in found for i in group), list(range(60)))
        self.assertTrue(all(len({i // 20 for i in group}) == 1 for group in found))

    def test_title_only_rows_have_real_fine_topic_and_weaker_evidence(self):
        class Labels:
            def clip(self, text, limit):
                return text[:limit]

            def ask(self, stage, prompt, payload, schema, cap):
                return {
                    "topics": [
                        {
                            "id": g["id"],
                            "label": f"实验方向 {g['id']}",
                            "description": "描述实际研究任务。",
                        }
                        for g in payload["groups"]
                    ]
                }

        rows = [
            paper(
                str(i),
                text_kind="abstract",
                title="weather forecasting" if i < 21 else "robot control",
            )
            for i in range(42)
        ]
        rows.extend(
            [
                paper("x", title="station weather forecasts"),
                paper("y", title="robot navigation"),
            ]
        )
        values = unit(np.vstack((np.repeat(np.eye(2), 21, axis=0), np.eye(2))))
        scope = {"papers": rows, "domain": "", "venue": "Example"}
        decisions = {row["id"]: {"decision": "included"} for row in rows}
        discovered = discover(scope, decisions, values, Labels(), lambda *a, **k: None)
        self.assertEqual(
            discovered["sub_assignments"]["x"], discovered["sub_assignments"]["0"]
        )
        self.assertEqual(
            discovered["sub_assignments"]["y"], discovered["sub_assignments"]["41"]
        )
        self.assertEqual(discovered["assignment_signals"]["x"]["strength"], "weak")
        self.assertEqual(set(discovered["sub_assignments"]), set(decisions))

    def test_report_enforces_complete_and_consistent_topic_assignment(self):
        scope = {"papers": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}
        decisions = {
            "a": {"decision": "included"},
            "b": {"decision": "included"},
            "c": {"decision": "excluded"},
        }
        discovered = {
            "assignments": {"a": "T01", "b": "T01"},
            "sub_assignments": {"a": "F001", "b": "F002"},
            "assignment_signals": {"a": {}, "b": {}},
            "topics": [
                {
                    "id": "T01",
                    "label": "气象预测",
                    "count": 2,
                    "children": [
                        {"id": "F001", "label": "降水临近预报", "count": 1},
                        {"id": "F002", "label": "气象资料同化", "count": 1},
                    ],
                }
            ],
        }
        topics, counts = assemble(scope, decisions, discovered)
        self.assertEqual(counts["included"], 2)
        self.assertEqual(
            [(row["id"], row["display_share"]) for row in topics], [("T01", 100)]
        )
        discovered["sub_assignments"].pop("b")
        with self.assertRaises(ValueError):
            assemble(scope, decisions, discovered)

    def test_rounding_keeps_the_whole_figure(self):
        rounded = shares([{"count": 1}, {"count": 1}, {"count": 1}], 3)
        self.assertEqual([row["display_share"] for row in rounded], [33.4, 33.3, 33.3])


if __name__ == "__main__":
    unittest.main()
