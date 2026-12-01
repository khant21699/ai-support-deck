import os

import pytest

from app.core import db as core_db
from app.core.config import settings
from scripts import migrate

# The Postgres server from your settings. Tests never use its normal database: they make their own.
SERVER_URL = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
TEST_DATABASE = f"support_desk_test_{os.getpid()}"
NO_DATABASE = "postgresql://nobody@127.0.0.1:1/none"  # nothing listens here


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    """Tests must not depend on your own .env file, so every test starts from the default model settings.

    The database address is also blanked, so a test can only reach a database by asking for `database`.
    """
    defaults = {
        "database_url": NO_DATABASE,
        "ticket_limit_per_ip": 5,
        "ticket_limit_per_email": 3,
        "ticket_limit_window_minutes": 10,
        "llm_provider": "ollama",
        "llm_model": "qwen2.5:7b",
        "llm_base_url": "",
        "llm_api_key": "",
        "embed_provider": "ollama",
        "embed_model": "nomic-embed-text",
        "embed_base_url": "",
        "embed_api_key": "",
        "embed_dim": 768,
        "ollama_url": "http://localhost:11434",
    }
    for name, value in defaults.items():
        monkeypatch.setattr(settings, name, value)


def server_command(sql: str):
    """Run CREATE DATABASE / DROP DATABASE on the server."""
    original = settings.database_url
    settings.database_url = SERVER_URL
    try:
        with core_db.connect(autocommit=True) as db:
            db.execute(sql)
    finally:
        settings.database_url = original


@pytest.fixture(scope="session")
def test_database_url():
    """Create an empty database for this test run, and drop it at the end."""
    server_command(f"CREATE DATABASE {TEST_DATABASE}")
    yield f"{SERVER_URL.rsplit('/', 1)[0]}/{TEST_DATABASE}"
    server_command(f"DROP DATABASE {TEST_DATABASE} WITH (FORCE)")


@pytest.fixture()
def database(test_database_url, default_settings, monkeypatch):
    """A test database with all tables and no rows. Returns a function that opens a connection to it."""
    monkeypatch.setattr(settings, "database_url", test_database_url)
    migrate.main()
    with core_db.connect() as db:
        db.execute("TRUNCATE users, tickets, messages, ai_drafts, kb_articles, kb_chunks RESTART IDENTITY CASCADE")
    return core_db.connect
