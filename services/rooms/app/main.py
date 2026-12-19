"""rooms service: create and join rooms, list members, and show who is focusing now.

Owns schema rooms and the presence keys in Redis. It never calls focus:
it learns about sessions by reading focus's events.
"""
import secrets
from datetime import datetime, timezone
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response, status
from psycopg import errors
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from studyhall_common import POD_NAME, CurrentUser, create_service, current_user
from studyhall_common.events import run_consumer

# Invite codes skip look-alike characters (0/O, 1/I/L) so they're easy to read aloud.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def presence_set(room_id) -> str:
    return f"presence:{room_id}"                 # sorted set: user ids scored by end time


def presence_info(room_id, user_id) -> str:
    return f"presence:{room_id}:{user_id}"       # hash: name, intention, end time


# ---- Event handling ------------------------------------------------------------

def handle_event(app, event_id: str, e: dict) -> None:
    """Called by the consumer thread for every event on the stream."""
    room_id, user_id = e.get("room_id"), e.get("user_id")
    if not room_id:
        return                                   # solo session: nothing to show anywhere
    r = app.state.redis
    if e["type"] == "session.started":
        # Only members appear in a room. rooms checks its own table rather than
        # trusting the event, because focus doesn't know who belongs where.
        with app.state.db.connection() as conn:
            is_member = conn.execute(
                "SELECT 1 FROM members WHERE room_id = %s AND user_id = %s", (room_id, user_id)
            ).fetchone()
        if not is_member:
            return
        ends = datetime.fromisoformat(e["ends_at"])
        pipe = r.pipeline()                      # send the commands in one round trip
        pipe.zadd(presence_set(room_id), {user_id: ends.timestamp()})
        pipe.hset(presence_info(room_id, user_id), mapping={
            "display_name": e["display_name"], "intention": e["intention"], "ends_at": e["ends_at"],
        })
        pipe.expireat(presence_info(room_id, user_id), ends)   # Redis deletes it at session end
        pipe.execute()
    elif e["type"] in ("session.completed", "session.abandoned"):
        pipe = r.pipeline()
        pipe.zrem(presence_set(room_id), user_id)
        pipe.delete(presence_info(room_id, user_id))
        pipe.execute()


def start_consumer(app) -> None:
    # Each replica joins group "rooms" under its pod name, so replicas share the work.
    run_consumer(app.state.redis, group="rooms", name=POD_NAME,
                 handler=lambda event_id, e: handle_event(app, event_id, e))


app = create_service("Studyhall rooms", lifespan_hooks=[start_consumer])


# ---- Shapes ------------------------------------------------------------------

class CreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class JoinBody(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class RoomOut(BaseModel):
    id: str
    name: str
    code: str
    owner_id: str
    member_count: int


class MemberOut(BaseModel):
    user_id: str
    display_name: str
    joined_at: datetime


class RoomDetailOut(RoomOut):
    members: list[MemberOut]


class PresenceOut(BaseModel):
    user_id: str
    display_name: str
    intention: str
    ends_at: datetime
    seconds_left: int


ROOM_SELECT = """
    SELECT r.id, r.name, r.code, r.owner_id,
           (SELECT count(*) FROM members m WHERE m.room_id = r.id) AS member_count
    FROM rooms r
"""


def room_out(row: dict) -> RoomOut:
    return RoomOut(id=str(row["id"]), name=row["name"], code=row["code"],
                   owner_id=str(row["owner_id"]), member_count=row["member_count"])


def require_member(conn, room_id: UUID, user_id: str) -> None:
    room = conn.execute("SELECT 1 FROM rooms WHERE id = %s", (room_id,)).fetchone()
    if room is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such room")
    member = conn.execute("SELECT 1 FROM members WHERE room_id = %s AND user_id = %s",
                          (room_id, user_id)).fetchone()
    if member is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Join this room first")


# ---- Endpoints ---------------------------------------------------------------

@app.post("/api/rooms", response_model=RoomOut, status_code=status.HTTP_201_CREATED)
def create_room(body: CreateBody, request: Request, user: CurrentUser = Depends(current_user)):
    for _attempt in range(5):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        try:
            with request.app.state.db.connection() as conn:
                cur = conn.cursor(row_factory=dict_row)
                room = cur.execute(
                    "INSERT INTO rooms (name, code, owner_id) VALUES (%s, %s, %s) RETURNING id",
                    (body.name.strip(), code, user.id),
                ).fetchone()
                # Same transaction: the room and its owner's membership commit together.
                cur.execute(
                    "INSERT INTO members (room_id, user_id, display_name) VALUES (%s, %s, %s)",
                    (room["id"], user.id, user.display_name),
                )
                row = cur.execute(ROOM_SELECT + " WHERE r.id = %s", (room["id"],)).fetchone()
            return room_out(row)
        except errors.UniqueViolation:
            continue                             # the random code was taken; draw another
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Couldn't create a room code, try again")


@app.post("/api/rooms/join", response_model=RoomOut)
def join_room(body: JoinBody, request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.db.connection() as conn:
        cur = conn.cursor(row_factory=dict_row)
        room = cur.execute("SELECT id FROM rooms WHERE code = %s", (body.code.upper(),)).fetchone()
        if room is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No room with that code")
        # ON CONFLICT DO NOTHING makes joining twice harmless.
        cur.execute(
            """INSERT INTO members (room_id, user_id, display_name) VALUES (%s, %s, %s)
               ON CONFLICT (room_id, user_id) DO NOTHING""",
            (room["id"], user.id, user.display_name),
        )
        row = cur.execute(ROOM_SELECT + " WHERE r.id = %s", (room["id"],)).fetchone()
    return room_out(row)


@app.get("/api/rooms", response_model=list[RoomOut])
def my_rooms(request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.db.connection() as conn:
        rows = conn.cursor(row_factory=dict_row).execute(
            ROOM_SELECT + """ JOIN members me ON me.room_id = r.id AND me.user_id = %s
                              ORDER BY r.created_at""",
            (user.id,),
        ).fetchall()
    return [room_out(r) for r in rows]


@app.get("/api/rooms/{room_id}", response_model=RoomDetailOut)
def room_detail(room_id: UUID, request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.db.connection() as conn:
        require_member(conn, room_id, user.id)
        cur = conn.cursor(row_factory=dict_row)
        row = cur.execute(ROOM_SELECT + " WHERE r.id = %s", (room_id,)).fetchone()
        members = cur.execute(
            "SELECT user_id, display_name, joined_at FROM members WHERE room_id = %s ORDER BY joined_at",
            (room_id,),
        ).fetchall()
    return RoomDetailOut(**room_out(row).model_dump(),
                         members=[MemberOut(**{**m, "user_id": str(m["user_id"])}) for m in members])


@app.get("/api/rooms/{room_id}/presence", response_model=list[PresenceOut])
def presence(room_id: UUID, request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.db.connection() as conn:
        require_member(conn, room_id, user.id)
    r = request.app.state.redis
    now = datetime.now(timezone.utc).timestamp()
    # Anyone whose end time has passed drops out here, even if no event arrived.
    r.zremrangebyscore(presence_set(room_id), "-inf", now)
    user_ids = r.zrange(presence_set(room_id), 0, -1)
    pipe = r.pipeline()
    for uid in user_ids:
        pipe.hgetall(presence_info(room_id, uid))
    out = []
    for uid, info in zip(user_ids, pipe.execute()):
        if not info:
            continue                             # the hash already expired
        ends = datetime.fromisoformat(info["ends_at"])
        out.append(PresenceOut(user_id=uid, display_name=info["display_name"],
                               intention=info["intention"], ends_at=ends,
                               seconds_left=max(0, int(ends.timestamp() - now))))
    return sorted(out, key=lambda p: p.seconds_left)


@app.delete("/api/rooms/{room_id}/membership", status_code=status.HTTP_204_NO_CONTENT)
def leave_room(room_id: UUID, request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.db.connection() as conn:
        deleted = conn.execute("DELETE FROM members WHERE room_id = %s AND user_id = %s RETURNING 1",
                               (room_id, user.id)).fetchone()
    if deleted is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You're not in that room")
    r = request.app.state.redis
    r.zrem(presence_set(room_id), user.id)
    r.delete(presence_info(room_id, user.id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
