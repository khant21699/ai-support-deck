import logging
import uuid

import psycopg
from fastapi import APIRouter, Depends, HTTPException

from app.core.db import get_db
from app.core.deps import require_admin
from app.core.security import hash_password
from app.schemas import UserCreate, UserListItem

log = logging.getLogger(__name__)
router = APIRouter(prefix="/users", tags=["team"])

# Three kinds of people use the app:
#   anonymous  can only submit a ticket
#   agent      works tickets, reviews AI drafts, reads the knowledge base
#   admin      everything an agent does, plus managing the team and the knowledge base
# Everything in this file is admin only.


@router.get("", response_model=list[UserListItem])
def list_team(db=Depends(get_db), _=Depends(require_admin)):
    return db.execute("SELECT id, email, role, created_at FROM users ORDER BY role, created_at").fetchall()


@router.post("", response_model=UserListItem, status_code=201)
def add_person(data: UserCreate, db=Depends(get_db), admin=Depends(require_admin)):
    try:
        user = db.execute(
            "INSERT INTO users (email, password_hash, role) VALUES (%s, %s, %s) RETURNING id, email, role, created_at",
            [data.email.lower(), hash_password(data.password), data.role],
        ).fetchone()
    except psycopg.errors.UniqueViolation:  # the email column must be unique
        raise HTTPException(409, "That email already has an account") from None
    db.commit()

    log.info("%s %s added by %s", user["role"].capitalize(), user["email"], admin["email"])
    return user


@router.delete("/{user_id}", status_code=204)
def remove_agent(user_id: uuid.UUID, db=Depends(get_db), admin=Depends(require_admin)):
    """Remove an agent. Admins cannot be removed, so the app can never be left without one."""
    user = db.execute("SELECT * FROM users WHERE id = %s", [user_id]).fetchone()
    if not user:
        raise HTTPException(404, "Person not found")
    if user["role"] != "agent":
        raise HTTPException(403, "Admins can't be removed. Only agents can.")

    # Their tickets stay; they just become unassigned.
    db.execute("UPDATE tickets SET assignee_id = NULL WHERE assignee_id = %s", [user_id])
    db.execute("DELETE FROM users WHERE id = %s", [user_id])
    db.commit()

    # The removed agent is signed out immediately: their login cookie is checked against this table on every request.
    log.info("Agent %s removed by %s", user["email"], admin["email"])
