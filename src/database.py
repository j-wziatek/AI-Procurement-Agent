"""Read procurement records and register new tenders"""

from contextlib import closing
from datetime import date
import json
import re
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "database" / "procurement.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH.as_uri() + "?mode=rw", uri=True, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if conn.execute("PRAGMA user_version").fetchone()[0] != 3:
            raise ValueError("Uruchom najpierw python database/init_db.py.")
        return conn
    except Exception:
        conn.close()
        raise


ACTIVE_TENDER_FILTER = """
    status = 'OPEN'
    AND (opens_on IS NULL OR opens_on <= ?)
    AND (closes_on IS NULL OR closes_on >= ?)
"""


def list_all_tenders(active_only=False):
    query = "SELECT tender_id, name, description, status, opens_on, closes_on FROM Tenders"
    params = ()
    if active_only:
        today = date.today().isoformat()
        query += " WHERE " + ACTIVE_TENDER_FILTER
        params = (today, today)
    with closing(get_connection()) as conn:
        return [dict(row) for row in conn.execute(query + " ORDER BY tender_id", params)]


TENDER_STATUSES = ("OPEN", "IN_REVIEW", "CLOSED", "CANCELLED")
OFFER_STATUSES = ("NEW", "IN_REVIEW", "SHORTLISTED", "ACCEPTED", "REJECTED", "WITHDRAWN")


def append_dated_note(existing, note):
    entry = f"[{date.today():%d-%m-%Y}] {note}"
    if not existing:
        return entry
    if existing == entry or existing.endswith("\n\n" + entry):
        return existing
    return existing + "\n\n" + entry


def record_update(table, id_column, record_id, statuses, status, note):
    # Table and column names come from the two fixed entry points below
    status = status.strip().upper() if status is not None else None
    note = note.strip() if note is not None else None
    if status is not None and status not in statuses:
        raise ValueError(f"Nieznany status. Dozwolone wartości: {', '.join(statuses)}.")
    if note == "":
        raise ValueError("Notatka nie może być pusta.")
    if status is None and note is None:
        raise ValueError("Podaj status lub treść notatki.")

    # Lock the record while reading and appending to its notes
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            f"SELECT status, notes FROM {table} WHERE {id_column} = ?", (record_id,)
        ).fetchone()
        if row is None:
            return {"error": f"Nie znaleziono rekordu {id_column}={record_id}."}

        current_notes = row["notes"]
        new_status = status if status is not None else row["status"]
        if note is not None:
            current_notes = append_dated_note(current_notes, note)

        conn.execute(
            f"UPDATE {table} SET status = ?, notes = ? WHERE {id_column} = ?",
            (new_status, current_notes, record_id),
        )
        return {
            id_column: record_id,
            "previous_status": row["status"],
            "status": new_status,
            "notes": current_notes,
            "note_added": current_notes != row["notes"],
        }


def update_tender(tender_id, status=None, note=None):
    return record_update("Tenders", "tender_id", tender_id, TENDER_STATUSES, status, note)


def update_offer(offer_id, status=None, note=None):
    return record_update("Offers", "offer_id", offer_id, OFFER_STATUSES, status, note)


def get_tender_details(tender_id):
    with closing(get_connection()) as conn:
        row = conn.execute("SELECT * FROM Tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    if row is None:
        return {"error": f"Tender {tender_id} not found"}
    result = dict(row)
    result["requirements"] = json.loads(result.pop("requirements_json") or "{}")
    result["criteria"] = json.loads(result.pop("criteria_json") or "{}")
    return result


OFFER_QUERY = """
    SELECT o.*, s.name AS supplier_name, s.email, s.website
    FROM Offers o JOIN Suppliers s USING (supplier_id)
"""


def offer_data(row):
    result = dict(row)
    result["extra"] = json.loads(result.pop("extra_json") or "{}")
    if result["currency"] is None and isinstance(result["extra"], dict):
        result["currency"] = result["extra"].get("currency")
    return result


def get_tender_offers(tender_id):
    with closing(get_connection()) as conn:
        rows = conn.execute(
            OFFER_QUERY + " WHERE o.tender_id = ? ORDER BY o.offer_id",
            (tender_id,),
        )
        return [offer_data(row) for row in rows]


def get_offer_details(offer_id):
    with closing(get_connection()) as conn, conn:
        # Read the offer and its documents from the same snapshot
        conn.execute("BEGIN")
        offer = conn.execute(OFFER_QUERY + " WHERE o.offer_id = ?", (offer_id,)).fetchone()
        if offer is None:
            return {"error": f"Nie znaleziono oferty o identyfikatorze {offer_id}."}

        documents = conn.execute(
            """
            SELECT document_id, file_path, document_type, uploaded_at
            FROM OfferDocuments
            WHERE offer_id = ?
            ORDER BY document_id
            """,
            (offer_id,),
        )
        return {**offer_data(offer), "documents": [dict(row) for row in documents]}


def get_offer_document(document_id):
    with closing(get_connection()) as conn:
        row = conn.execute(
            """
            SELECT d.file_path, d.sha256, o.tender_id
            FROM OfferDocuments d JOIN Offers o USING (offer_id)
            WHERE d.document_id = ?
            """,
            (document_id,),
        ).fetchone()
    return dict(row) if row else None


def get_supplier_details(supplier_id):
    with closing(get_connection()) as conn:
        row = conn.execute("SELECT * FROM Suppliers WHERE supplier_id = ?", (supplier_id,)).fetchone()
    return dict(row) if row else {"error": f"Supplier {supplier_id} not found"}


def list_suppliers(include_details=False):
    with closing(get_connection()) as conn, conn:
        if not include_details:
            return [dict(row) for row in conn.execute(
                "SELECT supplier_id, name, email FROM Suppliers ORDER BY name, supplier_id"
            )]

        conn.execute("BEGIN")
        suppliers = {
            row["supplier_id"]: {**dict(row), "active_tenders": []}
            for row in conn.execute(
                """
                SELECT supplier_id, name, contact_name, email, phone, notes
                FROM Suppliers ORDER BY name, supplier_id
                """
            )
        }
        today = date.today().isoformat()
        participations = conn.execute(
            f"""
            SELECT DISTINCT o.supplier_id, t.tender_id, t.name
            FROM Offers o JOIN (
                SELECT tender_id, name FROM Tenders WHERE {ACTIVE_TENDER_FILTER}
            ) t ON t.tender_id = o.tender_id
            WHERE o.status NOT IN ('REJECTED', 'WITHDRAWN')
            ORDER BY t.tender_id
            """,
            (today, today),
        )
        for row in participations:
            suppliers[row["supplier_id"]]["active_tenders"].append(
                {"tender_id": row["tender_id"], "name": row["name"]}
            )
        return list(suppliers.values())


def update_supplier(supplier_id, note=None, contact_name=None):
    note = note.strip() if note is not None else None
    contact_name = contact_name.strip() if contact_name is not None else None
    if note == "" or contact_name == "":
        raise ValueError("Notatka i nazwa osoby kontaktowej nie mogą być puste.")
    if note is None and contact_name is None:
        raise ValueError("Podaj notatkę lub osobę kontaktową.")

    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT notes, contact_name FROM Suppliers WHERE supplier_id = ?", (supplier_id,)
        ).fetchone()
        if row is None:
            return {"error": f"Nie znaleziono dostawcy {supplier_id}."}
        notes = append_dated_note(row["notes"], note) if note is not None else row["notes"]
        contact = contact_name if contact_name is not None else row["contact_name"]
        conn.execute(
            "UPDATE Suppliers SET notes = ?, contact_name = ? WHERE supplier_id = ?",
            (notes, contact, supplier_id),
        )
        return {"supplier_id": supplier_id, "notes": notes, "contact_name": contact,
                "note_added": notes != row["notes"]}


def create_supplier(
    name,
    email=None,
    phone=None,
    website=None,
    product_categories=None,
    notes=None,
    contact_name=None,
):
    name = " ".join(name.split())
    if not name:
        raise ValueError("Podaj nazwę dostawcy.")

    fields = {
        "name": name,
        "email": email,
        "phone": phone,
        "website": website,
        "product_categories": product_categories,
        "notes": notes,
        "contact_name": contact_name,
    }
    fields = {
        field: (value.strip() or None) if value is not None else None
        for field, value in fields.items()
    }

    # Check for duplicate suppliers under the same lock as the insert
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        suppliers = conn.execute(
            "SELECT supplier_id, name, email FROM Suppliers ORDER BY supplier_id"
        )
        normalized_name = name.casefold()
        matches = [
            dict(row)
            for row in suppliers
            if " ".join(row["name"].split()).casefold() == normalized_name
        ]
        if matches:
            return {"created": False, "existing_suppliers": matches}

        supplier_id = conn.execute(
            """
            INSERT INTO Suppliers (name, email, phone, website, product_categories, notes, contact_name)
            VALUES (:name, :email, :phone, :website, :product_categories, :notes, :contact_name)
            """,
            fields,
        ).lastrowid

    return {"created": True, "supplier_id": supplier_id, **fields}


def tender_folder(tender_id):
    if not re.fullmatch(r"PRZ-[0-9]+", tender_id):
        raise ValueError("Oczekiwany identyfikator w formacie PRZ-001.")
    root = BASE_DIR / "tenders"
    folder = root / tender_id
    if root.resolve() != root or folder.resolve() != folder:
        raise ValueError("Katalog przetargu zawiera przekierowanie.")
    return folder


def validate_definition(name, description, requirements, criteria, opens_on, closes_on):
    if not name.strip() or not description.strip() or not requirements or not criteria:
        raise ValueError("Podaj nazwę, opis, wymagania i kryteria.")
    for value in (opens_on, closes_on):
        if value is not None and date.fromisoformat(value).isoformat() != value:
            raise ValueError("Podaj datę w formacie RRRR-MM-DD.")
    if opens_on and closes_on and opens_on > closes_on:
        raise ValueError("Data zamknięcia nie może poprzedzać daty otwarcia.")


EDITABLE_STATUSES = ("OPEN", "IN_REVIEW")


def edit_tender(tender_id, name, description, requirements, criteria, opens_on=None, closes_on=None):
    validate_definition(name, description, requirements, criteria, opens_on, closes_on)
    with closing(get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status, notes FROM Tenders WHERE tender_id = ?", (tender_id,)
        ).fetchone()
        if row is None:
            return {"error": f"Nie znaleziono przetargu {tender_id}."}
        if row["status"] not in EDITABLE_STATUSES:
            raise ValueError(f"Przetarg ma status {row['status']}. Edytować można tylko OPEN i IN_REVIEW.")

        # Leave a dated trace of the change in the tender notes
        entry = f"[{date.today():%d-%m-%Y}] Zmieniono definicję przetargu."
        notes = f"{row['notes']}\n\n{entry}" if row["notes"] else entry
        conn.execute(
            """
            UPDATE Tenders SET name = ?, description = ?, requirements_json = ?,
                criteria_json = ?, opens_on = ?, closes_on = ?, notes = ?
            WHERE tender_id = ?
            """,
            (
                name.strip(),
                description.strip(),
                json.dumps(requirements, ensure_ascii=False, allow_nan=False),
                json.dumps(criteria, ensure_ascii=False, allow_nan=False),
                opens_on,
                closes_on,
                notes,
                tender_id,
            ),
        )
    return {"tender_id": tender_id, "updated": True}


def create_tender(name, description, requirements, criteria, opens_on=None, closes_on=None):
    validate_definition(name, description, requirements, criteria, opens_on, closes_on)
    created_folder = None
    try:
        with closing(get_connection()) as conn, conn:
            # Lock writes while selecting the next tender ID
            conn.execute("BEGIN IMMEDIATE")
            existing = (row[0] for row in conn.execute("SELECT tender_id FROM Tenders"))
            numbers = (int(value.removeprefix("PRZ-")) for value in existing if re.fullmatch(r"PRZ-[0-9]+", value))
            number = max(numbers, default=0) + 1
            while True:
                tender_id = f"PRZ-{number:03d}"
                folder = tender_folder(tender_id)
                try:
                    folder.mkdir(parents=True)
                except FileExistsError:
                    number += 1
                else:
                    created_folder = folder
                    break
            conn.execute(
                """
                INSERT INTO Tenders (
                    tender_id, name, description, status, requirements_json,
                    criteria_json, opens_on, closes_on
                )
                VALUES (?, ?, ?, 'OPEN', ?, ?, ?, ?)
                """,
                (
                    tender_id,
                    name.strip(),
                    description.strip(),
                    json.dumps(requirements, ensure_ascii=False, allow_nan=False),
                    json.dumps(criteria, ensure_ascii=False, allow_nan=False),
                    opens_on,
                    closes_on,
                ),
            )
    except Exception:
        # Remove the new empty folder if SQLite rolls back
        if created_folder is not None:
            try:
                created_folder.rmdir()
            except OSError:
                pass
        raise
    return {"tender_id": tender_id, "folder": folder.relative_to(BASE_DIR).as_posix()}
