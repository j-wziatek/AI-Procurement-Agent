"""Verify the MCP Apps panel wiring and the scoring check used by the form"""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from database.init_db import initialize
from src import database, pdf_reader, server


class PanelTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.db = self.root / "procurement.db"
        (self.root / "PDF_in").mkdir()
        # Keep test records outside the working project
        for module, attribute, value in (
            (database, "BASE_DIR", self.root),
            (database, "DB_PATH", self.db),
            (pdf_reader, "PDF_IN_DIR", self.root / "PDF_in"),
        ):
            patcher = patch.object(module, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        initialize(self.db)

    def test_panel_tools_point_to_html_resource(self):
        tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
        for name in ("open_panel", "start_new_tender"):
            self.assertEqual(tools[name].meta["ui"]["resourceUri"], server.PANEL_URI)
        resources = asyncio.run(server.mcp.list_resources())
        panel = next(item for item in resources if str(item.uri) == server.PANEL_URI)
        self.assertEqual(panel.mimeType, "text/html;profile=mcp-app")
        html = server.panel_html()
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("ui/initialize", html)
        self.assertNotIn("<script src=", html)

    def test_views_and_fallback_instructions(self):
        self.assertEqual(server.open_panel()["summary"]["tender_count"], 0)
        start = server.start_new_tender()
        self.assertEqual(start["view"], "new_tender")
        self.assertIn("create_tender", start["instructions"])

    def test_instructions_open_panel_first(self):
        instructions = server.mcp.instructions
        self.assertTrue(instructions.startswith(server.UI_WORKFLOW))
        for tool in ("start_new_tender", "open_panel", "open_tender"):
            self.assertIn(tool, server.UI_WORKFLOW)
        # The fallback must not send Claude back to the panel tool
        self.assertNotIn("start_new_tender", server.start_new_tender()["instructions"])

    def test_form_payload_is_saved_and_comparable(self):
        scoring = [
            {"key": "Cena", "weight": 60, "method": "lowest_price_ratio",
             "comparison_basis": "Cena netto PLN za całość"},
            {"key": "Gwarancja", "weight": 40, "method": "manual", "rule": "24 mies. = 50 pkt"},
        ]
        result = server.create_tender(
            "Monitory", "Opis", {"Ilość sztuk": 50}, {"scoring": scoring}, confirmed=True
        )
        self.assertEqual(result["tender_id"], "PRZ-001")
        comparison = server.compare_offers("PRZ-001")
        self.assertEqual(comparison["criteria_source"], "tender")
        self.assertEqual(comparison["total_weight"], 100.0)

    def test_open_and_edit_tender(self):
        scoring = [{"key": "Cena", "weight": 100, "method": "lowest_price_ratio", "comparison_basis": "netto PLN"}]
        server.create_tender("Monitory", "Opis", {"50": 1500}, {"scoring": scoring}, confirmed=True)
        opened = server.open_tender("PRZ-001")
        self.assertEqual((opened["view"], opened["offer_count"]), ("tender", 0))
        self.assertIn("error", server.open_tender("PRZ-999"))

        changed = {"Ilość sztuk": 50, "Maks. cena netto za sztukę (PLN)": 1500}
        self.assertEqual(server.edit_tender("PRZ-001", "Monitory 27", "Opis", changed, {"scoring": scoring}),
                         {"needs_confirmation": True})
        server.edit_tender("PRZ-001", "Monitory 27", "Opis", changed, {"scoring": scoring},
                           "2026-12-01", "2026-12-31", confirmed=True)
        tender = database.get_tender_details("PRZ-001")
        self.assertEqual((tender["name"], tender["requirements"], tender["closes_on"]),
                         ("Monitory 27", changed, "2026-12-31"))
        self.assertIn("Zmieniono definicję przetargu.", tender["notes"])

        with self.assertRaisesRegex(ValueError, "przekracza"):
            bad = [dict(scoring[0], weight=60), {"key": "B", "weight": 60, "method": "manual", "rule": "r"}]
            server.edit_tender("PRZ-001", "X", "Opis", changed, {"scoring": bad}, confirmed=True)
        server.update_tender("PRZ-001", status="CLOSED", confirmed=True)
        with self.assertRaisesRegex(ValueError, "CLOSED"):
            server.edit_tender("PRZ-001", "X", "Opis", changed, {"scoring": scoring}, confirmed=True)
        self.assertEqual(database.get_tender_details("PRZ-001")["name"], "Monitory 27")

    def test_scoring_table_is_rejected_before_saving(self):
        cases = {
            "unikalną": [{"key": "Cena", "weight": 50, "method": "manual", "rule": "r"},
                         {"key": "Cena", "weight": 50, "method": "manual", "rule": "r"}],
            "przekracza": [{"key": "A", "weight": 70, "method": "manual", "rule": "r"},
                           {"key": "B", "weight": 40, "method": "manual", "rule": "r"}],
            "skali": [{"key": "A", "weight": 100, "method": "manual"}],
            "podstawy": [{"key": "Cena", "weight": 100, "method": "lowest_price_ratio"}],
        }
        for message, scoring in cases.items():
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                server.create_tender("N", "O", {"szt": 1}, {"scoring": scoring}, confirmed=True)
        self.assertEqual(database.list_all_tenders(), [])


if __name__ == "__main__":
    unittest.main()
