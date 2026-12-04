"""Verify status updates through the MCP entry points"""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from database.init_db import initialize
from src import database, server


class RecordUpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name).resolve() / "procurement.db"
        initialize(self.path)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO Tenders(tender_id,name) VALUES ('PRZ-001','Zakup')")
            conn.execute("INSERT INTO Suppliers(name) VALUES ('Dostawca')")
            conn.execute("INSERT INTO Offers(tender_id,supplier_id) VALUES ('PRZ-001', 1)")
        patcher = patch.object(database, "DB_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_confirmed_record_updates(self):
        pending = server.update_tender("PRZ-001", "CLOSED", "Zakończono ocenę.")
        self.assertEqual(pending, {"needs_confirmation": True})
        self.assertEqual(database.get_tender_details("PRZ-001")["status"], "OPEN")
        self.assertEqual(database.get_offer_details(1)["status"], "NEW")

        tender = server.update_tender("PRZ-001", "closed", "Zakończono ocenę.", confirmed=True)
        self.assertEqual(tender["status"], "CLOSED")
        self.assertEqual(server.list_active_tenders(), [])
        retry = server.update_tender("PRZ-001", note="Zakończono ocenę.", confirmed=True)
        self.assertFalse(retry["note_added"])
        server.update_tender("PRZ-001", note="Zweryfikowano dokumenty.", confirmed=True)
        notes = database.get_tender_details("PRZ-001")["notes"]
        self.assertRegex(notes, r"^\[\d{2}-\d{2}-\d{4}\] Zakończono ocenę\.")
        self.assertTrue(notes.endswith("Zweryfikowano dokumenty."))

        self.assertEqual(database.get_offer_details(1)["status"], "NEW")
        server.update_offer(1, "ACCEPTED", "Zaakceptowano dostawę.", confirmed=True)
        offer = database.get_offer_details(1)
        self.assertEqual(offer["status"], "ACCEPTED")
        self.assertTrue(offer["notes"].endswith("Zaakceptowano dostawę."))

        with self.assertRaises(ValueError):
            server.update_offer(1, "CLOSED", confirmed=True)
        self.assertIn("error", server.update_offer(999, "REJECTED", confirmed=True))


if __name__ == "__main__":
    unittest.main()
