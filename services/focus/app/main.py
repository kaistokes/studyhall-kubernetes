"""focus service: start, finish and give up focus sessions, and list history.

Owns schema focus. It is the only service that writes to the event stream:
every state change becomes one event that rooms and stats react to.
"""
from datetime import datetime, timezone
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request, status
from psycopg import errors
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from studyhall_common import CurrentUser, create_service, current_user
from studyhall_common.events import publish

app = create_service("Studyhall focus")

SESSION_COLUMNS = "id, room_id, intention, planned_minutes, status, started_at, ends_at, finished_at"


class StartBody(BaseModel):
    intention: str = Field(min_length=1, max_length=120)
    planned_minutes: int = Field(ge=1, le=120)   # 1-minute sessions keep the demo short
    room_id: UUID | None = None                  # None means a solo session


class SessionOut(BaseModel):
    id: str
    room_id: str | None
    intention: str
    planned_minutes: int
    status: str
    started_at: datetime
    ends_at: datetime
    finished_at: datetime | None
    seconds_left: int     # computed by the server, so a wrong laptop clock can't skew the timer


def to_out(row: dict) -> SessionOut:
    left = (row["ends_at"] - datetime.now(timezone.utc)).total_seconds()
    return SessionOut(
        **{**row, "id": str(row["id"]), "room_id": str(row["room_id"]) if row["room_id"] else None},
        seconds_left=max(0, int(left)) if row["status"] == "active" else 0,
    )


def emit(request: Request, event_type: str, row: dict, user: CurrentUser) -> None:
    # Published after the database commit, so an event never describes a
    # session that failed to save.
    publish(
        request.app.state.redis,
        event_type,
        session_id=row["id"],
        user_id=user.id,
        display_name=user.display_name,
        room_id=row["room_id"],
        intention=row["intention"],
        planned_minutes=row["planned_minutes"],
        ends_at=row["ends_at"].isoformat(),
    )


@app.post("/api/focus/sessions", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def start_session(body: StartBody, request: Request, user: CurrentUser = Depends(current_user)):
    try:
        with request.app.state.db.connection() as conn:
            row = conn.cursor(row_factory=dict_row).execute(
                f"""
                INSERT INTO sessions (user_id, room_id, intention, planned_minutes, ends_at)
                VALUES (%s, %s, %s, %s, now() + make_interval(mins => %s))
                RETURNING {SESSION_COLUMNS}
                """,
                (user.id, body.room_id, body.intention.strip(), body.planned_minutes, body.planned_minutes),
            ).fetchone()
    except errors.UniqueViolation:
        # The partial unique index allows one active session per user.
        raise HTTPException(status.HTTP_409_CONFLICT, "You already have a session running")
    emit(request, "session.started", row, user)
    return to_out(row)


def finish(request: Request, session_id: UUID, user: CurrentUser, new_status: str) -> SessionOut:
    # Completing requires the end time to have passed; giving up does not.
    time_rule = "AND ends_at <= now()" if new_status == "completed" else ""
    with request.app.state.db.connection() as conn:
        cur = conn.cursor(row_factory=dict_row)
        # One UPDATE checks ownership, state and timing together, so two pods
        # handling a double-click can't both finish the same session.
        row = cur.execute(
            f"""
            UPDATE sessions SET status = %s, finished_at = now()
            WHERE id = %s AND user_id = %s AND status = 'active' {time_rule}
            RETURNING {SESSION_COLUMNS}
            """,
            (new_status, session_id, user.id),
        ).fetchone()
        if row is None:
            existing = cur.execute(
                "SELECT status, ends_at FROM sessions WHERE id = %s AND user_id = %s",
                (session_id, user.id),
            ).fetchone()
    if row is None:
        if existing is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such session")
        if existing["status"] != "active":
            raise HTTPException(status.HTTP_409_CONFLICT, f"Session is already {existing['status']}")
        raise HTTPException(status.HTTP_409_CONFLICT, "The session hasn't reached its end time yet")
    emit(request, f"session.{new_status}", row, user)
    return to_out(row)


@app.post("/api/focus/sessions/{session_id}/complete", response_model=SessionOut)
def complete_session(session_id: UUID, request: Request, user: CurrentUser = Depends(current_user)):
    return finish(request, session_id, user, "completed")


@app.post("/api/focus/sessions/{session_id}/abandon", response_model=SessionOut)
def abandon_session(session_id: UUID, request: Request, user: CurrentUser = Depends(current_user)):
    return finish(request, session_id, user, "abandoned")


@app.get("/api/focus/sessions/active", response_model=SessionOut | None)
def active_session(request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.db.connection() as conn:
        row = conn.cursor(row_factory=dict_row).execute(
            f"SELECT {SESSION_COLUMNS} FROM sessions WHERE user_id = %s AND status = 'active'",
            (user.id,),
        ).fetchone()
    return to_out(row) if row else None


@app.get("/api/focus/sessions", response_model=list[SessionOut])
def history(request: Request, limit: int = Query(20, ge=1, le=100),
            user: CurrentUser = Depends(current_user)):
    with request.app.state.db.connection() as conn:
        rows = conn.cursor(row_factory=dict_row).execute(
            f"""SELECT {SESSION_COLUMNS} FROM sessions
                WHERE user_id = %s ORDER BY started_at DESC LIMIT %s""",
            (user.id, limit),
        ).fetchall()
    return [to_out(r) for r in rows]
