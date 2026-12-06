"""Verify that confirmed comparisons are stored as versions and read back"""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from database.init_db import initialize
from src import database, pdf_reader, server
from src.comparison_results import OfferComment
from src.offer_scoring import Criterion, OfferAssessment

CRITERIA = [
    Criterion(key="Cena", weight=60, method="lowest_price_ratio", comparison_basis="Cena netto PLN za całość"),
    Criterion(key="Gwarancja", weight=40, method="manual", rule="24 mies. = 50 pkt, 48 mies. = 100 pkt"),
]


def assessment(offer_id, price, warranty, exclusion=""):
    inputs = {"Cena": {"value": price, "source": f"oferta{offer_id}.pdf, s. 1"}}
    if warranty is not None:
        inputs["Gwarancja"] = {"value": warranty, "source": f"oferta{offer_id}.pdf, s. 1"}
    return OfferAssessment(offer_id=offer_id, inputs=inputs, exclusion_reason=exclusion)


class ComparisonResultsTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        (root / "PDF_in").mkdir()
        for module, attribute, value in (
            (database, "BASE_DIR", root),
            (database, "DB_PATH", root / "procurement.db"),
            (pdf_reader, "PDF_IN_DIR", root / "PDF_in"),
        ):
            patcher = patch.object(module, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        initialize(database.DB_PATH)
        scoring = [criterion.model_dump(mode="json") for criterion in CRITERIA]
        server.create_tender("Monitory", "Opis", {"Ilość": 3}, {"scoring": scoring}, confirmed=True)
        server.create_tender("Drugi", "Opis", {"Ilość": 1}, {"scoring": scoring}, confirmed=True)
        with closing(database.get_connection()) as conn, conn:
            for name in ("Alfa", "Beta", "Gamma"):
                supplier = conn.execute("INSERT INTO Suppliers(name) VALUES (?)", (name,)).lastrowid
                conn.execute("INSERT INTO Offers(tender_id, supplier_id) VALUES ('PRZ-001', ?)", (supplier,))
        self.assessments = [assessment(1, 1000, 50), assessment(2, 800, 100), assessment(3, 500, None)]

    def test_save_requires_confirmation_and_complete_weights(self):
        self.assertEqual(server.save_comparison("PRZ-001", assessments=self.assessments),
                         {"needs_confirmation": True})
        partial = [CRITERIA[0]]
        prices = [assessment(offer_id, price, None) for offer_id, price in ((1, 1000), (2, 800), (3, 500))]
        with self.assertRaisesRegex(ValueError, "100%"):
            server.save_comparison("PRZ-001", partial, prices, True, confirmed=True)
        with self.assertRaisesRegex(ValueError, "nie ma ofert"):
            server.save_comparison("PRZ-002", confirmed=True)
        with self.assertRaisesRegex(ValueError, "nie należy"):
            server.save_comparison("PRZ-001", assessments=self.assessments, confirmed=True,
                                   offer_comments=[OfferComment(offer_id=99, risks="x")])

    def test_saved_versions_match_ranking_and_keep_history(self):
        first = server.save_comparison(
            "PRZ-001", assessments=self.assessments, confirmed=True,
            offer_comments=[OfferComment(offer_id=2, strengths="Najdłuższa gwarancja")],
        )
        self.assertEqual(first["version"], 1)
        self.assertEqual([row["offer_id"] for row in first["ranking"]], [2, 1])

        results = server.comparison_results("PRZ-001")
        self.assertEqual(results["view"], "results")
        self.assertEqual([offer["offer_id"] for offer in results["offers"]], [2, 1, 3])
        winner, _, incomplete = results["offers"]
        self.assertEqual((winner["rank"], winner["strengths"]), (1, "Najdłuższa gwarancja"))
        self.assertEqual(winner["total_score"], 77.5)  # 500/800*100*0.6 + 100*0.4
        self.assertIsNone(incomplete["rank"])
        self.assertEqual(incomplete["evaluated_weight"], 60.0)
        self.assertEqual([item["key"] for item in results["criteria"]], ["Cena", "Gwarancja"])

        # A new comparison becomes version 2 and the first stays readable
        changed = [assessment(1, 1000, 100), assessment(2, 800, 50), assessment(3, 500, 50, "Monitor 24 cale")]
        self.assertEqual(server.save_comparison("PRZ-001", assessments=changed, confirmed=True)["version"], 2)
        latest = server.comparison_results("PRZ-001")
        self.assertEqual([item["version"] for item in latest["versions"]], [2, 1])
        self.assertEqual(latest["offers"][2]["exclusion_reason"], "Monitor 24 cale")
        self.assertEqual(server.comparison_results("PRZ-001", 1)["offers"][0]["offer_id"], 2)
        self.assertIn("error", server.comparison_results("PRZ-001", 7))

    def test_overview_lists_every_tender(self):
        server.save_comparison("PRZ-001", assessments=self.assessments, confirmed=True)
        overview = server.comparison_results()
        self.assertEqual(overview["view"], "results_list")
        first, second = overview["tenders"]
        self.assertEqual((first["tender_id"], first["version_count"]), ("PRZ-001", 1))
        self.assertEqual(first["latest"]["winner"]["supplier_name"], "Beta")
        self.assertEqual((first["latest"]["ranked_count"], first["latest"]["offer_count"]), (2, 3))
        self.assertIsNone(second["latest"])
        self.assertEqual(server.comparison_results("PRZ-002")["offers"], [])


if __name__ == "__main__":
    unittest.main()
