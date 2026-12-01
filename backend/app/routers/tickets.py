import logging
import time
import uuid
from collections import defaultdict, deque
from threading import Lock

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request

from app.core.config import settings
from app.core.db import get_db
from app.core.deps import require_staff
from app.jobs import process_ticket
from app.schemas import MessageIn, MessageOut, TicketCreate, TicketOut, TicketPage, TicketUpdate

log = logging.getLogger(__name__)
router = APIRouter(prefix="/tickets", tags=["tickets"])

# Rate limit for the public form: counts per network address and per customer email.
# The counts are kept in memory, which is fine for one server: they reset on restart. Use Redis if you run several.
_hits: dict[str, deque] = defaultdict(deque)  # "ip:1.2.3.4" or "email:a@b.com" -> times of recent tickets
_hits_lock = Lock()  # requests run in parallel threads

# The inbox filters. A filter that is not given (NULL) matches every ticket.
FILTERS = """
    WHERE (%(status)s::text IS NULL OR status = %(status)s)
      AND (%(priority)s::text IS NULL OR priority = %(priority)s)
      AND (%(category)s::text IS NULL OR category = %(category)s)
      AND (%(q)s::text IS NULL OR subject ILIKE '%%' || %(q)s || '%%')
"""


def _check_rate_limit(ip: str, email: str):
    """Refuse the ticket (429) if this address or this email has sent too many. Otherwise count it."""
    limits = {
        f"ip:{ip}": settings.ticket_limit_per_ip,
        f"email:{email}": settings.ticket_limit_per_email,
    }
    window = settings.ticket_limit_window_minutes * 60
    now = time.monotonic()

    with _hits_lock:
        # Check both before counting, so a refused ticket does not use up the other limit.
        for key, limit in limits.items():
            recent = _hits[key]
            while recent and now - recent[0] > window:
                recent.popleft()
            if len(recent) >= limit:
                log.warning("Rate limit hit by %s", key)
                raise HTTPException(429, "Too many tickets submitted. Please try again later.")
        for key in limits:
            _hits[key].append(now)


@router.post("", status_code=201)
def create_ticket(data: TicketCreate, request: Request, background: BackgroundTasks, db=Depends(get_db)):
    """Public endpoint used by the customer form."""
    email = data.customer_email.lower()
    _check_rate_limit(request.client.host if request.client else "unknown", email)

    ticket = db.execute(
        "INSERT INTO tickets (subject, body, customer_email) VALUES (%s, %s, %s) RETURNING *",
        [data.subject.strip(), data.body.strip(), email],
    ).fetchone()
    db.execute(
        "INSERT INTO messages (ticket_id, author_type, body) VALUES (%s, 'customer', %s)",
        [ticket["id"], ticket["body"]],
    )
    db.commit()
    log.info("Ticket %s created by %s", ticket["id"], ticket["customer_email"])
    background.add_task(process_ticket, ticket["id"])
    return {"id": ticket["id"], "status": ticket["status"]}


@router.get("", response_model=TicketPage)
def list_tickets(
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    q: str | None = None,
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db=Depends(get_db),
    _=Depends(require_staff),
):
    values = {
        "status": status or None,
        "priority": priority or None,
        "category": category or None,
        "q": q or None,
        "limit": limit,
        "offset": offset,
    }
    total = db.execute(f"SELECT count(*) AS total FROM tickets {FILTERS}", values).fetchone()["total"]
    items = db.execute(
        f"SELECT * FROM tickets {FILTERS} ORDER BY created_at DESC LIMIT %(limit)s OFFSET %(offset)s", values
    ).fetchall()
    return {"items": items, "total": total}


def _get_ticket(db, ticket_id: uuid.UUID):
    ticket = db.execute("SELECT * FROM tickets WHERE id = %s", [ticket_id]).fetchone()
    if not ticket:
        raise HTTPException(404, "Ticket not found")
    return ticket


def _ticket_with_history(db, ticket_id: uuid.UUID):
    """The ticket plus its messages (oldest first) and drafts (newest first)."""
    ticket = _get_ticket(db, ticket_id)
    ticket["messages"] = db.execute(
        "SELECT * FROM messages WHERE ticket_id = %s ORDER BY created_at", [ticket_id]
    ).fetchall()
    ticket["drafts"] = db.execute(
        "SELECT * FROM ai_drafts WHERE ticket_id = %s ORDER BY created_at DESC", [ticket_id]
    ).fetchall()
    return ticket


@router.get("/{ticket_id}", response_model=TicketOut)
def get_ticket(ticket_id: uuid.UUID, db=Depends(get_db), _=Depends(require_staff)):
    return _ticket_with_history(db, ticket_id)


@router.patch("/{ticket_id}", response_model=TicketOut)
def update_ticket(ticket_id: uuid.UUID, data: TicketUpdate, db=Depends(get_db), _=Depends(require_staff)):
    _get_ticket(db, ticket_id)
    changes = data.model_dump(exclude_unset=True)  # only the fields the caller sent
    if changes:
        # The column names come from TicketUpdate (our own code), never from the caller. The values are passed separately.
        columns = ", ".join(f"{name} = %s" for name in changes)
        db.execute(f"UPDATE tickets SET {columns} WHERE id = %s", [*changes.values(), ticket_id])
    if data.status == "resolved":
        db.execute("UPDATE tickets SET resolved_at = coalesce(resolved_at, now()) WHERE id = %s", [ticket_id])
    db.commit()
    return _ticket_with_history(db, ticket_id)


@router.post("/{ticket_id}/messages", response_model=MessageOut, status_code=201)
def add_agent_message(ticket_id: uuid.UUID, data: MessageIn, db=Depends(get_db), _=Depends(require_staff)):
    _get_ticket(db, ticket_id)
    message = db.execute(
        "INSERT INTO messages (ticket_id, author_type, body) VALUES (%s, 'agent', %s) RETURNING *",
        [ticket_id, data.body],
    ).fetchone()
    db.execute("UPDATE tickets SET first_response_at = coalesce(first_response_at, now()) WHERE id = %s", [ticket_id])
    db.commit()
    return message


@router.post("/{ticket_id}/draft/regenerate", status_code=202)
def regenerate_draft(
    ticket_id: uuid.UUID,
    background: BackgroundTasks,
    db=Depends(get_db),
    _=Depends(require_staff),
):
    _get_ticket(db, ticket_id)
    db.execute("UPDATE tickets SET ai_status = 'pending' WHERE id = %s", [ticket_id])
    db.commit()
    background.add_task(process_ticket, ticket_id)
    return {"status": "queued"}
