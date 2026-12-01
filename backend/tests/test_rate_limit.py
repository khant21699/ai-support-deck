"""The public ticket form is limited per network address and per customer email."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import tickets as tickets_router

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_limits(database, monkeypatch):
    tickets_router._hits.clear()
    monkeypatch.setattr(tickets_router, "process_ticket", lambda ticket_id: None)
    yield
    tickets_router._hits.clear()


def submit(email):
    ticket = {"subject": "Charged twice", "body": "I was charged twice this month.", "customer_email": email}
    return client.post("/tickets", json=ticket).status_code


def test_one_email_is_limited_whatever_its_capitals():
    assert [submit("sam@example.com") for _ in range(3)] == [201, 201, 201]
    assert submit("SAM@Example.com") == 429
    assert submit("other@example.com") == 201


def test_one_address_is_limited_even_with_different_emails():
    assert [submit(f"user{n}@example.com") for n in range(5)] == [201] * 5
    assert submit("user6@example.com") == 429


def test_refused_tickets_are_not_saved_or_counted(database):
    for _ in range(10):
        submit("sam@example.com")  # 3 accepted, 7 refused
    assert [submit("a@example.com"), submit("b@example.com")] == [201, 201]  # the address still had 2 left
    with database() as db:
        assert db.execute("SELECT count(*) AS n FROM tickets").fetchone()["n"] == 5


def test_the_limit_ends_after_the_time_window(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(tickets_router.time, "monotonic", lambda: now[0])
    for _ in range(3):
        submit("sam@example.com")
    assert submit("sam@example.com") == 429
    now[0] += 10 * 60 + 1
    assert submit("sam@example.com") == 201
