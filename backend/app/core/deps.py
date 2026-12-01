"""The login and role checks. Add one to an endpoint to protect it:

    user = Depends(get_current_user)   any signed-in person (agent or admin)
    user = Depends(require_admin)      admins only

`user` is a dict: {"id": ..., "email": ..., "role": "admin" or "agent"}.
"""
from fastapi import Cookie, Depends, HTTPException

from app.core.db import get_db
from app.core.security import read_session_token

COOKIE_NAME = "session"


def get_current_user(session: str | None = Cookie(default=None), db=Depends(get_db)):
    """Who is calling? The cookie says which user; the database says whether they still exist and their role."""
    user_id = read_session_token(session) if session else None
    user = db.execute("SELECT id, email, role FROM users WHERE id = %s", [user_id]).fetchone() if user_id else None
    if not user:
        raise HTTPException(401, "Not authenticated")
    return user


def require_admin(user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Admin only")
    return user
