"""The queue file's schema, as forward-only migrations (AGENTS.md, Principle 1.4). Entry i takes the file from
`user_version` i to i + 1. A shipped entry is never edited; a schema change appends one.

The file also holds the `journal` table and the `audit` view over it, which the Order Assistant's journal consumer
writes and reads (ADR-0021 "Journal"): one file, one schema version, so the operator's query keeps its file name. The
queue itself never touches them after the migration.
"""

from __future__ import annotations

import sqlite3

_V1 = """
CREATE TABLE events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  channel TEXT NOT NULL,
  id TEXT NOT NULL,
  source TEXT NOT NULL,
  type TEXT NOT NULL,
  time TEXT,
  subject TEXT,
  traceparent TEXT,
  data TEXT,
  state TEXT NOT NULL CHECK (state IN ('queued', 'processing', 'settled', 'closed')),
  attempts INTEGER NOT NULL DEFAULT 0,
  not_before REAL NOT NULL DEFAULT 0,
  line TEXT,
  sent INTEGER NOT NULL DEFAULT 0,
  status TEXT,
  reason TEXT,
  order_id TEXT,
  put_at REAL NOT NULL,
  settled_at REAL,
  closed_at REAL,
  UNIQUE (channel, id)
);
CREATE INDEX events_state ON events (state, channel, seq);
CREATE VIEW audit AS
  SELECT channel, id AS key, time AS sent_at, reason, status,
         strftime('%Y-%m-%dT%H:%M:%S+00:00', settled_at, 'unixepoch') AS recorded_at
  FROM events WHERE status IS NOT NULL AND status <> 'done';
"""

# The outcome's answer for the source (voice: the PATCH `result`), as JSON; erased on close.
_V2 = """
ALTER TABLE events ADD COLUMN result TEXT;
"""

# Version 3 (ADR-0021): the generic event queue, and the journal that keeps the outcomes.
_V3_TABLES = """
DROP VIEW audit;
ALTER TABLE events RENAME TO events_v2;
CREATE TABLE event (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  queue TEXT NOT NULL,
  source TEXT NOT NULL,
  id TEXT NOT NULL,
  type TEXT NOT NULL,
  time TEXT,
  subject TEXT,
  traceparent TEXT,
  replyto TEXT,
  data TEXT,
  state TEXT NOT NULL CHECK (state IN ('ready', 'inflight', 'done')),
  attempts INTEGER NOT NULL DEFAULT 0,
  cut_off INTEGER NOT NULL DEFAULT 0,
  receipt INTEGER NOT NULL DEFAULT 0,
  not_before REAL NOT NULL DEFAULT 0,
  checkpoint TEXT,
  enqueued_at REAL NOT NULL,
  done_at REAL,
  UNIQUE (queue, source, id)
);
CREATE INDEX event_open ON event (queue, state, seq);
CREATE INDEX event_done ON event (done_at) WHERE state = 'done';
CREATE TABLE journal (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  channel TEXT NOT NULL,
  key TEXT NOT NULL,
  sent_at TEXT,
  status TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  order_id TEXT,
  recorded_at REAL NOT NULL,
  UNIQUE (channel, key)
);
CREATE VIEW audit AS
  SELECT channel, key, sent_at, reason, status,
         strftime('%Y-%m-%dT%H:%M:%S+00:00', recorded_at, 'unixepoch') AS recorded_at
  FROM journal WHERE status <> 'done';
"""

# An input still open stays open in `inbox.<channel>`, its stored line as the checkpoint. A finished input is `done` if
# it is within the retention period, with its text erased. Every outcome becomes a journal row. A voice outcome whose
# channel has not answered the board yet becomes the outcome event in `replies.voice`.
_V3_INPUTS = """
INSERT INTO event (queue, source, id, type, time, subject, traceparent, data, state, attempts, not_before,
                   checkpoint, enqueued_at, done_at)
SELECT 'inbox.' || channel, source, id, type, time, subject, traceparent,
       CASE WHEN state IN ('queued', 'processing') THEN data END,
       CASE state WHEN 'queued' THEN 'ready' WHEN 'processing' THEN 'inflight' ELSE 'done' END,
       attempts, not_before,
       CASE WHEN state IN ('queued', 'processing') THEN line END,
       put_at,
       CASE WHEN state IN ('settled', 'closed') THEN COALESCE(closed_at, settled_at, put_at) END
FROM events_v2
WHERE state IN ('queued', 'processing') OR COALESCE(closed_at, settled_at, put_at) >= :cutoff
ORDER BY seq;
INSERT INTO journal (channel, key, sent_at, status, reason, order_id, recorded_at)
SELECT channel, id, time, status, COALESCE(reason, ''), order_id, COALESCE(settled_at, put_at)
FROM events_v2 WHERE status IS NOT NULL ORDER BY seq;
INSERT INTO event (queue, source, id, type, subject, traceparent, data, state, enqueued_at)
SELECT 'replies.voice', '/assistant', source || '|' || id, 'assistant.order.outcome.v1', id, traceparent,
       json_object('channel', channel, 'sent_at', time, 'status', status, 'reason', COALESCE(reason, ''),
                   'order_id', order_id, 'result', json(result)),
       'ready', COALESCE(settled_at, put_at)
FROM events_v2 WHERE channel = 'voice' AND state = 'settled' ORDER BY seq;
DROP TABLE events_v2;
"""


def _v3(db: sqlite3.Connection, now: float, retention_seconds: float) -> None:
    # `executescript` would commit the migration's transaction, so the statements run one by one.
    for statement in _split(_V3_TABLES):
        db.execute(statement)
    for statement in _split(_V3_INPUTS):
        db.execute(statement, {"cutoff": now - retention_seconds} if ":cutoff" in statement else {})


def _split(script: str) -> list[str]:
    """The statements of a script of our own, which holds no `;` inside a statement."""
    return [s.strip() for s in script.split(";\n") if s.strip().rstrip(";")]


# Version 4: the port is a standard queue. An event is waiting or in flight and is deleted when acked: no done events,
# retention, tries, delays or notes, and the same event may be published twice. Whatever waited stays; an event that was
# in flight is ready again.
_V4 = """
DROP INDEX event_open;
DROP INDEX event_done;
ALTER TABLE event RENAME TO event_v3;
CREATE TABLE event (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  queue TEXT NOT NULL,
  source TEXT NOT NULL,
  id TEXT NOT NULL,
  type TEXT NOT NULL,
  time TEXT,
  subject TEXT,
  traceparent TEXT,
  replyto TEXT,
  data TEXT,
  inflight INTEGER NOT NULL DEFAULT 0,
  deliveries INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX event_queue ON event (queue, seq);
INSERT INTO event (seq, queue, source, id, type, time, subject, traceparent, replyto, data)
SELECT seq, queue, source, id, type, time, subject, traceparent, replyto, data
FROM event_v3 WHERE state <> 'done' ORDER BY seq;
DROP TABLE event_v3;
"""


def _v4(db: sqlite3.Connection) -> None:
    for statement in _split(_V4):
        db.execute(statement)


# Version 5: an event keeps the attributes the queue does not name (CloudEvents extensions) as one JSON object.
_V5 = "ALTER TABLE event ADD COLUMN extensions TEXT;"


def _v5(db: sqlite3.Connection) -> None:
    db.execute(_V5)


# Version 6: a delivery is told from a later one by the adapter, in memory, so the counter behind the receipt goes.
_V6 = "ALTER TABLE event DROP COLUMN deliveries;"


def _v6(db: sqlite3.Connection) -> None:
    db.execute(_V6)


SCHEMA_VERSION = 6
