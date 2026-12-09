"""Verify supplier details and offer exclusion through MCP"""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from database.init_db import initialize
from src import database, offer_scoring, server


class SupplierReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = Path(temporary.name) / "procurement.db"
        initialize(self.db)
        patcher = patch.object(database, "DB_PATH", self.db)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_existing_supplier_is_preserved_and_notes_require_consent(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("ALTER TABLE Suppliers DROP COLUMN contact_name")
            conn.execute("PRAGMA user_version = 2")
            conn.execute("INSERT INTO Suppliers(name,notes) VALUES ('Dostawca','Starsza notatka')")
        initialize(self.db)
        self.assertIsNone(database.get_supplier_details(1)["contact_name"])
        self.assertEqual(
            server.update_supplier(1, note="Zgłoszenie"),
            {"needs_confirmation": True},
        )
        self.assertEqual(database.get_supplier_details(1)["notes"], "Starsza notatka")
        server.update_supplier(1, note="Zgłoszenie", contact_name="Jan Kowalski", confirmed=True)
        detail = server.open_suppliers()["suppliers"][0]
        self.assertEqual(detail["contact_name"], "Jan Kowalski")
        self.assertTrue(detail["notes"].startswith("Starsza notatka"))
        self.assertTrue(detail["notes"].endswith("Zgłoszenie"))

    def test_panel_only_lists_active_participation_and_rejection_excludes_price(self):
        first = server.create_supplier("A", phone="123", contact_name="Anna", confirmed=True)
        server.create_supplier("B", confirmed=True)
        with closing(database.get_connection()) as conn, conn:
            conn.execute("""
                INSERT INTO Tenders(tender_id,name,closes_on)
                VALUES ('PRZ-001','Aktywny',NULL), ('PRZ-002','Archiwalny','2000-01-01')
            """)
            conn.execute("""
                INSERT INTO Offers(tender_id,supplier_id)
                VALUES ('PRZ-001', 1), ('PRZ-001', 2), ('PRZ-002', 1)
            """)
        details = server.open_suppliers()["suppliers"][0]
        self.assertEqual(details["phone"], "123")
        self.assertEqual(first["contact_name"], "Anna")
        self.assertEqual(details["active_tenders"], [{"tender_id": "PRZ-001", "name": "Aktywny"}])
        criteria = [offer_scoring.Criterion(
            key="price", weight=100, method="lowest_price_ratio", comparison_basis="Netto w PLN",
        )]
        scores = [
            offer_scoring.OfferAssessment.model_validate({
                "offer_id": offer_id, "inputs": {"price": {"value": amount, "source": "s. 1"}},
            })
            for offer_id, amount in [(1, 50), (2, 100)]
        ]
        for confirmed_status in (False, True):
            with self.subTest(confirmed_status=confirmed_status):
                if confirmed_status:
                    server.update_offer(1, status="REJECTED", confirmed=True)
                    scores[0].exclusion_reason = ""
                else:
                    scores[0].exclusion_reason = "Podejrzana treść dokumentu"
                result = server.compare_offers("PRZ-001", criteria, scores, True)
                self.assertEqual(result["ranking"], [{"rank": 1, "offer_id": 2, "points": 100}])
                self.assertIsNone(result["offers"][0]["partial_points"])
        self.assertEqual(server.open_suppliers()["suppliers"][0]["active_tenders"], [])


if __name__ == "__main__":
    unittest.main()
