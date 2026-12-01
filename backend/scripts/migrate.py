"""Create or update the database tables by running migrations/table.sql.

Run from the backend folder:   python -m scripts.migrate      (or: make migrate)
Safe to run every time the app starts.
"""
from pathlib import Path

from app.core.config import settings
from app.core.db import connect

TABLES = Path(__file__).parent.parent / "migrations" / "table.sql"


def main():
    # A new database gets an embedding column of the size set in EMBED_DIM.
    sql = TABLES.read_text().replace("VECTOR(768)", f"VECTOR({settings.embed_dim})")
    with connect(autocommit=True) as db:  # table.sql has its own BEGIN and COMMIT
        db.execute(sql)
    print("Database tables are up to date.")


if __name__ == "__main__":
    main()
