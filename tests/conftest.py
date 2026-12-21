import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.db import DEMO_TEAMS, DEMO_TOKENS, utc_now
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
def soft_delete(db_path) -> Callable[[str], None]:
    """Mark a note deleted directly. The delete endpoint arrives in slice 2."""

    def delete(note_id: str) -> None:
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute("UPDATE notes SET deleted_at = ? WHERE id = ?", (utc_now(), note_id))

    return delete
