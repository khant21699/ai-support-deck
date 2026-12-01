"""The database connection. The app writes plain SQL with psycopg: no models, no ORM.

How to read the SQL calls:
    db.execute("SELECT * FROM users WHERE id = %s", [user_id]).fetchone()   -> one row as a dict, or None
    db.execute("SELECT * FROM users").fetchall()                            -> a list of dicts
Always pass values separately (the %s parts). Never put them into the SQL text yourself:
that is what protects against SQL injection.
"""
import psycopg
from psycopg.rows import dict_row

from app.core.config import settings


def connect(**options):
    # Older .env files say "postgresql+psycopg://". psycopg itself only knows "postgresql://".
    url = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
    return psycopg.connect(url, row_factory=dict_row, **options)


def get_db():
    """One connection per request. Nothing is saved until the code calls db.commit()."""
    with connect() as db:
        yield db
