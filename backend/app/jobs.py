import logging
import uuid

from app.core.db import connect
from app.services.drafting import generate_draft
from app.services.triage import triage_ticket

log = logging.getLogger(__name__)


def process_ticket(ticket_id: uuid.UUID):
    """Background job that runs after a ticket is created: triage it, then write a draft reply.

    It opens its own database connection because it runs after the request has finished.
    """
    with connect() as db:
        try:
            ticket = db.execute("SELECT * FROM tickets WHERE id = %s", [ticket_id]).fetchone()
            log.info("Ticket %s: AI processing started", ticket_id)

            result = triage_ticket(ticket["subject"], ticket["body"])
            db.execute(
                "UPDATE tickets SET category = %s, priority = %s, sentiment = %s, "
                "status = CASE WHEN status = 'new' THEN 'open' ELSE status END WHERE id = %s",
                [result.category, result.priority, result.sentiment, ticket_id],
            )
            db.commit()  # save triage first, so it is kept even if drafting fails
            log.info("Ticket %s: triaged as %s / %s / %s", ticket_id, result.category, result.priority, result.sentiment)

            draft = generate_draft(db, ticket)
            db.execute("UPDATE tickets SET ai_status = 'done' WHERE id = %s", [ticket_id])
            db.commit()
            log.info("Ticket %s: draft ready (grounded=%s, %d ms)", ticket_id, draft["grounded"], draft["latency_ms"])
        except Exception:
            log.exception("Ticket %s: AI processing FAILED", ticket_id)
            db.rollback()
            db.execute("UPDATE tickets SET ai_status = 'failed' WHERE id = %s", [ticket_id])
            db.commit()
