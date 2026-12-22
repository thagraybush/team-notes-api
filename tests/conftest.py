import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import repo
from app.db import DEMO_TEAMS, DEMO_TOKENS, DEMO_USERS, connect, utc_now, write_transaction
from app.main import create_app


@pytest.fixture
def db_path(tmp_path) -> str:
    return str(tmp_path / "notes.db")


@pytest.fixture
def client(db_path) -> Iterator[TestClient]:
    # The context manager runs the app's startup, which creates the schema and seeds.
    with TestClient(create_app(db_path)) as test_client:
        yield test_client


@pytest.fixture
def headers() -> dict[str, dict[str, str]]:
    return {name: {"Authorization": f"Bearer {token}"} for name, token in DEMO_TOKENS.items()}


@pytest.fixture
def make_note(client, headers) -> Callable[..., dict]:
    def make(owner: str = "ann", title: str = "A note", body: str = "Some text") -> dict:
        response = client.post(
            "/v1/notes", json={"title": title, "body": body}, headers=headers[owner]
        )
        assert response.status_code == 201, response.text
        return response.json()

    return make


@pytest.fixture
def grant_team(db_path) -> Callable[[str, str, str], None]:
    """Insert a team grant directly. The grants API arrives in slice 3."""

    def grant(note_id: str, team: str, role: str) -> None:
        now = utc_now()
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute(
                "INSERT INTO grants (id, note_id, team_id, role, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), note_id, DEMO_TEAMS[team], role, now, now),
            )

    return grant


@pytest.fixture
def revoke_and_save_mid_request(db_path, monkeypatch) -> Callable[[str, str], None]:
    """Set up the next request so that, right after its role check, another connection removes
    a team's grant on the note and then saves version 2 as ann, as two other requests could."""

    def arm(note_id: str, team: str) -> None:
        role_check = repo.roles_on_note

        def role_check_then_change(*args):
            roles = role_check(*args)
            monkeypatch.setattr(repo, "roles_on_note", role_check)
            other = connect(db_path)
            try:
                with write_transaction(other):
                    other.execute(
                        "DELETE FROM grants WHERE note_id = ? AND team_id = ?",
                        (note_id, DEMO_TEAMS[team]),
                    )
                    assert repo.update_note(other, note_id, 1, DEMO_USERS["ann"], None, "after")
            finally:
                other.close()
            return roles

        monkeypatch.setattr(repo, "roles_on_note", role_check_then_change)

    return arm


@pytest.fixture
def soft_delete(client, headers) -> Callable[..., None]:
    """Delete a note through the API, as its owner, with its current ETag."""

    def delete(note_id: str, owner: str = "ann") -> None:
        etag = client.get(f"/v1/notes/{note_id}", headers=headers[owner]).headers["ETag"]
        response = client.delete(
            f"/v1/notes/{note_id}", headers={**headers[owner], "If-Match": etag}
        )
        assert response.status_code == 204, response.text

    return delete
