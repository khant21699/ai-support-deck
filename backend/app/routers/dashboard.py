from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query

from app.core.db import get_db
from app.core.deps import get_current_user

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

# Totals and medians for tickets created since a date. percentile_cont(0.5) is the median; it skips NULLs.
TICKET_STATS = """
    SELECT
        count(*) AS total,
        count(*) FILTER (WHERE status <> 'resolved') AS open,
        percentile_cont(0.5) WITHIN GROUP (
            ORDER BY extract(epoch FROM first_response_at - created_at)::float8 / 60) AS first_response_minutes,
        percentile_cont(0.5) WITHIN GROUP (
            ORDER BY extract(epoch FROM resolved_at - created_at)::float8 / 3600) AS resolution_hours
    FROM tickets
    WHERE created_at >= %s
"""

AI_STATS = """
    SELECT
        avg(edit_ratio) FILTER (WHERE status = 'edited') AS edit_ratio,
        avg(latency_ms) AS latency_ms,
        count(*) FILTER (WHERE NOT grounded) AS no_answer
    FROM ai_drafts
    WHERE created_at >= %s
"""

OPEN_BY_AGENT = """
    SELECT u.email AS agent, count(*) AS open
    FROM users u JOIN tickets t ON t.assignee_id = u.id
    WHERE t.status <> 'resolved'
    GROUP BY u.email
    ORDER BY u.email
"""


@router.get("/summary")
def summary(days: int = Query(30, ge=1, le=365), db=Depends(get_db), _=Depends(get_current_user)):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    stats = db.execute(TICKET_STATS, [since]).fetchone()

    return {
        "days": days,
        "tickets": {"total": stats["total"], "open": stats["open"]},
        "median_first_response_minutes": rounded(stats["first_response_minutes"], 1),
        "median_resolution_hours": rounded(stats["resolution_hours"], 1),
        "ai": ai_stats(db, since),
        "by_category": count_by(db, "category", since),
        "by_priority": count_by(db, "priority", since),
        "by_sentiment": count_by(db, "sentiment", since),
        "open_by_agent": db.execute(OPEN_BY_AGENT).fetchall(),
    }


@router.get("/timeseries")
def timeseries(days: int = Query(30, ge=1, le=365), db=Depends(get_db), _=Depends(get_current_user)):
    """Tickets created and resolved per day, for the volume chart."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = db.execute(
        """
        SELECT date_trunc('day', created_at) AS day,
               count(*) AS created,
               count(*) FILTER (WHERE status = 'resolved') AS resolved
        FROM tickets
        WHERE created_at >= %s
        GROUP BY day
        ORDER BY day
        """,
        [since],
    ).fetchall()
    return [{**row, "day": row["day"].date().isoformat()} for row in rows]


def rounded(value, digits: int):
    """Round a database number. None stays None (it means there is no data)."""
    return round(float(value), digits) if value is not None else None


def count_by(db, column: str, since):
    """{"billing": 12, "technical": 7, ...}. `column` is one of the fixed names used above, never user input."""
    rows = db.execute(
        f"SELECT {column} AS value, count(*) AS total FROM tickets "
        f"WHERE created_at >= %s AND {column} IS NOT NULL GROUP BY {column}",
        [since],
    ).fetchall()
    return {row["value"]: row["total"] for row in rows}


def ai_stats(db, since):
    """How often agents accepted the AI's drafts, and how fast the AI was."""
    rows = db.execute(
        "SELECT status, count(*) AS total FROM ai_drafts WHERE created_at >= %s GROUP BY status", [since]
    ).fetchall()
    outcomes = {row["status"]: row["total"] for row in rows}
    stats = db.execute(AI_STATS, [since]).fetchone()

    reviewed = outcomes.get("approved", 0) + outcomes.get("edited", 0) + outcomes.get("rejected", 0)
    accepted = outcomes.get("approved", 0) + outcomes.get("edited", 0)

    return {
        "drafts_reviewed": reviewed,
        "outcomes": outcomes,
        "acceptance_rate": round(accepted / reviewed, 3) if reviewed else None,
        "approved_as_is_rate": round(outcomes.get("approved", 0) / reviewed, 3) if reviewed else None,
        "avg_edit_ratio": rounded(stats["edit_ratio"], 3),
        "avg_latency_ms": int(stats["latency_ms"]) if stats["latency_ms"] is not None else None,
        "ungrounded_drafts": stats["no_answer"],
    }
