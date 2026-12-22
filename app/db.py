import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import Request

BUSY_TIMEOUT_SECONDS = 5.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS teams (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memberships (
    user_id TEXT NOT NULL REFERENCES users (id),
    team_id TEXT NOT NULL REFERENCES teams (id),
    PRIMARY KEY (user_id, team_id)
);
CREATE TABLE IF NOT EXISTS tokens (
    token_sha256 TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id),
    label TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    created_by TEXT NOT NULL REFERENCES users (id),
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL REFERENCES users (id),
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS note_versions (
    note_id TEXT NOT NULL REFERENCES notes (id),
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    saved_by TEXT NOT NULL REFERENCES users (id),
    saved_at TEXT NOT NULL,
    PRIMARY KEY (note_id, version)
);
CREATE TABLE IF NOT EXISTS grants (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes (id),
    user_id TEXT REFERENCES users (id),
    team_id TEXT REFERENCES teams (id),
    role TEXT NOT NULL CHECK (role IN ('viewer', 'editor', 'owner')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK ((user_id IS NULL) != (team_id IS NULL)),
    UNIQUE (note_id, user_id),
    UNIQUE (note_id, team_id)
);
CREATE INDEX IF NOT EXISTS grants_by_user ON grants (user_id, note_id);
CREATE INDEX IF NOT EXISTS grants_by_team ON grants (team_id, note_id);
"""

# Demo data only. These tokens are published in the README and grant nothing outside a
# local demo database. In production, users and teams come from the identity provider.
DEMO_USERS = {
    "ann": "ac54d9e9-5d56-47d4-b797-b6d7e7f8b611",
    "bob": "8e3f558f-6da7-49b9-9433-cce13c973bda",
    "cat": "963bd0c3-2032-4cef-87ed-dca0366b7026",
    "dan": "4343e2d7-f664-4b97-a2c5-d43bbf6a1bcb",
}
DEMO_TEAMS = {
    "alpha": "3a2abb2c-f4ee-451e-bc2c-9b15d035165c",
    "beta": "0bdb4fb8-577c-47bb-b48f-6512ac6824ef",
}
DEMO_MEMBERSHIPS = [("ann", "alpha"), ("bob", "alpha"), ("bob", "beta"), ("cat", "beta")]
DEMO_TOKENS = {name: f"demo-token-{name}" for name in DEMO_USERS}


def utc_now() -> str:
    # Fixed width (microseconds, +00:00), so text order is time order for keyset paging.
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def connect(db_path: str) -> sqlite3.Connection:
    # isolation_level=None: no implicit transactions, so write_transaction() decides when
    # the write lock is taken.
    conn = sqlite3.connect(
        db_path, timeout=BUSY_TIMEOUT_SECONDS, check_same_thread=False, isolation_level=None
    )
    conn.row_factory = sqlite3.Row
    # These settings last only for this connection, so every connection sets them.
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


@contextmanager
def write_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    # IMMEDIATE takes the write lock before anything is read, so a check and the write it
    # guards can't interleave with another writer; a second writer waits on the busy timeout.
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


@contextmanager
def read_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    # In WAL mode every read in one transaction sees the database as it was at the first read,
    # so a role check and the read it allows see the same moment. Without it, a grant removed
    # and a save made between the two would show that save to someone who had lost access.
    conn.execute("BEGIN")
    try:
        yield conn
    finally:
        conn.execute("ROLLBACK")  # Nothing was written; this only ends the snapshot.


def init_db(db_path: str) -> None:
    conn = connect(db_path)
    try:
        # WAL is stored in the database file, so setting it here covers a new database.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _seed_if_empty(conn)
    finally:
        conn.close()


def _seed_if_empty(conn: sqlite3.Connection) -> None:
    with write_transaction(conn):
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return
        now = utc_now()
        conn.executemany(
            "INSERT INTO users (id, name, created_at) VALUES (?, ?, ?)",
            [(user_id, name, now) for name, user_id in DEMO_USERS.items()],
        )
        conn.executemany(
            "INSERT INTO teams (id, name, created_at) VALUES (?, ?, ?)",
            [(team_id, name, now) for name, team_id in DEMO_TEAMS.items()],
        )
        conn.executemany(
            "INSERT INTO memberships (user_id, team_id) VALUES (?, ?)",
            [(DEMO_USERS[user], DEMO_TEAMS[team]) for user, team in DEMO_MEMBERSHIPS],
        )
        conn.executemany(
            "INSERT INTO tokens (token_sha256, user_id, label, created_at) VALUES (?, ?, ?, ?)",
            [
                (token_digest(token), DEMO_USERS[name], "demo", now)
                for name, token in DEMO_TOKENS.items()
            ],
        )


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = connect(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()
