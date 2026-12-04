"""File confirmed offer documents and record their location"""

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile

if __package__:
    from . import database, pdf_reader
else:
    import database
    import pdf_reader


def publish_pdf(source, destination, digest):
    if destination.is_symlink() or destination.resolve().parent != destination.parent:
        raise ValueError("Ścieżka docelowa zawiera przekierowanie.")
    if destination.exists():
        if not destination.is_file() or pdf_reader.file_digest(destination) != digest:
            raise ValueError(f"W katalogu przetargu jest już inny plik {destination.name}.")
        return False

    # Stage a verified copy before publishing it without overwriting
    temp = None
    try:
        with source.open("rb") as original:
            with NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False) as copy:
                temp = Path(copy.name)
                shutil.copyfileobj(original, copy)
                copy.flush()
                os.fsync(copy.fileno())
        if pdf_reader.file_digest(temp) != digest:
            raise ValueError("Plik zmienił się od podglądu. Odczytaj go ponownie.")
        with pdf_reader.open_pdf(temp):
            pass
        if os.name == "nt":
            temp.rename(destination)
        else:
            os.link(temp, destination)
        return True
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def save_offer(conn, tender_id, supplier_id, current, fields, currency, extra):
    existing = json.loads(current["extra_json"] or "{}") if current else {}
    if current and not isinstance(existing, dict):
        raise ValueError("Dodatkowe dane tej oferty wymagają ręcznego sprawdzenia.")
    previous_currency = existing.get("currency", current["currency"] if current else None)
    if currency is not None and previous_currency is not None and currency != previous_currency:
        raise ValueError("Oferta ma już inną zapisaną walutę.")

    # Keep free-form currency with the offer metadata until the schema is revised
    metadata = {**(extra or {})}
    if currency is not None:
        if "currency" in metadata and metadata["currency"] != currency:
            raise ValueError("Podano dwie różne wartości waluty.")
        metadata["currency"] = currency
    if previous_currency is not None and metadata.get("currency", previous_currency) != previous_currency:
        raise ValueError("Oferta ma już inną zapisaną walutę.")
    for key, value in metadata.items():
        if key in existing and existing[key] != value:
            raise ValueError(f"Oferta ma już inną wartość pola {key}.")
    fields["extra_json"] = (
        json.dumps({**existing, **metadata}, ensure_ascii=False, allow_nan=False)
        if metadata else None
    )

    if current:
        offer_id = current["offer_id"]
        for key in ("amount_minor", "delivery_days", "warranty_months"):
            if fields[key] is not None and current[key] not in (None, fields[key]):
                raise ValueError(f"Oferta ma już inną wartość pola {key}.")
    else:
        offer_id = conn.execute(
            "INSERT INTO Offers(tender_id, supplier_id, submitted_at) VALUES (?, ?, ?)",
            (tender_id, supplier_id, datetime.now(timezone.utc).isoformat()),
        ).lastrowid

    conn.execute(
        """
        UPDATE Offers SET amount_minor = COALESCE(amount_minor, :amount_minor),
            delivery_days = COALESCE(delivery_days, :delivery_days),
            warranty_months = COALESCE(warranty_months, :warranty_months),
            extra_json = COALESCE(:extra_json, extra_json)
        WHERE offer_id = :offer_id
        """,
        {**fields, "offer_id": offer_id},
    )
    return offer_id


def import_pdf(
    filename, reviewed_sha256, tender_id, supplier_id, offer_id=None,
    amount_minor=None, currency=None, delivery_days=None, warranty_months=None,
    extra=None,
):
    fields = {
        "amount_minor": amount_minor,
        "delivery_days": delivery_days,
        "warranty_months": warranty_months,
    }
    for value in fields.values():
        if value is not None and not 0 <= value <= 2**63 - 1:
            raise ValueError("Kwota, termin dostawy i gwarancja muszą być nieujemne.")

    source = pdf_reader.incoming_path(filename)
    folder = database.tender_folder(tender_id)
    previous = None
    published = False
    with closing(database.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")

        # Keep the name as it appears on disk, including letter case
        if source.is_file():
            source = source.resolve(strict=True)
            if pdf_reader.file_digest(source) != reviewed_sha256:
                raise ValueError("Plik zmienił się od podglądu. Odczytaj go ponownie.")
        destination = folder / source.name
        relative = destination.relative_to(database.BASE_DIR).as_posix()
        duplicate = conn.execute(
            """
            SELECT d.document_id, d.offer_id, o.tender_id, o.supplier_id, d.file_path
            FROM OfferDocuments d JOIN Offers o USING (offer_id) WHERE d.sha256 = ?
            """,
            (reviewed_sha256,),
        ).fetchone()

        if duplicate:
            if (
                duplicate["tender_id"] != tender_id
                or duplicate["supplier_id"] != supplier_id
                or (offer_id is not None and duplicate["offer_id"] != offer_id)
            ):
                raise ValueError(f"Ten PDF jest już przypisany do oferty {duplicate['offer_id']}.")
            document_id = duplicate["document_id"]
            offer_id = duplicate["offer_id"]
            registered = database.BASE_DIR / duplicate["file_path"]
            if registered != destination:
                legacy = folder / f"{reviewed_sha256}.pdf"
                if registered != legacy or not source.is_file():
                    raise ValueError(f"Ten PDF jest już zapisany jako {registered.name}.")
                if registered.is_symlink() or not registered.is_file():
                    raise ValueError("Brakuje poprzednio zapisanego pliku PDF.")
                if pdf_reader.file_digest(registered) != reviewed_sha256:
                    raise ValueError("Poprzednio zapisany plik PDF został zmieniony.")
                previous = registered
                conn.execute(
                    "UPDATE OfferDocuments SET file_path = ? WHERE document_id = ?",
                    (relative, document_id),
                )
        else:
            if not source.is_file():
                raise ValueError(f"Brakuje pliku w PDF_in: {filename}.")
            candidates = conn.execute(
                "SELECT * FROM Offers WHERE tender_id = ? AND supplier_id = ? ORDER BY offer_id",
                (tender_id, supplier_id),
            ).fetchall()
            by_id = {row["offer_id"]: row for row in candidates}
            if offer_id is not None and offer_id not in by_id:
                raise ValueError("Wybrana oferta nie należy do tej pary przetarg–dostawca.")
            if offer_id is None and len(candidates) > 1:
                return {"needs_offer_id": True, "candidate_offer_ids": list(by_id)}

            current = by_id.get(offer_id) if offer_id is not None else next(iter(candidates), None)
            offer_id = save_offer(conn, tender_id, supplier_id, current, fields, currency, extra)
            document_id = conn.execute(
                """
                INSERT INTO OfferDocuments(offer_id, file_path, document_type, sha256)
                VALUES (?, ?, 'OFFER_PDF', ?)
                """,
                (offer_id, relative, reviewed_sha256),
            ).lastrowid

        # A file is safe to remove from the inbox only after SQLite commits
        folder.mkdir(parents=True, exist_ok=True)
        try:
            if not source.is_file() and not destination.is_file():
                raise ValueError("Zarejestrowany PDF jest niedostępny.")
            published = publish_pdf(source, destination, reviewed_sha256)
            conn.commit()
        except Exception:
            if published:
                destination.unlink(missing_ok=True)
            raise

        cleanup_pending = []
        for path in (source, previous):
            if path is None or not path.exists():
                continue
            try:
                if path.is_symlink() or pdf_reader.file_digest(path) != reviewed_sha256:
                    cleanup_pending.append(path.name)
                else:
                    path.unlink()
            except OSError:
                cleanup_pending.append(path.name)

    return {
        "document_id": document_id,
        "offer_id": offer_id,
        "file_path": relative,
        "already_imported": duplicate is not None,
        "cleanup_pending": cleanup_pending,
    }
