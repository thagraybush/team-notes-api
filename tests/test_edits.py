import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.db import DEMO_USERS
from app.main import create_app


def save(client, headers, note_id, payload, if_match=None):
    extra = {} if if_match is None else {"If-Match": if_match}
    return client.patch(f"/v1/notes/{note_id}", json=payload, headers={**headers, **extra})


def remove(client, headers, note_id, if_match=None):
    extra = {} if if_match is None else {"If-Match": if_match}
    return client.delete(f"/v1/notes/{note_id}", headers={**headers, **extra})


def history_rows(db_path, note_id):
    with closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(
            "SELECT version, title, body, saved_by FROM note_versions"
            " WHERE note_id = ? ORDER BY version",
            (note_id,),
        ).fetchall()


def assert_problem(response, status):
    assert response.status_code == status, response.text
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.json()["status"] == status


def test_save_with_current_etag_makes_the_next_version(
    client, headers, make_note, grant_team, db_path
):
    note = make_note("ann", title="Plan", body="v1")
    grant_team(note["id"], "alpha", "editor")  # bob is in alpha
    response = save(client, headers["bob"], note["id"], {"body": "v2"}, '"1"')
    assert response.status_code == 200
    saved = response.json()
    assert (saved["version"], saved["title"], saved["body"]) == (2, "Plan", "v2")
    assert saved["created_by"] == DEMO_USERS["ann"]
    assert saved["updated_by"] == DEMO_USERS["bob"]
    assert datetime.fromisoformat(saved["updated_at"]) >= datetime.fromisoformat(
        saved["created_at"]
    )
    assert response.headers["ETag"] == '"2"'
    assert history_rows(db_path, note["id"]) == [
        (1, "Plan", "v1", DEMO_USERS["ann"]),
        (2, "Plan", "v2", DEMO_USERS["bob"]),
    ]


def test_a_field_left_out_keeps_its_value(client, headers, make_note):
    note = make_note("ann", title="Plan", body="Text")
    renamed = save(client, headers["ann"], note["id"], {"title": "New"}, '"1"').json()
    assert (renamed["title"], renamed["body"]) == ("New", "Text")
    cleared = save(client, headers["ann"], note["id"], {"body": ""}, '"2"').json()
    assert (cleared["title"], cleared["body"]) == ("New", "")


@pytest.mark.parametrize("if_match", [None, "*", " * "])
def test_save_without_a_version_is_428(client, headers, make_note, if_match, db_path):
    note = make_note()
    assert_problem(save(client, headers["ann"], note["id"], {"body": "x"}, if_match), 428)
    assert len(history_rows(db_path, note["id"])) == 1


@pytest.mark.parametrize(
    "if_match",
    [
        '"2"',
        '"0"',
        '"01"',  # strong comparison: not the same tag as "1"
        'W/"1"',  # a weak tag never matches If-Match
        "1",
        '"1", "2"',  # one tag only (DECISIONS row 22)
        "garbage",
        '"9223372036854775808"',  # 2**63: past SQLite's integers, so never bound
        '"99999999999999999999"',
    ],
)
def test_stale_or_unusable_if_match_is_412_and_changes_nothing(
    client, headers, make_note, if_match, db_path
):
    note = make_note(body="Original")
    response = save(client, headers["ann"], note["id"], {"body": "Lost?"}, if_match)
    assert_problem(response, 412)
    assert response.json()["current_version"] == 1
    assert response.headers["ETag"] == '"1"'
    assert client.get(f"/v1/notes/{note['id']}", headers=headers["ann"]).json() == note
    assert len(history_rows(db_path, note["id"])) == 1


def test_of_two_saves_from_one_version_only_the_first_lands(
    client, headers, make_note, grant_team, db_path
):
    note = make_note("ann", body="v1")
    grant_team(note["id"], "alpha", "editor")
    first = save(client, headers["ann"], note["id"], {"body": "Ann's"}, '"1"')
    second = save(client, headers["bob"], note["id"], {"body": "Bob's"}, '"1"')
    assert first.status_code == 200
    assert_problem(second, 412)
    assert second.json()["current_version"] == 2
    assert second.headers["ETag"] == '"2"'
    assert client.get(f"/v1/notes/{note['id']}", headers=headers["bob"]).json()["body"] == "Ann's"
    assert [row[0] for row in history_rows(db_path, note["id"])] == [1, 2]


def test_of_two_saves_at_once_from_one_version_exactly_one_lands(
    client, headers, make_note, grant_team, db_path
):
    note = make_note("ann")
    grant_team(note["id"], "alpha", "editor")  # bob
    barrier = threading.Barrier(2, timeout=10)

    def save_at_once(user, version):
        barrier.wait()
        return save(client, headers[user], note["id"], {"body": user}, f'"{version}"')

    with ThreadPoolExecutor(max_workers=2) as pool:
        for version in range(1, 21):
            futures = [pool.submit(save_at_once, user, version) for user in ("ann", "bob")]
            responses = [future.result() for future in futures]
            assert sorted(r.status_code for r in responses) == [200, 412], [
                r.text for r in responses
            ]
            loser = next(r for r in responses if r.status_code == 412)
            assert loser.json()["current_version"] == version + 1
    assert [row[0] for row in history_rows(db_path, note["id"])] == list(range(1, 22))


def test_saving_the_same_text_twice_makes_two_versions(client, headers, make_note):
    note = make_note(title="Same", body="Same")
    for version in (2, 3):
        response = save(
            client, headers["ann"], note["id"], {"title": "Same", "body": "Same"},
            f'"{version - 1}"',
        )
        assert response.status_code == 200
        assert response.json()["version"] == version


def test_a_save_changes_only_its_own_note(client, headers, make_note, db_path):
    note = make_note("ann", body="A")
    other = make_note("ann", body="B")  # also at version 1
    assert save(client, headers["ann"], note["id"], {"body": "A2"}, '"1"').status_code == 200
    assert client.get(f"/v1/notes/{other['id']}", headers=headers["ann"]).json() == other
    assert len(history_rows(db_path, other["id"])) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": None},
        {"body": None, "title": "x"},
        {"title": ""},
        {"title": "x" * 201},
        {"body": "x" * 100_001},
        {"title": "x", "version": 5},
    ],
)
def test_invalid_change_is_422(client, headers, make_note, payload):
    note = make_note()
    assert_problem(save(client, headers["ann"], note["id"], payload, '"1"'), 422)


@pytest.mark.parametrize("field", ["title", "body"])
def test_null_is_422_naming_the_field_and_the_docs_say_string(client, headers, make_note, field):
    note = make_note()
    response = save(client, headers["ann"], note["id"], {field: None}, '"1"')
    assert_problem(response, 422)
    assert [error["loc"] for error in response.json()["errors"]] == [["body", field]]
    schema = client.get("/openapi.json").json()["components"]["schemas"]["NoteUpdate"]
    assert schema["properties"][field].get("type") == "string"


def test_invalid_change_is_422_before_any_note_check(client, headers, make_note):
    hidden = make_note("ann")
    for note_id in (hidden["id"], str(uuid.uuid4())):
        assert_problem(save(client, headers["dan"], note_id, {}), 422)


@pytest.mark.parametrize("if_match", [None, '"9"', '"1"'])
def test_viewer_cannot_save_whatever_if_match_says(
    client, headers, make_note, grant_team, if_match
):
    note = make_note("ann")
    grant_team(note["id"], "beta", "viewer")  # cat is in beta
    assert_problem(save(client, headers["cat"], note["id"], {"body": "x"}, if_match), 403)


@pytest.mark.parametrize("if_match", [None, '"1"'])
def test_no_role_gets_404_whatever_if_match_says(client, headers, make_note, if_match):
    note = make_note("ann")
    hidden = save(client, headers["dan"], note["id"], {"body": "x"}, if_match)
    missing = save(client, headers["dan"], str(uuid.uuid4()), {"body": "x"}, if_match)
    assert_problem(hidden, 404)
    assert hidden.json() == missing.json()


def test_another_teams_grant_gives_no_access(client, headers, make_note, grant_team):
    note = make_note("ann")
    grant_team(note["id"], "alpha", "editor")  # cat is only in beta
    unknown = client.get(f"/v1/notes/{uuid.uuid4()}", headers=headers["cat"]).json()
    for response in (
        save(client, headers["cat"], note["id"], {"body": "x"}, '"1"'),
        remove(client, headers["cat"], note["id"], '"1"'),
        client.get(f"/v1/notes/{note['id']}/versions", headers=headers["cat"]),
    ):
        assert_problem(response, 404)
        assert response.json() == unknown
    assert client.get(f"/v1/notes/{note['id']}", headers=headers["ann"]).json() == note


def test_delete_needs_the_current_etag_then_hides_the_note_everywhere(
    client, headers, make_note, grant_team, db_path
):
    note = make_note("ann")
    grant_team(note["id"], "alpha", "viewer")
    url = f"/v1/notes/{note['id']}"

    assert_problem(remove(client, headers["ann"], note["id"]), 428)
    stale = remove(client, headers["ann"], note["id"], '"5"')
    assert_problem(stale, 412)
    assert stale.json()["current_version"] == 1
    assert client.get(url, headers=headers["bob"]).status_code == 200

    deleted = remove(client, headers["ann"], note["id"], '"1"')
    assert deleted.status_code == 204
    assert deleted.content == b""

    unknown = client.get(f"/v1/notes/{uuid.uuid4()}", headers=headers["ann"]).json()
    for user in ("ann", "bob"):
        assert client.get(url, headers=headers[user]).json() == unknown
        assert_problem(save(client, headers[user], note["id"], {"body": "x"}, '"1"'), 404)
        assert_problem(remove(client, headers[user], note["id"], '"1"'), 404)
        assert_problem(client.get(f"{url}/versions", headers=headers[user]), 404)
        listed = client.get("/v1/notes", headers=headers[user]).json()["items"]
        assert note["id"] not in [item["id"] for item in listed]

    with closing(sqlite3.connect(db_path)) as conn:
        (deleted_at,) = conn.execute(
            "SELECT deleted_at FROM notes WHERE id = ?", (note["id"],)
        ).fetchone()
    assert deleted_at is not None  # soft: the row and its history stay
    assert len(history_rows(db_path, note["id"])) == 1


def test_delete_after_a_save_needs_the_new_etag(client, headers, make_note):
    note = make_note("ann")
    save(client, headers["ann"], note["id"], {"body": "v2"}, '"1"')
    stale = remove(client, headers["ann"], note["id"], '"1"')
    assert_problem(stale, 412)
    assert stale.json()["current_version"] == 2
    assert stale.headers["ETag"] == '"2"'
    assert remove(client, headers["ann"], note["id"], '"2"').status_code == 204


def test_a_delete_removes_only_its_own_note(client, headers, make_note):
    note = make_note("ann")
    other = make_note("ann")  # also at version 1
    assert remove(client, headers["ann"], note["id"], '"1"').status_code == 204
    assert client.get(f"/v1/notes/{other['id']}", headers=headers["ann"]).json() == other


@pytest.mark.parametrize("if_match", [None, '"1"'])
@pytest.mark.parametrize(
    "role, user, status", [("editor", "bob", 403), ("viewer", "bob", 403), (None, "dan", 404)]
)
def test_only_an_owner_can_delete(
    client, headers, make_note, grant_team, role, user, status, if_match
):
    note = make_note("ann")
    if role:
        grant_team(note["id"], "alpha", role)
    assert_problem(remove(client, headers[user], note["id"], if_match), status)
    assert client.get(f"/v1/notes/{note['id']}", headers=headers["ann"]).status_code == 200


def test_saved_change_survives_a_restart(db_path, headers):
    with TestClient(create_app(db_path)) as first:
        note = first.post("/v1/notes", json={"title": "T", "body": "v1"}, headers=headers["ann"])
        note_id = note.json()["id"]
        assert save(first, headers["ann"], note_id, {"body": "v2"}, '"1"').status_code == 200
    with TestClient(create_app(db_path)) as second:
        fetched = second.get(f"/v1/notes/{note_id}", headers=headers["ann"])
        history = second.get(f"/v1/notes/{note_id}/versions", headers=headers["ann"])
    assert (fetched.json()["version"], fetched.json()["body"]) == (2, "v2")
    assert [item["version"] for item in history.json()["items"]] == [2, 1]
