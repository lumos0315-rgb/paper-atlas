"""Legacy catalogue links and newer OA metadata share the same public boundary."""

import importlib.util
import unittest
from pathlib import Path

from paper_trends.atlas_bibliography import author_names, open_full_text_url, public_url


class PublicMetadataTests(unittest.TestCase):
    def test_article_identifiers_and_download_queries_survive(self):
        cases = [
            (
                "https://openreview.net/pdf?id=Paper_1&utm_source=mail",
                "https://openreview.net/pdf?id=Paper_1",
            ),
            (
                "https://europepmc.org/articles/PMC11?pdf=render&tool=demo",
                "https://europepmc.org/articles/PMC11?pdf=render",
            ),
            (
                "https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber=42",
                "https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber=42",
            ),
            (
                "https://www.science.org/doi/pdf/10.1126/example?download=true",
                "https://www.science.org/doi/pdf/10.1126/example?download=true",
            ),
        ]
        for original, expected in cases:
            with self.subTest(original=original):
                self.assertEqual(open_full_text_url(original), expected)
        self.assertEqual(
            public_url("https://unknown.example/a", "10.1038/s123"),
            "https://doi.org/10.1038/s123",
        )
        self.assertEqual(
            public_url("", "", "cs/0501001"), "https://arxiv.org/abs/cs/0501001"
        )

    def test_pmlr_official_fulltext_repository(self):
        path = "https://raw.githubusercontent.com/mlresearch/v306/main/assets/lin26g/lin26g.pdf"
        self.assertEqual(open_full_text_url(path), path)
        self.assertEqual(
            open_full_text_url(path.replace("/mlresearch/", "/personal-fork/")), ""
        )
        self.assertEqual(
            open_full_text_url(path.replace("lin26g.pdf", "review.pdf")), ""
        )

    def test_names_and_attachments(self):
        self.assertEqual(
            author_names('[{"given":"J.","family":"Wang"},"A. Li"]'),
            ["J. Wang", "A. Li"],
        )
        self.assertEqual(author_names("Wang, J.; Li, A."), ["Wang, J.", "Li, A."])
        for url in (
            "https://arxiv.org.untrusted.example/paper.pdf",
            "https://login@www.nature.com/x",
            "/private/paper.pdf",
            "https://media.nature.com/1234_MOESM1_ESM.pdf",
            "https://openreview.net/pdf?token=not-an-article",
        ):
            with self.subTest(url=url):
                self.assertEqual(open_full_text_url(url), "")

    def test_static_config_only_contains_public_information(self):
        path = Path(__file__).resolve().parents[1] / "huggingface-space/build.py"
        spec = importlib.util.spec_from_file_location("atlas_static_build", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        configure = module.public_ideas_config
        self.assertEqual(configure(None), {"endpoint": ""})
        self.assertEqual(
            configure({"endpoint": "https://example.org/"}),
            {"endpoint": "https://example.org"},
        )
        for value in (
            {"endpoint": "https://127.0.0.1"},
            {"endpoint": "http://example.org"},
            {"endpoint": "https://example.org/?token=x"},
            {"endpoint": "https://node.internal"},
            {"endpoint": "https://example.org", "invite": "private"},
            {"endpoint": "https://example.org", "publicKey": {"d": "private"}},
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    configure(value)


if __name__ == "__main__":
    unittest.main()
