"""Read and identify PDF files from the inbox"""

import hashlib
from pathlib import Path
import re

import pymupdf

BASE_DIR = Path(__file__).resolve().parent.parent
PDF_IN_DIR = BASE_DIR / "PDF_in"


def incoming_path(filename):
    if not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+\.pdf', filename, re.IGNORECASE):
        raise ValueError("Podaj samą nazwę pliku PDF z katalogu PDF_in.")
    path = PDF_IN_DIR / filename
    if PDF_IN_DIR.resolve() != PDF_IN_DIR or path.is_symlink() or path.resolve().parent != PDF_IN_DIR:
        raise ValueError("Ścieżka w PDF_in zawiera przekierowanie.")
    return path


def file_digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def list_incoming_pdfs():
    PDF_IN_DIR.mkdir(parents=True, exist_ok=True)
    return [
        {"filename": file.name, "size_kb": round(file.stat().st_size / 1024, 2)}
        for file in sorted(PDF_IN_DIR.iterdir(), key=lambda path: path.name.lower())
        if file.suffix.lower() == ".pdf" and file.is_file() and not file.is_symlink()
    ]


def open_pdf(path):
    document = pymupdf.open(path, filetype="pdf")
    if not document.is_pdf or document.needs_pass or not len(document):
        document.close()
        raise ValueError("Wymagany jest PDF z co najmniej jedną stroną, bez hasła.")
    return document


def read_pdf(path, expected_digest=None):
    digest = file_digest(path)
    if expected_digest is not None and digest != expected_digest:
        raise ValueError("Dokument zmienił się od importu.")
    with open_pdf(path) as document:
        pages = [
            {"page": number, "text": page.get_text("text")}
            for number, page in enumerate(document, start=1)
        ]
    if file_digest(path) != digest:
        raise ValueError("Plik zmienił się podczas odczytu. Spróbuj ponownie.")
    return {
        "filename": path.name,
        "page_count": len(pages),
        "pages": pages,
        "sha256": digest,
    }


def read_incoming_pdf(filename):
    try:
        return read_pdf(incoming_path(filename))
    except (ValueError, OSError, RuntimeError) as exc:
        return {"error": f"Nie można odczytać PDF: {exc}"}
