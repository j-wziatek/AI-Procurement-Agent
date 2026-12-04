"""Verify score breakdowns and read-only scenario comparisons"""

from contextlib import closing
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from database.init_db import initialize
from src import database, offer_scoring
from src.server import compare_offers


class OfferScoringTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        db_path = root / "scoring.db"
        initialize(db_path)
        with patch.object(database, "DB_PATH", db_path):
            with closing(database.get_connection()) as conn, conn:
                conn.execute("INSERT INTO Tenders(tender_id,name) VALUES ('PRZ-001','Zakup')")
                conn.execute("INSERT INTO Suppliers(name) VALUES ('A'), ('B'), ('C')")
                conn.execute("""
                    INSERT INTO Offers(tender_id,supplier_id)
                    VALUES ('PRZ-001', 1), ('PRZ-001', 2), ('PRZ-001', 3)
                """)
        patcher = patch.object(database, "DB_PATH", db_path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def criteria(self, price_weight=60, delivery_weight=40):
        return [
            offer_scoring.Criterion(
                key="price",
                weight=price_weight,
                method="lowest_price_ratio",
                comparison_basis="Netto w PLN, taki sam zakres i okres",
            ),
            offer_scoring.Criterion(
                key="delivery",
                weight=delivery_weight,
                method="manual",
                rule="100 pkt do 14 dni, 50 pkt do 21 dni, dalej 0 pkt",
            ),
        ]

    def assessments(self):
        return [
            offer_scoring.OfferAssessment.model_validate({
                "offer_id": 1,
                "inputs": {
                    "price": {"value": "1000", "source": "a.pdf s. 1"},
                    "delivery": {"value": 50, "source": "a.pdf s. 2"},
                },
            }),
            offer_scoring.OfferAssessment.model_validate({
                "offer_id": 2,
                "inputs": {
                    "price": {"value": "1500", "source": "b.pdf s. 1"},
                    "delivery": {"value": 100, "source": "b.pdf s. 2"},
                },
            }),
            offer_scoring.OfferAssessment(
                offer_id=3,
                exclusion_reason="Brak wymaganego potwierdzenia",
            ),
        ]

    def test_scenario_reweights_and_preserves_saved_criteria(self):
        baseline = compare_offers("PRZ-001", self.criteria(80, 20), self.assessments(), True)
        scenario = compare_offers("PRZ-001", self.criteria(40, 60), self.assessments(), True)

        self.assertEqual([row["offer_id"] for row in baseline["ranking"]], [1, 2])
        self.assertEqual([row["offer_id"] for row in scenario["ranking"]], [2, 1])
        self.assertEqual(scenario["ranking"][0]["points"], 86.67)
        self.assertEqual(scenario["offer_count"], 3)
        self.assertEqual(scenario["excluded_count"], 1)
        self.assertIsNone(scenario["offers"][2]["partial_points"])
        self.assertEqual(database.get_tender_details("PRZ-001")["criteria"], {})

    def test_defaults_are_draft_and_zero_is_distinct_from_missing(self):
        default_result = compare_offers("PRZ-001")
        self.assertEqual(default_result["total_weight"], 80)
        self.assertFalse(default_result["criteria_confirmed"])
        self.assertEqual(default_result["ranking"], [])

        assessment = self.assessments()[0]
        assessment.inputs["delivery"].value = Decimal(0)
        draft = compare_offers("PRZ-001", self.criteria(), [assessment])
        offered = draft["offers"][0]["criteria"][1]
        missing = draft["offers"][1]["criteria"][1]
        self.assertEqual(offered["score"], 0)
        self.assertIsNone(missing["score"])
        self.assertEqual(draft["ranking"], [])

    def test_saved_criteria_apply_their_weights_and_automatic_rules(self):
        with closing(database.get_connection()) as conn, conn:
            conn.execute(
                "UPDATE Tenders SET criteria_json = ? WHERE tender_id = 'PRZ-001'",
                ('''{"scoring":[
                    {"key":"completeness","weight":"60%","method":"completeness"},
                    {"key":"transparency","weight":"40 %","method":"cost_breakdown"}
                ]}''',),
            )
        assessment = offer_scoring.OfferAssessment.model_validate({
            "offer_id": 1,
            "inputs": {
                "completeness": {"value": 1, "source": "Brak gwarancji"},
                "transparency": {"value": "lump_sum", "source": "a.pdf s. 3"},
            },
        })
        result = compare_offers("PRZ-001", assessments=[assessment])
        self.assertEqual(result["criteria_source"], "tender")
        self.assertEqual(result["ranking"], [{"rank": 1, "offer_id": 1, "points": 65}])

    def test_percent_weights_in_legacy_criteria_and_scenarios(self):
        with closing(database.get_connection()) as conn, conn:
            conn.execute(
                "UPDATE Tenders SET criteria_json = ? WHERE tender_id = 'PRZ-001'",
                ('{"price":"40%","quality":60,"regula_punktacji":"Najlepsza oferta: 100 pkt"}',),
            )
        legacy = compare_offers("PRZ-001")
        self.assertEqual(legacy["total_weight"], 100)
        self.assertEqual(len(legacy["criteria"]), 2)
        self.assertEqual(legacy["scoring_guidance"], "Najlepsza oferta: 100 pkt")
        scenario = self.criteria("39,5%", "60,5%")
        result = compare_offers("PRZ-001", scenario, self.assessments(), True)
        self.assertEqual(result["total_weight"], 100)
        self.assertEqual(result["ranked_count"], 2)
        with self.assertRaisesRegex(ValueError, "less than or equal to 100"):
            self.criteria("101%", 0)

    def test_price_needs_common_basis_and_unknown_offers_are_rejected(self):
        criteria = self.criteria()
        criteria[0].comparison_basis = ""
        result = compare_offers("PRZ-001", criteria, self.assessments(), True)
        self.assertIsNone(result["offers"][0]["criteria"][0]["score"])
        self.assertEqual(result["ranking"], [])
        with self.assertRaisesRegex(ValueError, "nie należy do przetargu"):
            compare_offers(
                "PRZ-001", self.criteria(), [offer_scoring.OfferAssessment(offer_id=999)], True,
            )


if __name__ == "__main__":
    unittest.main()
