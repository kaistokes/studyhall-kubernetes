-- Schemas and tables for every service. The postgres image runs this file
-- once, and only when the data volume is empty (the very first start).
-- One schema per service: each service's tables live in their own namespace,
-- and no service reads another's schema (they share data through events).

CREATE SCHEMA auth;
CREATE SCHEMA focus;
CREATE SCHEMA rooms;
CREATE SCHEMA stats;

-- auth ---------------------------------------------------------------
CREATE TABLE auth.users (
    id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    username      text        NOT NULL UNIQUE CHECK (username = lower(username)),
    display_name  text        NOT NULL,
    password_hash text        NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- focus --------------------------------------------------------------
CREATE TABLE focus.sessions (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid        NOT NULL,   -- logical reference to auth.users
    room_id         uuid,                   -- logical reference to rooms.rooms
    intention       text        NOT NULL,
    planned_minutes int         NOT NULL CHECK (planned_minutes BETWEEN 1 AND 120),
    status          text        NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'completed', 'abandoned')),
    started_at      timestamptz NOT NULL DEFAULT now(),
    ends_at         timestamptz NOT NULL,
    finished_at     timestamptz
);
-- At most one active session per user, enforced by the database itself.
CREATE UNIQUE INDEX one_active_session_per_user
    ON focus.sessions (user_id) WHERE status = 'active';
CREATE INDEX sessions_by_user_newest ON focus.sessions (user_id, started_at DESC);

-- rooms --------------------------------------------------------------
CREATE TABLE rooms.rooms (
    id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    name       text        NOT NULL,
    code       char(6)     NOT NULL UNIQUE,
    owner_id   uuid        NOT NULL,        -- logical reference to auth.users
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE rooms.members (
    room_id      uuid        NOT NULL REFERENCES rooms.rooms (id) ON DELETE CASCADE,
    user_id      uuid        NOT NULL,      -- logical reference to auth.users
    display_name text        NOT NULL,
    joined_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (room_id, user_id)
);
CREATE INDEX members_by_user ON rooms.members (user_id);

-- stats --------------------------------------------------------------
CREATE TABLE stats.daily_totals (
    user_id  uuid NOT NULL,                 -- logical reference to auth.users
    day      date NOT NULL,                 -- calendar day in Brisbane time
    minutes  int  NOT NULL DEFAULT 0,
    sessions int  NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
CREATE TABLE stats.processed_events (
    event_id     text        PRIMARY KEY,   -- the Redis stream entry id
    processed_at timestamptz NOT NULL DEFAULT now()
);
