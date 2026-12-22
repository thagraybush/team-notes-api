import base64
import sqlite3
from contextlib import closing
from datetime import datetime

import pytest


def list_all(client, headers, limit: int) -> list[list[dict]]:
    pages, cursor = [], None
    # Bounded, so a cursor that never runs out fails the test instead of hanging it.
    for _ in range(200):
        params = {"limit": limit} if cursor is None else {"limit": limit, "cursor": cursor}
        response = client.get("/v1/notes", params=params, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        pages.append(body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            return pages
    pytest.fail("cursor never became None after 200 pages")


def test_list_holds_only_notes_the_user_can_read(client, headers, make_note):
    mine = {make_note("ann")["id"] for _ in range(2)}
    make_note("dan")
    items = client.get("/v1/notes", headers=headers["ann"]).json()["items"]
    assert {item["id"] for item in items} == mine


def test_deleted_note_is_not_listed(client, headers, make_note, soft_delete):
    kept = make_note("ann")
    gone = make_note("ann")
    soft_delete(gone["id"])
    response = client.get("/v1/notes", headers=headers["ann"])
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [kept["id"]]


def test_list_items_have_no_body(client, headers, make_note):
    make_note("ann")
    item = client.get("/v1/notes", headers=headers["ann"]).json()["items"][0]
    assert "body" not in item
    assert {"id", "title", "version", "created_at", "updated_at"} <= set(item)


def test_pages_are_newest_first_with_no_gaps_or_repeats(client, headers, make_note):
    created = {make_note("ann", title=f"n{i}")["id"] for i in range(7)}
    pages = list_all(client, headers["ann"], limit=3)
    assert [len(page) for page in pages] == [3, 3, 1]
    items = [item for page in pages for item in page]
    ids = [item["id"] for item in items]
    assert len(ids) == len(set(ids))
    assert set(ids) == created
    keys = [(datetime.fromisoformat(item["created_at"]), item["id"]) for item in items]
    assert keys == sorted(keys, reverse=True)


def test_notes_created_at_one_moment_page_without_gaps_or_repeats(
    client, headers, make_note, db_path
):
    # A timestamp alone isn't a unique sort key, so the order and the cursor fall back to the ID.
    created = [make_note("ann", title=f"n{i}")["id"] for i in range(5)]
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("UPDATE notes SET created_at = ?", ("2026-01-01T00:00:00.000000+00:00",))
    pages = list_all(client, headers["ann"], limit=1)
    ids = [item["id"] for page in pages for item in page]
    assert ids == sorted(created, reverse=True)


def test_default_limit_is_50(client, headers, make_note):
    for _ in range(51):
        make_note("ann")
    body = client.get("/v1/notes", headers=headers["ann"]).json()
    assert len(body["items"]) == 50
    assert body["next_cursor"] is not None


def test_team_shared_note_is_listed_for_members_only(client, headers, make_note, share):
    note = make_note("ann")
    share(note["id"], "alpha", "editor")
    assert [i["id"] for i in client.get("/v1/notes", headers=headers["bob"]).json()["items"]] == [
        note["id"]
    ]
    assert client.get("/v1/notes", headers=headers["cat"]).json()["items"] == []


def test_note_shared_twice_is_listed_once(client, headers, make_note, share):
    note = make_note("ann")
    share(note["id"], "alpha", "viewer")
    items = client.get("/v1/notes", headers=headers["ann"]).json()["items"]
    assert [item["id"] for item in items] == [note["id"]]


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": "ten"},
        {"cursor": "garbage!"},
        {"cursor": base64.urlsafe_b64encode(b'{"a": 1}').decode()},
        {"cursor": base64.urlsafe_b64encode(b'["only-one"]').decode()},
        # A lone surrogate is valid JSON but can't be encoded to bind in sqlite3.
        {"cursor": base64.urlsafe_b64encode(b'["\\ud800", "x"]').decode()},
        {"cursor": base64.urlsafe_b64encode(b'["2026-01-01T00:00:00+00:00", "\\udfff"]').decode()},
        {"cursor": base64.urlsafe_b64encode(b"[" * 1_000).decode()},
        {"cursor": base64.urlsafe_b64encode(b"[" * 10_000).decode()},
        {"cursor": base64.urlsafe_b64encode(b"[" * 190).decode()},
    ],
)
def test_bad_limit_or_cursor_is_422(client, headers, params):
    response = client.get("/v1/notes", params=params, headers=headers["ann"])
    assert response.status_code == 422
    assert response.headers["Content-Type"] == "application/problem+json"


def test_real_cursors_fit_the_length_cap(client, headers, make_note):
    for _ in range(2):
        make_note("ann")
    cursor = client.get("/v1/notes?limit=1", headers=headers["ann"]).json()["next_cursor"]
    assert 0 < len(cursor) <= 256
