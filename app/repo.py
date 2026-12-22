"""All SQL. Parameterized only.

Writes run inside db.write_transaction(), opened by the route, so the policy check and the
write it allows share one transaction and one write lock.
"""

import sqlite3
import uuid

from app.db import utc_now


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
    conn.execute(
        "INSERT INTO notes (id, title, body, version, created_by, created_at,"
        " updated_by, updated_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)",
        (note_id, title, body, user_id, now, user_id, now),
    )
    _save_version(conn, note_id)
    conn.execute(
        "INSERT INTO grants (id, note_id, user_id, role, created_at, updated_at)"
        " VALUES (?, ?, ?, 'owner', ?, ?)",
        (str(uuid.uuid4()), note_id, user_id, now, now),
    )
    return get_note(conn, note_id)


def update_note(
    conn: sqlite3.Connection,
    note_id: str,
    expected_version: int | None,
    user_id: str,
    title: str | None,
    body: str | None,
) -> bool:
    """Save the change as the next version, only if the note is still at expected_version.

    The version check is in the UPDATE itself, so of two saves based on the same version
    exactly one changes a row (R12). None for title or body keeps it; None for
    expected_version matches nothing.
    """
    changed = conn.execute(
        "UPDATE notes SET title = coalesce(?, title), body = coalesce(?, body),"
        " version = version + 1, updated_by = ?, updated_at = ?"
        " WHERE id = ? AND version = ? AND deleted_at IS NULL",
        (title, body, user_id, utc_now(), note_id, expected_version),
    ).rowcount
    if changed:
        _save_version(conn, note_id)
    return changed == 1


def delete_note(conn: sqlite3.Connection, note_id: str, expected_version: int | None) -> bool:
    """Mark the note deleted, only if it is still at expected_version. Its history stays."""
    return (
        conn.execute(
            "UPDATE notes SET deleted_at = ?"
            " WHERE id = ? AND version = ? AND deleted_at IS NULL",
            (utc_now(), note_id, expected_version),
        ).rowcount
        == 1
    )


def _save_version(conn: sqlite3.Connection, note_id: str) -> None:
    # Copied from the row just written, so a history entry always matches what was saved.
    conn.execute(
        "INSERT INTO note_versions (note_id, version, title, body, saved_by, saved_at)"
        " SELECT id, version, title, body, updated_by, updated_at FROM notes WHERE id = ?",
        (note_id,),
    )


def get_note(conn: sqlite3.Connection, note_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, title, body, version, created_by, created_at, updated_by, updated_at"
        " FROM notes WHERE id = ? AND deleted_at IS NULL",
        (note_id,),
    ).fetchone()


def _like_literal(text: str) -> str:
    # Escaped so that a %, _ or \ the user typed matches itself, not any text.
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_notes(
    conn: sqlite3.Connection,
    user_id: str,
    after: tuple[str, str] | None,
    limit: int,
    contains: str | None,
) -> list[sqlite3.Row]:
    """The user's readable notes, newest first, starting after the (created_at, id) key.

    Any grant lists the note. That matches app/policy.py only while every role may read, which
    tests/test_policy.py::test_every_role_can_read pins (DECISIONS row 19). With `contains`,
    only notes whose title or body holds that text; LIKE ignores case for ASCII letters only
    (DECISIONS row 32).
    """
    after_created, after_id = after if after else (None, None)
    pattern = None if contains is None else "%" + _like_literal(contains) + "%"
    return conn.execute(
        "SELECT id, title, version, created_by, created_at, updated_by, updated_at"
        " FROM notes"
        " WHERE deleted_at IS NULL"
        " AND id IN (SELECT note_id FROM grants WHERE user_id = ?"
        "            UNION"
        "            SELECT g.note_id FROM grants g"
        "            JOIN memberships m ON m.team_id = g.team_id WHERE m.user_id = ?)"
        " AND (? IS NULL OR (created_at, id) < (?, ?))"
        " AND (? IS NULL OR title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\')"
        " ORDER BY created_at DESC, id DESC"
        " LIMIT ?",
        (user_id, user_id, after_created, after_created, after_id)
        + (pattern, pattern, pattern, limit),
    ).fetchall()


def list_versions(
    conn: sqlite3.Connection, note_id: str, before: int | None, limit: int
) -> list[sqlite3.Row]:
    """A note's saved versions, newest first, starting below the `before` version.

    The caller's role check, in the same read transaction, already found the note, so
    deleted_at isn't checked again here.
    """
    return conn.execute(
        "SELECT version, title, body, saved_by, saved_at FROM note_versions"
        " WHERE note_id = ? AND (? IS NULL OR version < ?)"
        " ORDER BY version DESC"
        " LIMIT ?",
        (note_id, before, before, limit),
    ).fetchall()


def list_grants(conn: sqlite3.Connection, note_id: str) -> list[sqlite3.Row]:
    """Every grant on the note, oldest first. Not paged (DECISIONS row 18)."""
    return conn.execute(
        "SELECT CASE WHEN user_id IS NULL THEN 'team' ELSE 'user' END AS type,"
        " coalesce(user_id, team_id) AS id, role, created_at, updated_at"
        " FROM grants WHERE note_id = ? ORDER BY created_at, grants.id",
        (note_id,),
    ).fetchall()


def get_grant(
    conn: sqlite3.Connection, note_id: str, user_id: str | None, team_id: str | None
) -> sqlite3.Row | None:
    """The grant naming this user or this team (the other is None) on the note."""
    # IS, not =, so the None side matches the grant's NULL column.
    return conn.execute(
        "SELECT grants.id AS grant_id,"
        " CASE WHEN user_id IS NULL THEN 'team' ELSE 'user' END AS type,"
        " coalesce(user_id, team_id) AS id, role, created_at, updated_at"
        " FROM grants WHERE note_id = ? AND user_id IS ? AND team_id IS ?",
        (note_id, user_id, team_id),
    ).fetchone()


def grantee_exists(conn: sqlite3.Connection, user_id: str | None, team_id: str | None) -> bool:
    # A None ID compares as NULL, which matches no row.
    return conn.execute(
        "SELECT EXISTS (SELECT 1 FROM users WHERE id = ?)"
        " OR EXISTS (SELECT 1 FROM teams WHERE id = ?)",
        (user_id, team_id),
    ).fetchone()[0] == 1


def owner_grants(conn: sqlite3.Connection, note_id: str) -> int:
    return conn.execute(
        "SELECT count(*) FROM grants WHERE note_id = ? AND role = 'owner'", (note_id,)
    ).fetchone()[0]


def set_grant(
    conn: sqlite3.Connection,
    note_id: str,
    user_id: str | None,
    team_id: str | None,
    role: str,
    current: sqlite3.Row | None,
) -> None:
    """Create the grant, or change the role of `current`. The same role again changes nothing,
    not even updated_at, so a repeated PUT gives the same result."""
    now = utc_now()
    if current is None:
        conn.execute(
            "INSERT INTO grants (id, note_id, user_id, team_id, role, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), note_id, user_id, team_id, role, now, now),
        )
    else:
        conn.execute(
            "UPDATE grants SET role = ?, updated_at = ? WHERE id = ? AND role != ?",
            (role, now, current["grant_id"], role),
        )


def delete_grant(conn: sqlite3.Connection, grant_id: str) -> None:
    conn.execute("DELETE FROM grants WHERE id = ?", (grant_id,))
