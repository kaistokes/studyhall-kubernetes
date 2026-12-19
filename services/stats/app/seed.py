"""Demo data: six students, one shared room, and a week of focus history.

Run inside the stats container, where Redis and the other services are reachable:
    docker compose exec stats python -m app.seed          (laptop)
    kubectl -n studyhall exec deploy/stats -- python -m app.seed   (GKE)

Accounts and the room go through the real APIs. The history goes in as
backdated session.completed events, so it flows through the same pipeline
as live sessions: stats reads the events and builds totals and leaderboards.
"""
import json
import os
import random
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

import redis

from studyhall_common.events import publish

AUTH = os.environ.get("AUTH_URL", "http://auth:8000")
ROOMS = os.environ.get("ROOMS_URL", "http://rooms:8000")
PASSWORD = os.environ.get("SEED_PASSWORD", "studyhall-demo")
STUDENTS = [("ava", "Ava"), ("ben", "Ben"), ("chloe", "Chloe"),
            ("dev", "Dev"), ("emma", "Emma"), ("finn", "Finn")]
INTENTIONS = ["Lecture 9 notes", "A3 write-up", "Tutorial questions", "Exam revision",
              "Read chapter 6", "Proposal draft"]


def call(method: str, url: str, body=None, token=None):
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read() or "null")


def account(username: str, display_name: str) -> dict:
    try:
        return call("POST", f"{AUTH}/api/auth/register",
                    {"username": username, "display_name": display_name, "password": PASSWORD})
    except urllib.error.HTTPError as exc:
        if exc.code != 409:
            raise
        # Already registered on an earlier run: log in instead.
        return call("POST", f"{AUTH}/api/auth/login", {"username": username, "password": PASSWORD})


def main() -> None:
    users = [account(u, n) for u, n in STUDENTS]
    owner = users[0]
    rooms = call("GET", f"{ROOMS}/api/rooms", token=owner["token"])
    room = next((r for r in rooms if r["name"] == "Cloud crew"), None) \
        or call("POST", f"{ROOMS}/api/rooms", {"name": "Cloud crew"}, token=owner["token"])
    for u in users[1:]:
        call("POST", f"{ROOMS}/api/rooms/join", {"code": room["code"]}, token=u["token"])

    r = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0"), decode_responses=True)
    if r.set("seed:history-done", "1", nx=True):          # history only once, however often you run it
        rng = random.Random(3208)
        now = datetime.now(timezone.utc)
        count = 0
        for u in users:
            for days_ago in range(6, 0, -1):
                if rng.random() < 0.25:
                    continue                                 # a missed day breaks some streaks
                for _ in range(rng.randint(1, 4)):
                    minutes = rng.choice([25, 25, 50])
                    finished = now - timedelta(days=days_ago, hours=rng.randint(0, 8))
                    publish(r, "session.completed",
                            session_id=uuid.uuid4(), user_id=u["user"]["id"],
                            display_name=u["user"]["display_name"],
                            room_id=room["id"] if rng.random() < 0.6 else None,
                            intention=rng.choice(INTENTIONS), planned_minutes=minutes,
                            ends_at=finished.isoformat(), occurred_at=finished.isoformat())
                    count += 1
        print(f"Published {count} backdated sessions for stats to pick up.")
    else:
        print("History was seeded on an earlier run; skipped.")
    print(f"Demo users: {', '.join(u for u, _ in STUDENTS)} (password: {PASSWORD})")
    print(f"Room 'Cloud crew' invite code: {room['code']}")


if __name__ == "__main__":
    main()
