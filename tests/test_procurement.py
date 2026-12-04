"""Verify database initialization, tender creation and PDF import"""

import hashlib
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pymupdf

from database.init_db import initialize
from src import database, offer_import, pdf_reader


class ProcurementTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.db = self.root / "procurement.db"
        self.inbox = self.root / "PDF_in"
        self.inbox.mkdir()
        # Keep test records and PDFs outside the working project
        for module, attribute, value in (
            (database, "BASE_DIR", self.root),
            (database, "DB_PATH", self.db),
            (pdf_reader, "PDF_IN_DIR", self.inbox),
        ):
            patcher = patch.object(module, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_initialization_is_repeatable_and_keeps_records(self):
        initialize(self.db)
        with closing(database.get_connection()) as conn, conn:
            conn.execute("INSERT INTO Tenders(tender_id,name) VALUES ('PRZ-010','Zakup')")
        initialize(self.db)
        self.assertEqual(database.get_tender_details("PRZ-010")["name"], "Zakup")
        self.assertEqual(list(self.root.glob("*.db")), [self.db])

    def test_create_and_list_active(self):
        initialize(self.db)
        with self.assertRaises(ValueError):
            database.create_tender("N", "O", {}, {"cena": 100})
        with self.assertRaises(ValueError):
            database.create_tender("N", "O", {"szt": 2}, {"cena": 100}, "2027-01-02", "2027-01-01")
        (self.root / "tenders" / "PRZ-001").mkdir(parents=True)
        a = database.create_tender("N", "O", {"szt": 2}, {"cena": 100})
        database.create_tender("Przyszły", "O", {"szt": 2}, {"cena": 100}, "2999-01-01")
        self.assertEqual(a["tender_id"], "PRZ-002")
        self.assertTrue((self.root / a["folder"]).is_dir())
        self.assertEqual([row["tender_id"] for row in database.list_all_tenders(True)], ["PRZ-002"])

    def test_create_supplier_requires_confirmation_and_prevents_duplicates(self):
        from src.server import create_supplier

        initialize(self.db)
        pending = create_supplier("Żółć S.A.", email="oferty@example.com")
        self.assertEqual(pending, {"needs_confirmation": True})
        self.assertEqual(database.list_suppliers(), [])

        with self.assertRaises(ValueError):
            create_supplier("  ", confirmed=True)
        created = create_supplier(
            "  Żółć   S.A.  ",
            email=" oferty@example.com ",
            confirmed=True,
        )
        self.assertTrue(created["created"])
        self.assertEqual(created["email"], "oferty@example.com")
        self.assertIsNone(created["phone"])

        duplicate = create_supplier("żÓŁĆ s.a.", confirmed=True)
        self.assertFalse(duplicate["created"])
        self.assertEqual(duplicate["existing_suppliers"][0]["supplier_id"], created["supplier_id"])
        self.assertEqual(len(database.list_suppliers()), 1)

    def import_setup(self):
        initialize(self.db)
        database.create_tender("N", "O", {"szt": 2}, {"cena": 100})
        database.create_supplier("A")
        database.create_supplier("B")
        with pymupdf.open() as document:
            document.new_page().insert_text((50, 50), "Oferta testowa")
            document.save(self.inbox / "a.pdf")
        return pdf_reader.read_incoming_pdf("a.pdf")["sha256"]

    def test_import_idempotence_and_conflict(self):
        digest = self.import_setup()
        with self.assertRaises(ValueError):
            offer_import.import_pdf("a.pdf", "stary", "PRZ-001", 1)
        result = offer_import.import_pdf("a.pdf", digest, "PRZ-001", 1, amount_minor=123, currency="złote polskie")
        destination = self.root / result["file_path"]
        self.assertEqual(hashlib.sha256(destination.read_bytes()).hexdigest(), digest)
        self.assertEqual(destination.name, "a.pdf")
        self.assertEqual(list(self.inbox.iterdir()), [])
        self.assertTrue(offer_import.import_pdf("a.pdf", digest, "PRZ-001", 1)["already_imported"])
        with self.assertRaises(ValueError):
            offer_import.import_pdf("a.pdf", digest, "PRZ-001", 2)
        offer = database.get_tender_offers("PRZ-001")[0]
        self.assertEqual(offer["amount_minor"], 123)
        self.assertEqual(offer["currency"], "złote polskie")

    def test_ambiguity_requires_offer_and_io_failure_rolls_back(self):
        digest = self.import_setup()
        with closing(database.get_connection()) as conn, conn:
            conn.execute("INSERT INTO Offers(tender_id,supplier_id) VALUES ('PRZ-001',1), ('PRZ-001',1)")
        result = offer_import.import_pdf("a.pdf", digest, "PRZ-001", 1)
        self.assertEqual(result["candidate_offer_ids"], [1, 2])
        with patch.object(offer_import, "NamedTemporaryFile", side_effect=OSError("test")):
            with self.assertRaises(OSError):
                offer_import.import_pdf("a.pdf", digest, "PRZ-001", 2)
        with closing(database.get_connection()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM Offers").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM OfferDocuments").fetchone()[0], 0)
        self.assertEqual(list((self.root / "tenders" / "PRZ-001").iterdir()), [])
        self.assertEqual(offer_import.import_pdf("a.pdf", digest, "PRZ-001", 1, offer_id=2)["offer_id"], 2)


    def test_get_offer_returns_terms_and_only_its_documents(self):
        from src.server import get_offer, read_offer_document

        digest = self.import_setup()
        result = offer_import.import_pdf(
            "a.pdf", digest, "PRZ-001", 1, amount_minor=123, currency="zł",
        )
        with closing(database.get_connection()) as conn, conn:
            other_offer_id = conn.execute(
                "INSERT INTO Offers(tender_id, supplier_id) VALUES ('PRZ-001', 2)"
            ).lastrowid
            conn.execute(
                "INSERT INTO OfferDocuments(offer_id, file_path) VALUES (?, ?)",
                (other_offer_id, "other.pdf"),
            )

        offer = get_offer(result["offer_id"])
        self.assertEqual(offer["supplier_name"], "A")
        self.assertEqual(offer["amount_minor"], 123)
        self.assertEqual(offer["currency"], "zł")
        self.assertEqual(
            [document["file_path"] for document in offer["documents"]],
            [result["file_path"]],
        )
        document = read_offer_document(offer["documents"][0]["document_id"])
        self.assertIn("Oferta testowa", document["pages"][0]["text"])
        self.assertIn("error", get_offer(999))


    def test_existing_named_file_is_never_overwritten(self):
        digest = self.import_setup()
        destination = self.root / "tenders" / "PRZ-001" / "a.pdf"
        destination.write_bytes(b"existing file")
        with self.assertRaisesRegex(ValueError, "jest już inny plik"):
            offer_import.import_pdf("a.pdf", digest, "PRZ-001", 1)
        self.assertEqual(destination.read_bytes(), b"existing file")
        self.assertTrue((self.inbox / "a.pdf").exists())
        self.assertEqual(database.get_tender_offers("PRZ-001"), [])

    def test_legacy_import_renames_file_and_updates_same_record(self):
        digest = self.import_setup()
        original = self.inbox / "a.pdf"
        folder = self.root / "tenders" / "PRZ-001"
        legacy = folder / f"{digest}.pdf"
        legacy.write_bytes(original.read_bytes())
        with closing(database.get_connection()) as conn, conn:
            conn.execute("INSERT INTO Offers(tender_id,supplier_id) VALUES ('PRZ-001',1)")
            conn.execute(
                "INSERT INTO OfferDocuments(offer_id,file_path,sha256) VALUES (1,?,?)",
                (legacy.relative_to(self.root).as_posix(), digest),
            )
        result = offer_import.import_pdf("a.pdf", digest, "PRZ-001", 1)
        self.assertEqual(result["document_id"], 1)
        self.assertEqual(result["file_path"], "tenders/PRZ-001/a.pdf")
        self.assertEqual(list(folder.iterdir()), [folder / "a.pdf"])
        self.assertEqual(list(self.inbox.iterdir()), [])
        with closing(database.get_connection()) as conn:
            rows = conn.execute("SELECT file_path FROM OfferDocuments").fetchall()
        self.assertEqual([row["file_path"] for row in rows], [result["file_path"]])


if __name__ == "__main__":
    unittest.main()
