"""stats service: daily totals, streaks and weekly leaderboards.

Owns schema stats and the leaderboard keys in Redis. All of its data comes
from session.completed events; it never calls focus.
"""
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, Request
from psycopg.rows import dict_row
from pydantic import BaseModel

from studyhall_common import POD_NAME, CurrentUser, create_service, current_user
from studyhall_common.events import run_consumer

LEADERBOARD_TTL = 14 * 24 * 3600     # keep each week's board for two weeks


def week_key(day: date) -> str:
    year, week, _ = day.isocalendar()     # ISO weeks run Monday to Sunday
    return f"{year}-W{week:02d}"


def handle_event(app, event_id: str, e: dict) -> None:
    if e["type"] != "session.completed":
        return                            # starting or giving up earns nothing
    tz = ZoneInfo(app.state.settings.timezone)
    # The minutes count towards the Brisbane calendar day the session finished on.
    day = datetime.fromisoformat(e["occurred_at"]).astimezone(tz).date()
    minutes = int(e["planned_minutes"])
    with app.state.db.connection() as conn:
        # Recording the event id and adding the minutes happen in one transaction.
        # If Redis redelivers this event, the insert does nothing and we stop here.
        first_time = conn.execute(
            "INSERT INTO processed_events (event_id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING 1",
            (event_id,),
        ).fetchone()
        if not first_time:
            return
        # Upsert: create today's row, or add to it if it exists.
        conn.execute(
            """INSERT INTO daily_totals (user_id, day, minutes, sessions) VALUES (%s, %s, %s, 1)
               ON CONFLICT (user_id, day) DO UPDATE
               SET minutes = daily_totals.minutes + EXCLUDED.minutes,
                   sessions = daily_totals.sessions + 1""",
            (e["user_id"], day, minutes),
        )
    r = app.state.redis
    week = week_key(day)
    pipe = r.pipeline()
    pipe.zincrby(f"lb:week:{week}", minutes, e["user_id"])          # global board
    pipe.expire(f"lb:week:{week}", LEADERBOARD_TTL)
    if e.get("room_id"):
        pipe.zincrby(f"lb:room:{e['room_id']}:week:{week}", minutes, e["user_id"])
        pipe.expire(f"lb:room:{e['room_id']}:week:{week}", LEADERBOARD_TTL)
    pipe.hset("names", e["user_id"], e["display_name"])             # for printing boards
    pipe.execute()


def start_consumer(app) -> None:
    # Each replica joins group "stats" under its pod name, so replicas share the work.
    run_consumer(app.state.redis, group="stats", name=POD_NAME,
                 handler=lambda event_id, e: handle_event(app, event_id, e))


app = create_service("Studyhall stats", lifespan_hooks=[start_consumer])


class DayOut(BaseModel):
    day: date
    minutes: int


class MyStatsOut(BaseModel):
    today_minutes: int
    week_minutes: int
    streak_days: int
    sessions_completed: int
    last_7_days: list[DayOut]


class LeaderRow(BaseModel):
    rank: int
    user_id: str
    display_name: str
    minutes: int


class LeaderboardOut(BaseModel):
    week: str
    scope: str            # "global" or the room id
    rows: list[LeaderRow]


def today_in(request: Request) -> date:
    return datetime.now(ZoneInfo(request.app.state.settings.timezone)).date()


@app.get("/api/stats/me", response_model=MyStatsOut)
def my_stats(request: Request, user: CurrentUser = Depends(current_user)):
    today = today_in(request)
    with request.app.state.db.connection() as conn:
        rows = conn.cursor(row_factory=dict_row).execute(
            "SELECT day, minutes, sessions FROM daily_totals WHERE user_id = %s AND day > %s",
            (user.id, today - timedelta(days=366)),
        ).fetchall()
    by_day = {r["day"]: r["minutes"] for r in rows}
    monday = today - timedelta(days=today.weekday())
    # A streak counts back from today. If today has nothing yet, it counts from
    # yesterday, so an unbroken run isn't shown as zero before you start today.
    streak, cursor = 0, today if by_day.get(today) else today - timedelta(days=1)
    while by_day.get(cursor):
        streak += 1
        cursor -= timedelta(days=1)
    return MyStatsOut(
        today_minutes=by_day.get(today, 0),
        week_minutes=sum(m for d, m in by_day.items() if d >= monday),
        streak_days=streak,
        sessions_completed=sum(r["sessions"] for r in rows),
        last_7_days=[DayOut(day=today - timedelta(days=i), minutes=by_day.get(today - timedelta(days=i), 0))
                     for i in range(6, -1, -1)],
    )


@app.get("/api/stats/leaderboard", response_model=LeaderboardOut)
def leaderboard(request: Request, room_id: UUID | None = None,
                user: CurrentUser = Depends(current_user)):
    week = week_key(today_in(request))
    key = f"lb:room:{room_id}:week:{week}" if room_id else f"lb:week:{week}"
    r = request.app.state.redis
    top = r.zrevrange(key, 0, 9, withscores=True)          # highest minutes first
    names = r.hmget("names", [uid for uid, _ in top]) if top else []
    return LeaderboardOut(
        week=week,
        scope=str(room_id) if room_id else "global",
        rows=[LeaderRow(rank=i + 1, user_id=uid, display_name=name or "Someone", minutes=int(score))
              for i, ((uid, score), name) in enumerate(zip(top, names))],
    )
