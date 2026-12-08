import base64
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from paper_trends.atlas_idea_service import Research
from paper_trends.atlas_journals import eligible, from_epmc
from paper_trends.atlas_online_edition import Identity, linksame
from paper_trends.atlas_online_update import CN, cutoff_time


class OnlineAtlasTests(unittest.TestCase):
    def test_offline_and_busy_create_no_jobs(self):
        with tempfile.TemporaryDirectory() as temp:
            service = Research(Path(temp))
            for available, busy, expected in [(False, False, 503), (True, True, 409)]:
                with (
                    patch.object(service, "ready", return_value=available),
                    patch.object(service, "busy", return_value=busy),
                ):
                    code, _ = service.submit(
                        {"question": "触觉校准"}, service.invite.decode()
                    )
                self.assertEqual(code, expected)
                self.assertFalse(any(p.is_dir() for p in Path(temp).iterdir()))

    def test_public_identity_matches_the_live_nonce(self):
        with tempfile.TemporaryDirectory() as temp:
            service = Research(Path(temp))
            nonce = "browser_challenge_1"
            with patch.object(service, "ready", return_value=True):
                result = service.health(nonce)
            raw = base64.urlsafe_b64decode(result["signature"] + "==")
            service.key.public_key().verify(
                encode_dss_signature(
                    int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
                ),
                nonce.encode(),
                ec.ECDSA(hashes.SHA256()),
            )

    def test_identity_does_not_merge_publisher_queries_or_different_dois(self):
        self.assertNotEqual(
            linksame("https://ieeexplore.ieee.org/document.jsp?arnumber=123"),
            linksame("https://ieeexplore.ieee.org/document.jsp?arnumber=321"),
        )
        identity = Identity()
        fields = {
            "title": "Distinct methods of evaluating model uncertainty",
            "venue": "TPAMI",
            "year": 2023,
            "authors": ["A. Smith"],
        }
        identity.add("first", dict(fields, doi="10.1234/one"))
        self.assertIsNone(identity.lookup(dict(fields, doi="10.1234/two")))
        self.assertEqual(identity.lookup(dict(fields, doi="10.1234/one")), "first")

    def test_different_reproducibility_teams_can_publish_the_same_title(self):
        identity = Identity()
        paper = {
            "title": "Reproducibility study of Robust Fair Clustering",
            "venue": "TMLR",
            "year": 2024,
        }
        identity.add(
            "a",
            dict(
                paper,
                url="https://openreview.net/forum?id=Xu1sEPhjqH",
                authors=["Lucas Ponticelli"],
            ),
        )
        self.assertIsNone(
            identity.lookup(
                dict(
                    paper,
                    url="https://openreview.net/forum?id=H1hLNjwrGy",
                    authors=["Iason Skylitsis"],
                )
            )
        )

    def test_research_scope_clinical_benchmark_and_administrative_material(self):
        self.assertEqual(
            eligible("full", "Call for special issue proposals", ""), "excluded_type"
        )
        self.assertEqual(
            eligible("focus", "Clinical validation of AI chatbots", ""), "research"
        )
        self.assertEqual(
            eligible(
                "focus",
                "Recovery of skin lesions",
                "Existing machine learning software was used to crop images.",
            ),
            "outside_focus",
        )

    def test_europe_pmc_preserves_primary_fulltext(self):
        item = {
            "id": "1",
            "source": "MED",
            "pubYear": "2022",
            "pmcid": "PMC1234",
            "title": "A robotics study",
            "isOpenAccess": "Y",
            "hasPDF": "Y",
            "fullTextUrlList": {
                "fullTextUrl": [
                    {
                        "url": "https://example.org/MOESM1_ESM.pdf",
                        "documentStyle": "pdf",
                        "availabilityCode": "OA",
                    }
                ]
            },
        }
        result = from_epmc(
            item, {"scope": "full", "venue": "RA-L", "official": "https://example.org/"}
        )
        self.assertEqual(
            result["open_url"], "https://europepmc.org/articles/PMC1234?pdf=render"
        )

    def test_daily_after_downtime(self):
        self.assertEqual(cutoff_time(datetime(2026, 12, 7, 6, 19, tzinfo=CN)).day, 6)
        self.assertEqual(cutoff_time(datetime(2026, 12, 7, 6, 20, tzinfo=CN)).day, 7)


if __name__ == "__main__":
    unittest.main()
