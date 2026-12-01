import difflib
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException

from app.core.db import get_db
from app.core.deps import get_current_user
from app.schemas import DraftEdit, DraftOut

log = logging.getLogger(__name__)
router = APIRouter(prefix="/drafts", tags=["drafts"])


def _pending_draft(db, draft_id: uuid.UUID):
    draft = db.execute("SELECT * FROM ai_drafts WHERE id = %s", [draft_id]).fetchone()
    if not draft:
        raise HTTPException(404, "Draft not found")
    if draft["status"] != "pending":
        raise HTTPException(409, f"Draft already {draft['status']}")
    return draft


def _review(db, draft_id: uuid.UUID, status: str, final_body: str | None = None, edit_ratio: float | None = None):
    """Record what the agent decided and return the updated draft."""
    return db.execute(
        "UPDATE ai_drafts SET status = %s, final_body = %s, edit_ratio = %s, reviewed_at = now() "
        "WHERE id = %s RETURNING *",
        [status, final_body, edit_ratio, draft_id],
    ).fetchone()


def _send(db, ticket_id: uuid.UUID, body: str):
    """Human approved: the reply is recorded as an agent message and the ticket is resolved."""
    db.execute("INSERT INTO messages (ticket_id, author_type, body) VALUES (%s, 'agent', %s)", [ticket_id, body])
    db.execute(
        "UPDATE tickets SET status = 'resolved', resolved_at = now(), "
        "first_response_at = coalesce(first_response_at, now()) WHERE id = %s",
        [ticket_id],
    )


@router.post("/{draft_id}/approve", response_model=DraftOut)
def approve(draft_id: uuid.UUID, db=Depends(get_db), user=Depends(get_current_user)):
    draft = _pending_draft(db, draft_id)
    reviewed = _review(db, draft_id, "approved", final_body=draft["body"], edit_ratio=0.0)
    _send(db, draft["ticket_id"], draft["body"])
    db.commit()
    log.info("Draft %s approved by %s (ticket %s)", draft_id, user["email"], draft["ticket_id"])
    return reviewed


@router.post("/{draft_id}/edit", response_model=DraftOut)
def edit(draft_id: uuid.UUID, data: DraftEdit, db=Depends(get_db), user=Depends(get_current_user)):
    draft = _pending_draft(db, draft_id)
    similarity = difflib.SequenceMatcher(None, draft["body"], data.final_body).ratio()
    changed = round(1 - similarity, 3)
    reviewed = _review(db, draft_id, "edited", final_body=data.final_body, edit_ratio=changed)
    _send(db, draft["ticket_id"], data.final_body)
    db.commit()
    log.info("Draft %s edited and sent by %s (changed %.0f%%)", draft_id, user["email"], changed * 100)
    return reviewed


@router.post("/{draft_id}/reject", response_model=DraftOut)
def reject(draft_id: uuid.UUID, db=Depends(get_db), user=Depends(get_current_user)):
    draft = _pending_draft(db, draft_id)
    reviewed = _review(db, draft_id, "rejected")
    db.commit()
    log.info("Draft %s rejected by %s (ticket %s)", draft_id, user["email"], draft["ticket_id"])
    return reviewed
