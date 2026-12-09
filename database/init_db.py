"""Initialize the SQLite database from the current schema"""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

DB_PATH = Path(__file__).resolve().with_name("procurement.db")
SCHEMA_PATH = DB_PATH.with_name("schema.sql")
SCHEMA_VERSION = 3


def initialize(path=DB_PATH):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 2:
            conn.execute("ALTER TABLE Suppliers ADD COLUMN contact_name TEXT")
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            existing = conn.execute(
                "SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
            ).fetchone()
            if version != 0 or existing:
                raise ValueError("Użyj pustej bazy albo istniejącej bazy w wersji 2 lub 3.")

            # Execute the schema inside the transaction already holding the write lock
            statement = ""
            for line in SCHEMA_PATH.read_text(encoding="utf-8").splitlines(True):
                statement += line
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ""
            if statement.strip():
                raise ValueError("Niekompletny SQL w schema.sql.")
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite quick_check wykrył uszkodzenie bazy.")
        errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if errors:
            raise ValueError(f"Niespójne klucze obce: {errors[:10]}")


def main():
    parser = argparse.ArgumentParser(description="Tworzy pustą bazę projektu.")
    parser.add_argument("--db", type=Path, default=DB_PATH)
    args = parser.parse_args()
    initialize(args.db)
    print(f"Schemat v{SCHEMA_VERSION}: {args.db.resolve()}")


if __name__ == "__main__":
    main()
