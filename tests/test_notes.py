import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import repo
from app.db import DEMO_USERS, connect
from app.main import create_app


def test_create_returns_note_version_1_etag_and_location(client, headers, db_path):
    response = client.post(
        "/v1/notes", json={"title": "Plan", "body": "Line one"}, headers=headers["ann"]
    )
    assert response.status_code == 201
    note = response.json()
    assert note["title"] == "Plan"
    assert note["body"] == "Line one"
    assert note["version"] == 1
    assert note["created_by"] == note["updated_by"] == DEMO_USERS["ann"]
    assert response.headers["ETag"] == '"1"'
    assert response.headers["Location"] == f"/v1/notes/{note['id']}"

    with closing(sqlite3.connect(db_path)) as conn:
        grants = conn.execute(
            "SELECT user_id, team_id, role FROM grants WHERE note_id = ?", (note["id"],)
        ).fetchall()
        versions = conn.execute(
            "SELECT version, title, body, saved_by FROM note_versions WHERE note_id = ?",
            (note["id"],),
        ).fetchall()
    assert grants == [(DEMO_USERS["ann"], None, "owner")]
    assert versions == [(1, "Plan", "Line one", DEMO_USERS["ann"])]


def test_ids_are_uuid4_and_times_are_utc(make_note):
    note = make_note()
    assert uuid.UUID(note["id"]).version == 4
    for field in ("created_at", "updated_at"):
        assert datetime.fromisoformat(note[field]).utcoffset() == timedelta(0)


def test_body_defaults_to_empty(client, headers):
    response = client.post("/v1/notes", json={"title": "Only a title"}, headers=headers["ann"])
    assert response.status_code == 201
    assert response.json()["body"] == ""


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"body": "no title"},
        {"title": ""},
        {"title": "x" * 201},
        {"title": "ok", "body": "x" * 100_001},
        {"title": 5},
        {"title": "ok", "version": 7},
    ],
)
def test_invalid_note_is_422(client, headers, payload):
    response = client.post("/v1/notes", json=payload, headers=headers["ann"])
    assert response.status_code == 422
    assert response.headers["Content-Type"] == "application/problem+json"


def test_largest_valid_note_is_accepted(client, headers):
    payload = {"title": "x" * 200, "body": "y" * 100_000}
    assert client.post("/v1/notes", json=payload, headers=headers["ann"]).status_code == 201


def test_owner_can_fetch_with_etag(client, headers, make_note):
    note = make_note()
    response = client.get(f"/v1/notes/{note['id']}", headers=headers["ann"])
    assert response.status_code == 200
    assert response.json() == note
    assert response.headers["ETag"] == '"1"'


@pytest.mark.parametrize("other", ["bob", "cat", "dan"])
def test_no_grant_looks_exactly_like_no_note(client, headers, make_note, other):
    note = make_note("ann")
    hidden = client.get(f"/v1/notes/{note['id']}", headers=headers[other])
    missing = client.get(f"/v1/notes/{uuid.uuid4()}", headers=headers[other])
    malformed = client.get("/v1/notes/not-a-uuid", headers=headers[other])
    for response in (hidden, missing, malformed):
        assert response.status_code == 404
        assert response.headers["Content-Type"] == "application/problem+json"
        assert "ETag" not in response.headers
    assert hidden.json() == missing.json() == malformed.json()


def test_deleted_note_looks_exactly_like_no_note(
    client, headers, make_note, soft_delete, db_path
):
    note = make_note("ann")
    soft_delete(note["id"])
    deleted = client.get(f"/v1/notes/{note['id']}", headers=headers["ann"])
    missing = client.get(f"/v1/notes/{uuid.uuid4()}", headers=headers["ann"])
    assert deleted.status_code == 404
    assert deleted.json() == missing.json()
    # Every later action on a note starts from this role lookup, so it must see no role.
    with closing(connect(db_path)) as conn:
        assert repo.roles_on_note(conn, note["id"], DEMO_USERS["ann"]) == []


def test_team_grant_lets_members_read_and_no_one_else(client, headers, make_note, grant_team):
    note = make_note("ann")
    grant_team(note["id"], "beta", "viewer")
    assert client.get(f"/v1/notes/{note['id']}", headers=headers["bob"]).status_code == 200
    assert client.get(f"/v1/notes/{note['id']}", headers=headers["cat"]).status_code == 200
    assert client.get(f"/v1/notes/{note['id']}", headers=headers["dan"]).status_code == 404


def test_saved_note_survives_a_restart(db_path, headers):
    with TestClient(create_app(db_path)) as first:
        created = first.post(
            "/v1/notes", json={"title": "Durable", "body": "Still here"}, headers=headers["ann"]
        ).json()
    with TestClient(create_app(db_path)) as second:
        response = second.get(f"/v1/notes/{created['id']}", headers=headers["ann"])
    assert response.status_code == 200
    assert response.json() == created
