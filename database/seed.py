"""Load sample tenders, suppliers and offers for local testing"""

from contextlib import closing
import json
from pathlib import Path
import sqlite3

DB_PATH = Path(__file__).resolve().parent / "procurement.db"

DEMO_TENDERS = (
    (
        "PRZ-001",
        "Zakup 100 laptopów biznesowych",
        "Dostawa laptopów dla pracowników firmy.",
        {
            "quantity": 100,
            "minimum_ram_gb": 16,
            "minimum_storage_gb": 512,
            "minimum_warranty_months": 24,
            "maximum_delivery_days": 30,
        },
        {"price": 40, "technical_quality": 30, "warranty": 20, "delivery_time": 10},
    ),
    (
        "PRZ-002",
        "Zakup wyposażenia biurowego",
        "Zakup biurek i foteli biurowych.",
        {"desks": 50, "chairs": 100},
        {"price": 50, "quality": 30, "delivery_time": 20},
    ),
)

DEMO_SUPPLIERS = (
    (
        "TechPol",
        "kontakt@techpol.example",
        "+48 111 222 333",
        "https://techpol.example",
        "Laptopy, sprzęt IT",
        "Dostawca sprzętu biznesowego",
    ),
    (
        "CompMax",
        "oferty@compmax.example",
        "+48 222 333 444",
        "https://compmax.example",
        "Komputery, akcesoria",
        "Dystrybutor elektroniki",
    ),
    (
        "IT Solutions",
        "sales@itsolutions.example",
        "+48 333 444 555",
        "https://itsolutions.example",
        "Sprzęt IT, usługi serwisowe",
        "Dostawca rozwiązań IT",
    ),
)


def seed_database():
    with closing(sqlite3.connect(DB_PATH.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executemany(
            """
            INSERT OR IGNORE INTO Tenders
                (tender_id, name, description, status, requirements_json, criteria_json)
            VALUES (?, ?, ?, 'OPEN', ?, ?)
            """,
            (
                (tender_id, name, description, json.dumps(requirements, ensure_ascii=False),
                 json.dumps(criteria))
                for tender_id, name, description, requirements, criteria in DEMO_TENDERS
            ),
        )

        # Keep existing suppliers and offers when loading the sample data again
        for supplier in DEMO_SUPPLIERS:
            name = supplier[0]
            conn.execute(
                """
                INSERT INTO Suppliers (name, email, phone, website, product_categories, notes)
                SELECT ?, ?, ?, ?, ?, ?
                WHERE NOT EXISTS (SELECT 1 FROM Suppliers WHERE name = ?)
                """,
                (*supplier, name),
            )
            conn.execute(
                """
                INSERT INTO Offers (tender_id, supplier_id)
                SELECT 'PRZ-001', supplier_id
                FROM Suppliers
                WHERE name = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM Offers
                      WHERE tender_id = 'PRZ-001' AND supplier_id = Suppliers.supplier_id
                  )
                """,
                (name,),
            )

    print("Demo data inserted successfully.")


if __name__ == "__main__":
    seed_database()
