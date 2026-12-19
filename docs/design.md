# Studyhall design (v1, 14 Oct 2026)

## Services and ownership

| Service | Delivers | Owns | Listens to |
|---|---|---|---|
| web | UI, routes `/api/*` | static files, nginx config | browser |
| auth | sign up, log in, log out | `auth.users`, token signing | nothing |
| focus | start, finish, give up sessions, history | `focus.sessions`; writes all events | nothing |
| rooms | create/join rooms, live presence | `rooms.rooms`, `rooms.members`, presence keys | session started/completed/abandoned |
| stats | totals, streaks, leaderboards | `stats.daily_totals`, `stats.processed_events`, leaderboard keys | session completed |

Rule: each piece of data has exactly one writer. Other services learn about it through events or the login token.

## API (all JSON, all but register/login/health need `Authorization: Bearer <token>`)

- auth: `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- focus: `POST /api/focus/sessions`, `POST /api/focus/sessions/{id}/complete`, `POST /api/focus/sessions/{id}/abandon`, `GET /api/focus/sessions/active`, `GET /api/focus/sessions?limit=20`
- rooms: `POST /api/rooms`, `POST /api/rooms/join`, `GET /api/rooms`, `GET /api/rooms/{id}`, `GET /api/rooms/{id}/presence`, `DELETE /api/rooms/{id}/membership`
- stats: `GET /api/stats/me`, `GET /api/stats/leaderboard[?room_id=]`
- every service: `/healthz` (liveness), `/readyz` (readiness), `/api/<service>/docs` (generated API page)
- every response: `X-Served-By: <pod name>`

## Data

PostgreSQL: one schema per service, one login shared by the services, see `db/init/`.
Cross-service ids (`user_id`, `room_id`, `owner_id`) are logical references with no foreign key.

Redis keys:

| Key | Type | Writer | Purpose | Expiry |
|---|---|---|---|---|
| `focus-events` | stream | focus | session events; groups `rooms`, `stats` | trimmed ~10k |
| `presence:{room_id}` | sorted set | rooms | user ids scored by session end time | stale entries removed on read |
| `presence:{room_id}:{user_id}` | hash | rooms | name, intention, end time | at session end |
| `lb:week:{YYYY-Www}` | sorted set | stats | global weekly minutes | 14 days |
| `lb:room:{room_id}:week:{YYYY-Www}` | sorted set | stats | room weekly minutes | 14 days |
| `names` | hash | stats | user id to display name | never |

Event fields: `type`, `session_id`, `user_id`, `display_name`, `room_id` (empty when solo), `intention`, `planned_minutes`, `ends_at`, `occurred_at`.

## Key decisions

1. Events, not service-to-service calls: focus never waits on rooms or stats.
2. Tokens verified locally in every service: auth is not on every request's path.
3. One PostgreSQL server, one schema per service: each service owns its tables at one server's cost. Production would add one login role per service so the database enforces the boundary too.
4. Presence in Redis with expiry: no cleanup job, disposable data.
5. Server decides completion from the stored end time: no leaderboard cheating.
6. Polling every 5 s, not WebSockets: stateless requests survive pod kills.
7. nginx gateway behind one LoadBalancer Service: same routing locally and on GKE.

Known limits: single-replica PostgreSQL and Redis. Production fix: Cloud SQL HA and Memorystore.
