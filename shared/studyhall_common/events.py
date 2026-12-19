"""The Redis stream that connects the services.

focus publishes one entry per session change. rooms and stats each read the
stream through their own consumer group, so every group sees every event, and
inside a group each event goes to exactly one replica.
"""
import logging
import threading
import time
from datetime import datetime, timezone

import redis

STREAM = "focus-events"
log = logging.getLogger("studyhall.events")


def publish(r: redis.Redis, event_type: str, **fields) -> str:
    """Append one event to the stream and return its id."""
    entry = {"type": event_type, "occurred_at": datetime.now(timezone.utc).isoformat()}
    # Redis stream fields are strings; None becomes "" (for example a solo session's room_id).
    entry.update({k: "" if v is None else str(v) for k, v in fields.items()})
    # maxlen with approximate=True trims old entries cheaply so the stream can't grow forever.
    return r.xadd(STREAM, entry, maxlen=10_000, approximate=True)


def run_consumer(r: redis.Redis, group: str, name: str, handler) -> None:
    """Start a background thread that calls handler(event_id, fields) for every
    event this replica receives. daemon=True: the thread ends with the process."""
    threading.Thread(target=_consume_forever, args=(r, group, name, handler), daemon=True).start()


def _consume_forever(r: redis.Redis, group: str, name: str, handler) -> None:
    while True:
        try:
            # Create the group once. id="0": a new group starts at the beginning of
            # the stream. mkstream: create the stream if focus hasn't written yet.
            try:
                r.xgroup_create(STREAM, group, id="0", mkstream=True)
            except redis.ResponseError:
                pass                              # the group exists already

            # 1. Recovery: an event handed out more than 30 s ago and never
            #    acknowledged belongs to a replica that crashed (or a handler that
            #    failed). Take it over and process it again.
            _next, claimed, *_ = r.xautoclaim(STREAM, group, name, min_idle_time=30_000)

            # 2. New events. ">" means never delivered to anyone in this group.
            #    block=5000 waits up to 5 s for something to arrive.
            new = r.xreadgroup(group, name, {STREAM: ">"}, count=50, block=5000)
            for _stream, entries in new:
                claimed += entries

            for event_id, fields in claimed:
                handler(event_id, fields)
                r.xack(STREAM, group, event_id)   # acknowledge only after it worked
        except Exception:
            # Redis down or a handler failed: the unacknowledged event stays
            # pending, and step 1 retries it later.
            log.exception("consumer error, retrying in 2 s")
            time.sleep(2)
