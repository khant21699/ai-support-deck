"""The whole life of a ticket, plus the knowledge base and dashboard, against a real database. The AI is faked."""
import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.core.security import hash_password
from app.main import app
from app.routers import tickets as tickets_router
from app.services import drafting, triage

REFUNDS = {"title": "Refund policy", "body": "You can request a full refund within 14 days of purchase."}
TICKET = {"subject": "Refund please", "body": "I want a refund for my purchase.", "customer_email": "Sam@Example.com"}


def fake_embed(texts):
    return [[1.0] + [0.0] * 767 for _ in texts]


def fake_ask_json(system, prompt, schema):
    if system == triage.SYSTEM:
        return {"category": "billing", "priority": "high", "sentiment": "negative"}
    return {"answer": "You can get a refund within 14 days [E1]."}


@pytest.fixture()
def admin(database, monkeypatch):
    with database() as db:
        db.execute(
            "INSERT INTO users (email, password_hash, role) VALUES ('admin@example.com', %s, 'admin')",
            [hash_password("admin password")],
        )
    tickets_router._hits.clear()
    monkeypatch.setattr("app.routers.kb.embed", fake_embed)
    monkeypatch.setattr("app.services.retrieval.embed", fake_embed)
    monkeypatch.setattr(triage, "ask_json", fake_ask_json)
    monkeypatch.setattr(drafting, "ask_json", fake_ask_json)

    client = TestClient(app)
    assert client.post("/auth/login", json={"email": "admin@example.com", "password": "admin password"}).status_code == 200
    return client


def new_ticket(client):
    """Submit a ticket (the background job runs too) and return it with its history."""
    ticket_id = client.post("/tickets", json=TICKET).json()["id"]
    return client.get(f"/tickets/{ticket_id}").json()


def test_a_new_ticket_is_triaged_and_gets_a_cited_draft(admin):
    admin.post("/kb/articles", json=REFUNDS)
    ticket = new_ticket(admin)

    assert (ticket["status"], ticket["ai_status"], ticket["category"]) == ("open", "done", "billing")
    assert ticket["customer_email"] == "sam@example.com"
    assert [m["author_type"] for m in ticket["messages"]] == ["customer"]
    draft = ticket["drafts"][0]
    assert draft["grounded"] is True
    assert draft["citations"][0]["article_title"] == "Refund policy"


def test_without_knowledge_the_draft_says_so(admin):
    draft = new_ticket(admin)["drafts"][0]
    assert draft["grounded"] is False
    assert draft["body"] == drafting.NO_ANSWER
    assert draft["citations"] == []


def test_a_crash_in_the_ai_step_marks_the_ticket_failed(admin, monkeypatch):
    def crash(subject, body):
        raise RuntimeError("model exploded")

    monkeypatch.setattr(jobs, "triage_ticket", crash)
    assert new_ticket(admin)["ai_status"] == "failed"


@pytest.mark.parametrize(
    ("action", "body", "status", "ticket_status"),
    [
        ("approve", None, "approved", "resolved"),
        ("edit", {"final_body": "My own reply."}, "edited", "resolved"),
        ("reject", None, "rejected", "open"),
    ],
)
def test_reviewing_a_draft(admin, action, body, status, ticket_status):
    ticket = new_ticket(admin)
    draft_id = ticket["drafts"][0]["id"]

    response = admin.post(f"/drafts/{draft_id}/{action}", json=body)
    assert response.status_code == 200
    assert response.json()["status"] == status
    assert admin.post(f"/drafts/{draft_id}/{action}", json=body).status_code == 409  # only once

    after = admin.get(f"/tickets/{ticket['id']}").json()
    assert after["status"] == ticket_status
    assert len(after["messages"]) == (2 if ticket_status == "resolved" else 1)
    assert (after["resolved_at"] is not None) == (ticket_status == "resolved")


def test_updating_replying_and_regenerating(admin):
    ticket = new_ticket(admin)
    url = f"/tickets/{ticket['id']}"

    updated = admin.patch(url, json={"priority": "urgent", "status": "resolved"}).json()
    assert (updated["priority"], updated["status"], updated["category"]) == ("urgent", "resolved", "billing")
    assert updated["resolved_at"]
    assert admin.patch(url, json={}).status_code == 200

    assert admin.post(f"{url}/messages", json={"body": "Hello"}).status_code == 201
    assert admin.get(url).json()["first_response_at"]

    assert admin.post(f"{url}/draft/regenerate").status_code == 202
    assert len(admin.get(url).json()["drafts"]) == 2


def test_inbox_filters_treat_input_as_text_not_sql(admin):
    new_ticket(admin)

    def total(query):
        return admin.get("/tickets", params=query).json()["total"]

    assert total({"q": "REFUND", "status": "open", "category": "billing"}) == 1
    assert total({"q": "", "status": ""}) == 1
    assert total({"status": "resolved"}) == 0
    assert total({"q": "' OR 1=1 --"}) == 0
    assert total({"status": "open'; DROP TABLE tickets; --"}) == 0
    assert total({}) == 1


def test_knowledge_base_create_update_delete(admin, database):
    article = admin.post("/kb/articles", json=REFUNDS).json()
    url = f"/kb/articles/{article['id']}"

    changed = admin.put(url, json={"title": "Refunds", "body": "Refunds take 5 to 10 business days."}).json()
    assert changed["title"] == "Refunds"
    assert [a["title"] for a in admin.get("/kb/articles").json()] == ["Refunds"]
    with database() as db:
        chunks = db.execute("SELECT content FROM kb_chunks").fetchall()
    assert len(chunks) == 1 and "5 to 10" in chunks[0]["content"]  # old chunks were replaced

    assert admin.delete(url).status_code == 204
    assert admin.delete(url).status_code == 404
    assert admin.put(url, json=REFUNDS).status_code == 404
    with database() as db:
        assert db.execute("SELECT count(*) AS n FROM kb_chunks").fetchone()["n"] == 0


def test_dashboard_when_empty_and_with_data(admin):
    empty = admin.get("/dashboard/summary").json()
    assert empty["tickets"] == {"total": 0, "open": 0}
    assert empty["median_first_response_minutes"] is None
    assert empty["ai"]["acceptance_rate"] is None
    assert admin.get("/dashboard/timeseries").json() == []

    ticket = new_ticket(admin)
    admin.post(f"/drafts/{ticket['drafts'][0]['id']}/approve")
    summary = admin.get("/dashboard/summary").json()
    assert summary["tickets"] == {"total": 1, "open": 0}
    assert summary["by_category"] == {"billing": 1}
    assert summary["ai"]["acceptance_rate"] == 1.0
    assert summary["median_resolution_hours"] == 0.0
    series = admin.get("/dashboard/timeseries").json()
    assert (series[0]["created"], series[0]["resolved"]) == (1, 1)
