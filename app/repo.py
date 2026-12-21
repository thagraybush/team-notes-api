"""All SQL. Parameterized only."""

import sqlite3
import uuid

from app.db import utc_now, write_transaction


def user_by_token_digest(conn: sqlite3.Connection, digest: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT u.id, u.name FROM tokens t JOIN users u ON u.id = t.user_id"
        " WHERE t.token_sha256 = ?",
        (digest,),
    ).fetchone()


def roles_on_note(conn: sqlite3.Connection, note_id: str, user_id: str) -> list[str]:
    """Roles from every grant naming the user or one of their teams. Empty if the note is
    deleted or doesn't exist."""
    rows = conn.execute(
        "SELECT g.role FROM grants g JOIN notes n ON n.id = g.note_id"
        " WHERE g.note_id = ? AND n.deleted_at IS NULL"
        " AND (g.user_id = ?"
        "      OR g.team_id IN (SELECT team_id FROM memberships WHERE user_id = ?))",
        (note_id, user_id, user_id),
    ).fetchall()
    return [row["role"] for row in rows]


def create_note(conn: sqlite3.Connection, user_id: str, title: str, body: str) -> sqlite3.Row:
    note_id = str(uuid.uuid4())
    now = utc_now()
    with write_transaction(conn):
        conn.execute(
            "INSERT INTO notes (id, title, body, version, created_by, created_at,"
            " updated_by, updated_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)",
            (note_id, title, body, user_id, now, user_id, now),
        )
        conn.execute(
            "INSERT INTO note_versions (note_id, version, title, body, saved_by, saved_at)"
            " VALUES (?, 1, ?, ?, ?, ?)",
            (note_id, title, body, user_id, now),
        )
        conn.execute(
            "INSERT INTO grants (id, note_id, user_id, role, created_at, updated_at)"
            " VALUES (?, ?, ?, 'owner', ?, ?)",
            (str(uuid.uuid4()), note_id, user_id, now, now),
        )
    return get_note(conn, note_id)


def get_note(conn: sqlite3.Connection, note_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, title, body, version, created_by, created_at, updated_by, updated_at"
        " FROM notes WHERE id = ? AND deleted_at IS NULL",
        (note_id,),
    ).fetchone()


def list_notes(
    conn: sqlite3.Connection, user_id: str, after: tuple[str, str] | None, limit: int
) -> list[sqlite3.Row]:
    """The user's readable notes, newest first, starting after the (created_at, id) key.

    Any grant lists the note. That matches app/policy.py only while every role may read, which
    tests/test_policy.py::test_every_role_can_read pins (DECISIONS row 19).
    """
    after_created, after_id = after if after else (None, None)
    return conn.execute(
        "SELECT id, title, version, created_by, created_at, updated_by, updated_at"
        " FROM notes"
        " WHERE deleted_at IS NULL"
        " AND id IN (SELECT note_id FROM grants WHERE user_id = ?"
        "            UNION"
        "            SELECT g.note_id FROM grants g"
        "            JOIN memberships m ON m.team_id = g.team_id WHERE m.user_id = ?)"
        " AND (? IS NULL OR (created_at, id) < (?, ?))"
        " ORDER BY created_at DESC, id DESC"
        " LIMIT ?",
        (user_id, user_id, after_created, after_created, after_id, limit),
    ).fetchall()
