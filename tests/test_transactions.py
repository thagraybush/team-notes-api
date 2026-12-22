import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import create_app


# A trigger makes the database itself refuse the insert, partway through the request's writes:
# the failure a missing transaction would turn into a half-done write.
REFUSE_INSERTS = {
    "note_versions": "CREATE TRIGGER refuse_versions BEFORE INSERT ON note_versions"
    " BEGIN SELECT RAISE(ABORT, 'forced failure'); END",
    "grants": "CREATE TRIGGER refuse_grants BEFORE INSERT ON grants"
    " BEGIN SELECT RAISE(ABORT, 'forced failure'); END",
}


def fail_inserts_into(db_path: str, table: str) -> None:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(REFUSE_INSERTS[table])


def one_row(db_path: str, sql: str, *params) -> tuple:
    with closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(sql, params).fetchone()


def test_a_save_that_fails_partway_leaves_the_note_as_it_was(
    client, headers, make_note, db_path
):
    note = make_note("ann", body="v1")
    fail_inserts_into(db_path, "note_versions")
    with pytest.raises(sqlite3.IntegrityError):
        client.patch(
            f"/v1/notes/{note['id']}",
            json={"body": "v2"},
            headers={**headers["ann"], "If-Match": '"1"'},
        )
    assert one_row(
        db_path,
        "SELECT version, body, (SELECT count(*) FROM note_versions WHERE note_id = id)"
        " FROM notes WHERE id = ?",
        note["id"],
    ) == (1, "v1", 1)


def test_a_create_that_fails_partway_leaves_no_note(client, headers, db_path):
    fail_inserts_into(db_path, "grants")
    with pytest.raises(sqlite3.IntegrityError):
        client.post("/v1/notes", json={"title": "T", "body": "b"}, headers=headers["ann"])
    assert one_row(
        db_path, "SELECT (SELECT count(*) FROM notes), (SELECT count(*) FROM note_versions)"
    ) == (0, 0)


def test_a_delete_survives_a_restart(db_path, headers):
    with TestClient(create_app(db_path)) as first:
        note = first.post("/v1/notes", json={"title": "T", "body": "b"}, headers=headers["ann"])
        note_id = note.json()["id"]
        deleted = first.delete(
            f"/v1/notes/{note_id}", headers={**headers["ann"], "If-Match": '"1"'}
        )
        assert deleted.status_code == 204
    with TestClient(create_app(db_path)) as second:
        assert second.get(f"/v1/notes/{note_id}", headers=headers["ann"]).status_code == 404
    deleted_at = one_row(db_path, "SELECT deleted_at FROM notes WHERE id = ?", note_id)
    assert deleted_at[0] is not None


def test_a_connection_has_the_durability_and_integrity_settings(client, db_path):
    # The restart tests reopen the file in the same process, so they can't tell FULL from OFF;
    # these settings, and R20's durability with them, are pinned here (row 11).
    with closing(connect(db_path)) as conn:
        settings = [
            conn.execute("PRAGMA synchronous").fetchone()[0],
            conn.execute("PRAGMA foreign_keys").fetchone()[0],
            conn.execute("PRAGMA journal_mode").fetchone()[0],
            conn.execute("PRAGMA busy_timeout").fetchone()[0],
        ]
    assert settings == [2, 1, "wal", 5000]
