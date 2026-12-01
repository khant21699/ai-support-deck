"""The three kinds of people: anonymous visitors, agents and admins."""
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.core.deps import require_admin, require_staff
from app.core.security import hash_password
from app.main import app
from app.routers import tickets as tickets_router

TICKET = {"subject": "Charged twice", "body": "I was charged twice this month.", "customer_email": "sam@example.com"}
ADD_USER = "INSERT INTO users (email, password_hash, role) VALUES (%s, %s, %s) RETURNING id"


@pytest.fixture(autouse=True)
def team(database, monkeypatch):
    """Every test here starts with one admin and one agent."""
    with database() as db:
        db.execute(ADD_USER, ["admin@example.com", hash_password("admin password"), "admin"])
        db.execute(ADD_USER, ["agent@example.com", hash_password("agent password"), "agent"])
    tickets_router._hits.clear()  # forget earlier tests' ticket submissions (rate limit)
    monkeypatch.setattr(tickets_router, "process_ticket", lambda ticket_id: None)  # no AI in these tests


def visitor():
    return TestClient(app)


def logged_in(email, password):
    client = TestClient(app)
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return client


@pytest.fixture()
def admin(database):
    return logged_in("admin@example.com", "admin password")


@pytest.fixture()
def agent(database):
    return logged_in("agent@example.com", "agent password")


# ---------- anonymous ----------
def test_anonymous_can_only_submit_a_ticket(database):
    anonymous = visitor()
    assert anonymous.post("/tickets", json=TICKET).status_code == 201
    assert anonymous.get("/tickets").status_code == 401
    assert anonymous.get("/dashboard/summary").status_code == 401
    assert anonymous.get("/kb/articles").status_code == 401
    assert anonymous.get("/users").status_code == 401
    assert anonymous.post("/users", json={"email": "x@example.com", "password": "password123"}).status_code == 401


# ---------- agent ----------
def test_agent_can_see_tickets(database, agent):
    visitor().post("/tickets", json=TICKET)
    assert agent.get("/tickets").json()["total"] == 1


def test_agent_cannot_add_agents_or_see_the_team(agent):
    assert agent.post("/users", json={"email": "new@example.com", "password": "password123"}).status_code == 403
    assert agent.get("/users").status_code == 403


def test_agent_cannot_edit_the_knowledge_base(agent):
    article = {"title": "Refund policy", "body": "Refunds take 5 to 10 business days."}
    assert agent.post("/kb/articles", json=article).status_code == 403


# ---------- admin ----------
def test_admin_can_see_tickets_and_open_one(database, admin):
    visitor().post("/tickets", json=TICKET)
    tickets = admin.get("/tickets").json()
    assert tickets["total"] == 1
    assert admin.get(f"/tickets/{tickets['items'][0]['id']}").status_code == 200


def test_admin_can_add_an_agent_who_can_then_log_in(admin):
    created = admin.post("/users", json={"email": "New.Agent@Example.com", "password": "a good password"})
    assert created.status_code == 201
    assert created.json()["role"] == "agent"
    assert created.json()["email"] == "new.agent@example.com"
    assert "password" not in created.text

    new_agent = logged_in("new.agent@example.com", "a good password")
    assert new_agent.get("/auth/me").json()["role"] == "agent"
    assert new_agent.post("/users", json={"email": "again@example.com", "password": "password123"}).status_code == 403


def test_admin_sees_the_whole_team(admin):
    admin.post("/users", json={"email": "second@example.com", "password": "password123"})
    team = admin.get("/users").json()
    assert [(u["email"], u["role"]) for u in team] == [
        ("admin@example.com", "admin"),
        ("agent@example.com", "agent"),
        ("second@example.com", "agent"),
    ]


def test_admin_can_add_another_admin(admin):
    created = admin.post("/users", json={"email": "second.admin@example.com", "password": "a good password", "role": "admin"})
    assert created.status_code == 201
    assert created.json()["role"] == "admin"

    second = logged_in("second.admin@example.com", "a good password")
    assert second.post("/users", json={"email": "x@example.com", "password": "password123"}).status_code == 201


def test_role_defaults_to_agent_and_unknown_roles_are_refused(admin):
    assert admin.post("/users", json={"email": "a@example.com", "password": "password123"}).json()["role"] == "agent"
    bad = admin.post("/users", json={"email": "b@example.com", "password": "password123", "role": "superuser"})
    assert bad.status_code == 422


def test_agent_cannot_make_an_admin(agent):
    body = {"email": "sneaky@example.com", "password": "password123", "role": "admin"}
    assert agent.post("/users", json=body).status_code == 403


# ---------- removing people ----------
def user_id(admin, email):
    return next(u["id"] for u in admin.get("/users").json() if u["email"] == email)


def test_admin_can_remove_an_agent(admin):
    assert admin.delete(f"/users/{user_id(admin, 'agent@example.com')}").status_code == 204
    assert [u["email"] for u in admin.get("/users").json()] == ["admin@example.com"]


def test_a_removed_agent_is_locked_out_straight_away(admin, agent):
    assert agent.get("/tickets").status_code == 200  # signed in
    admin.delete(f"/users/{user_id(admin, 'agent@example.com')}")
    assert agent.get("/tickets").status_code == 401  # the same session no longer works
    login = visitor().post("/auth/login", json={"email": "agent@example.com", "password": "agent password"})
    assert login.status_code == 401


def test_removing_an_agent_keeps_their_tickets(database, admin):
    with database() as db:
        agent_id = db.execute("SELECT id FROM users WHERE email = 'agent@example.com'").fetchone()["id"]
        db.execute(
            "INSERT INTO tickets (subject, body, customer_email, assignee_id) VALUES (%s, %s, %s, %s)",
            ["Assigned to agent", "Some body text here.", "c@example.com", agent_id],
        )

    assert admin.delete(f"/users/{agent_id}").status_code == 204
    tickets = admin.get("/tickets").json()
    assert tickets["total"] == 1
    assert admin.get(f"/tickets/{tickets['items'][0]['id']}").json()["assignee_id"] is None


def test_admins_cannot_be_removed(admin):
    assert admin.delete(f"/users/{user_id(admin, 'admin@example.com')}").status_code == 403
    assert admin.get("/users").json()[0]["email"] == "admin@example.com"


def test_removing_an_unknown_person_is_a_404(admin):
    assert admin.delete("/users/00000000-0000-0000-0000-000000000000").status_code == 404


def test_only_admins_can_remove_people(database, agent):
    with database() as db:
        other_id = db.execute(ADD_USER, ["other@example.com", hash_password("password123"), "agent"]).fetchone()["id"]
    assert agent.delete(f"/users/{other_id}").status_code == 403
    assert visitor().delete(f"/users/{other_id}").status_code == 401


def test_adding_an_existing_email_is_refused(admin):
    response = admin.post("/users", json={"email": "AGENT@example.com", "password": "password123"})
    assert response.status_code == 409


def test_weak_or_oversized_passwords_are_refused(admin):
    assert admin.post("/users", json={"email": "a@example.com", "password": "short"}).status_code == 422
    assert admin.post("/users", json={"email": "a@example.com", "password": "x" * 73}).status_code == 422
    assert admin.post("/users", json={"email": "not-an-email", "password": "password123"}).status_code == 422


# ---------- the session cookie ----------
@pytest.mark.parametrize("cookie", ["rubbish", "a.b.c", ""])
def test_a_forged_or_damaged_cookie_is_refused(cookie):
    client = visitor()
    client.cookies.set("session", cookie)
    assert client.get("/tickets").status_code == 401


def test_changing_the_role_in_the_database_applies_at_once(database, agent):
    assert agent.get("/users").status_code == 403
    with database() as db:
        db.execute("UPDATE users SET role = 'admin' WHERE email = 'agent@example.com'")
    assert agent.get("/users").status_code == 200


# ---------- a signed-in person who is not staff (for example a future customer account) ----------
SOME_ID = "00000000-0000-0000-0000-000000000000"
STAFF_ONLY = [
    ("get", "/tickets"),
    ("get", f"/tickets/{SOME_ID}"),
    ("patch", f"/tickets/{SOME_ID}"),
    ("post", f"/tickets/{SOME_ID}/messages"),
    ("post", f"/tickets/{SOME_ID}/draft/regenerate"),
    ("post", f"/drafts/{SOME_ID}/approve"),
    ("post", f"/drafts/{SOME_ID}/edit"),
    ("post", f"/drafts/{SOME_ID}/reject"),
    ("get", "/dashboard/summary"),
    ("get", "/dashboard/timeseries"),
    ("get", "/kb/articles"),
    ("get", "/users"),
]


@pytest.fixture()
def customer(database):
    with database() as db:
        db.execute(ADD_USER, ["customer@example.com", hash_password("customer password"), "customer"])
    return logged_in("customer@example.com", "customer password")


@pytest.mark.parametrize(("method", "path"), STAFF_ONLY)
def test_a_customer_account_cannot_reach_staff_endpoints(customer, method, path):
    body = {"body": "hello", "final_body": "hello"} if method != "get" else None
    assert customer.request(method.upper(), path, json=body).status_code == 403


def test_a_customer_account_can_still_ask_who_it_is(customer):
    assert customer.get("/auth/me").json()["role"] == "customer"


def test_every_new_endpoint_must_choose_who_can_use_it():
    """Fails when an endpoint has no role check. Add it to PUBLIC only if anyone really may call it."""
    public = {"/health", "/auth/login", "/auth/logout", "/auth/me", ("POST", "/tickets")}

    def checks(dependant):
        for child in dependant.dependencies:
            yield child.call
            yield from checks(child)

    unprotected = [
        f"{method} {route.path}"
        for route in app.routes
        if isinstance(route, APIRoute) and route.path != "/boom"  # /boom is added by test_health
        for method in route.methods
        if route.path not in public and (method, route.path) not in public
        and not {require_staff, require_admin} & set(checks(route.dependant))
    ]
    assert unprotected == []
