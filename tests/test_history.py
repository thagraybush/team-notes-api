import base64
import json
import uuid
from datetime import datetime, timedelta

import pytest

from app.db import DEMO_USERS


def cursor_of(value) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode()


def save_versions(client, headers, note_id, count, user="ann", start=1):
    for version in range(start, start + count):
        response = client.patch(
            f"/v1/notes/{note_id}",
            json={"body": f"v{version + 1}"},
            headers={**headers[user], "If-Match": f'"{version}"'},
        )
        assert response.status_code == 200, response.text


def test_history_lists_every_saved_version_newest_first(client, headers, make_note, share):
    note = make_note("ann", title="Plan", body="v1")
    share(note["id"], "alpha", "editor")
    save_versions(client, headers, note["id"], 1, user="bob")
    save_versions(client, headers, note["id"], 1, user="ann", start=2)

    response = client.get(f"/v1/notes/{note['id']}/versions", headers=headers["ann"])
    assert response.status_code == 200
    page = response.json()
    assert page["next_cursor"] is None
    items = page["items"]
    assert [(i["version"], i["title"], i["body"], i["saved_by"]) for i in items] == [
        (3, "Plan", "v3", DEMO_USERS["ann"]),
        (2, "Plan", "v2", DEMO_USERS["bob"]),
        (1, "Plan", "v1", DEMO_USERS["ann"]),
    ]
    assert items[-1]["saved_at"] == note["created_at"]
    for item in items:
        assert datetime.fromisoformat(item["saved_at"]).utcoffset() == timedelta(0)
    times = [datetime.fromisoformat(item["saved_at"]) for item in items]
    assert times == sorted(times, reverse=True)


def test_history_matches_what_each_save_returned(client, headers, make_note):
    note = make_note("ann")
    saved = client.patch(
        f"/v1/notes/{note['id']}",
        json={"title": "Renamed"},
        headers={**headers["ann"], "If-Match": '"1"'},
    ).json()
    newest = client.get(f"/v1/notes/{note['id']}/versions", headers=headers["ann"]).json()
    entry = newest["items"][0]
    assert (entry["version"], entry["title"], entry["body"]) == (2, "Renamed", note["body"])
    assert entry["saved_at"] == saved["updated_at"]
    assert entry["saved_by"] == saved["updated_by"]


def test_history_holds_only_its_own_note(client, headers, make_note):
    other = make_note("dan", body="secret")
    save_versions(client, headers, other["id"], 1, user="dan")
    note = make_note("ann", body="mine")
    items = client.get(f"/v1/notes/{note['id']}/versions", headers=headers["ann"]).json()["items"]
    assert [(item["version"], item["body"]) for item in items] == [(1, "mine")]


def test_history_is_read_as_its_role_check_saw_it(
    client, headers, make_note, share, revoke_and_save_mid_request
):
    note = make_note("ann", body="before")
    share(note["id"], "beta", "viewer")  # cat
    revoke_and_save_mid_request(note["id"], "beta")
    url = f"/v1/notes/{note['id']}/versions"
    items = client.get(url, headers=headers["cat"]).json()["items"]
    assert [(item["version"], item["body"]) for item in items] == [(1, "before")]
    assert client.get(url, headers=headers["cat"]).status_code == 404
    assert len(client.get(url, headers=headers["ann"]).json()["items"]) == 2


def test_history_pages_without_gaps_or_repeats(client, headers, make_note):
    note = make_note("ann")
    save_versions(client, headers, note["id"], 6)
    url = f"/v1/notes/{note['id']}/versions"
    pages, cursor = [], None
    # Bounded, so a cursor that never runs out fails the test instead of hanging it.
    for _ in range(50):
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        page = client.get(url, params=params, headers=headers["ann"]).json()
        pages.append([item["version"] for item in page["items"]])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    else:
        pytest.fail("cursor never became None after 50 pages")
    assert pages == [[7, 6, 5], [4, 3, 2], [1]]


def test_history_default_limit_is_50(client, headers, make_note):
    note = make_note("ann")
    save_versions(client, headers, note["id"], 50)
    body = client.get(f"/v1/notes/{note['id']}/versions", headers=headers["ann"]).json()
    assert len(body["items"]) == 50
    assert body["next_cursor"] is not None


def test_every_reader_can_see_history_and_no_one_else(client, headers, make_note, share):
    note = make_note("ann")
    share(note["id"], "beta", "viewer")  # bob and cat
    url = f"/v1/notes/{note['id']}/versions"
    for reader in ("ann", "bob", "cat"):
        assert client.get(url, headers=headers[reader]).status_code == 200
    hidden = client.get(url, headers=headers["dan"])
    missing = client.get(f"/v1/notes/{uuid.uuid4()}/versions", headers=headers["dan"])
    assert hidden.status_code == 404
    assert hidden.json() == missing.json()


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"cursor": "garbage!"},
        {"cursor": cursor_of(["2026-01-01T00:00:00+00:00", str(uuid.uuid4())])},  # a list cursor
        {"cursor": cursor_of(["2"])},
        {"cursor": cursor_of([True])},
        {"cursor": cursor_of([1.5])},
        {"cursor": cursor_of([0])},
        {"cursor": cursor_of([2**63])},  # past 64 bits, which sqlite3 can't bind
        {"cursor": cursor_of([10**30])},
        {"cursor": cursor_of([-(2**63) - 1])},
        {"cursor": "A" * 257},
    ],
)
def test_bad_limit_or_cursor_is_422(client, headers, make_note, params):
    note = make_note("ann")
    response = client.get(f"/v1/notes/{note['id']}/versions", params=params, headers=headers["ann"])
    assert response.status_code == 422
    assert response.headers["Content-Type"] == "application/problem+json"


def test_bad_cursor_is_422_before_any_note_check(client, headers, make_note):
    hidden = make_note("ann")
    for note_id in (hidden["id"], str(uuid.uuid4())):
        response = client.get(
            f"/v1/notes/{note_id}/versions", params={"cursor": "garbage!"}, headers=headers["dan"]
        )
        assert response.status_code == 422

