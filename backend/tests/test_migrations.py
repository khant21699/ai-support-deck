import re

from app.core.db import connect
from scripts import migrate, seed


def test_running_the_migration_again_keeps_the_data(database):
    with database() as db:
        db.execute("INSERT INTO users (email, password_hash) VALUES ('a@example.com', 'x')")
    migrate.main()
    with database() as db:
        assert db.execute("SELECT email, role FROM users").fetchall() == [{"email": "a@example.com", "role": "agent"}]


def test_a_database_without_default_values_gets_them(database):
    """Databases created by the earlier version of the app have no column defaults."""
    with database() as db:
        db.execute("ALTER TABLE users ALTER COLUMN id DROP DEFAULT, ALTER COLUMN created_at DROP DEFAULT")
    migrate.main()
    with database() as db:
        user = db.execute("INSERT INTO users (email, password_hash) VALUES ('a@example.com', 'x') RETURNING *").fetchone()
    assert user["id"] and user["created_at"]


def test_demo_data_can_be_seeded(database, monkeypatch):
    monkeypatch.setattr("app.routers.kb.embed", lambda texts: [[0.1] * 768 for _ in texts])
    seed.main()
    seed.main()  # a second run adds nothing
    with connect() as db:
        counts = db.execute(
            "SELECT (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM tickets) AS tickets, "
            "(SELECT count(*) FROM ai_drafts) AS drafts, (SELECT count(*) FROM kb_articles) AS articles, "
            "(SELECT count(*) FROM kb_chunks WHERE embedding IS NOT NULL) AS embedded"
        ).fetchone()
    assert counts == {"users": 2, "tickets": 200, "drafts": 200, "articles": 5, "embedded": 5}


def test_seed_sql_only_uses_real_tables():
    sql = (migrate.TABLES.parent / "seed.sql").read_text()
    tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", migrate.TABLES.read_text()))
    inserted = set(re.findall(r"INSERT INTO (\w+)", sql))
    assert inserted, "seed.sql should insert something"
    assert inserted <= tables, f"seed.sql inserts into unknown tables: {inserted - tables}"
