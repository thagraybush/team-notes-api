import uuid

import pytest

NO_STALE_COPIES = "private, no-cache"


def fetch(client, headers, note_id, if_none_match=None):
    extra = {} if if_none_match is None else {"If-None-Match": if_none_match}
    return client.get(f"/v1/notes/{note_id}", headers={**headers, **extra})


@pytest.mark.parametrize("if_none_match", ['"1"', 'W/"1"', '"7", "1"', "*"])
def test_current_etag_gives_304_with_no_body(client, headers, make_note, if_none_match):
    note = make_note("ann")
    response = fetch(client, headers["ann"], note["id"], if_none_match)
    assert response.status_code == 304
    assert response.content == b""
    assert response.headers["ETag"] == '"1"'
    assert response.headers["Cache-Control"] == NO_STALE_COPIES


@pytest.mark.parametrize("if_none_match", ['"2"', '"0"', '"01"', 'W/"2"', "1", ""])
def test_any_other_etag_gives_200_with_the_note(client, headers, make_note, if_none_match):
    note = make_note("ann")
    response = fetch(client, headers["ann"], note["id"], if_none_match)
    assert response.status_code == 200
    assert response.json() == note


def test_a_save_is_visible_to_the_next_poll(client, headers, make_note, grant_team):
    note = make_note("ann", body="v1")
    grant_team(note["id"], "alpha", "editor")
    saved = client.patch(
        f"/v1/notes/{note['id']}",
        json={"body": "v2"},
        headers={**headers["bob"], "If-Match": '"1"'},
    )
    assert saved.status_code == 200

    polled = fetch(client, headers["ann"], note["id"], '"1"')
    assert polled.status_code == 200
    assert (polled.json()["version"], polled.json()["body"]) == (2, "v2")
    assert polled.headers["ETag"] == '"2"'
    assert fetch(client, headers["ann"], note["id"], '"2"').status_code == 304


def test_every_single_note_response_says_private_no_cache(client, headers):
    created = client.post("/v1/notes", json={"title": "T"}, headers=headers["ann"])
    url = f"/v1/notes/{created.json()['id']}"
    fetched = client.get(url, headers=headers["ann"])
    saved = client.patch(url, json={"body": "x"}, headers={**headers["ann"], "If-Match": '"1"'})
    for response in (created, fetched, saved):
        assert response.headers["Cache-Control"] == NO_STALE_COPIES


@pytest.mark.parametrize("if_none_match", ['"1"', "*"])
def test_only_a_reader_ever_gets_304(client, headers, make_note, if_none_match):
    note = make_note("ann")
    hidden = fetch(client, headers["dan"], note["id"], if_none_match)
    missing = fetch(client, headers["dan"], str(uuid.uuid4()), if_none_match)
    assert hidden.status_code == 404
    assert hidden.json() == missing.json()
    anonymous = client.get(f"/v1/notes/{note['id']}", headers={"If-None-Match": if_none_match})
    assert anonymous.status_code == 401


def test_deleted_note_gets_404_not_304(client, headers, make_note, soft_delete):
    note = make_note("ann")
    soft_delete(note["id"])
    assert fetch(client, headers["ann"], note["id"], '"1"').status_code == 404


def test_a_fetch_returns_the_note_as_its_role_check_saw_it(
    client, headers, make_note, grant_team, revoke_and_save_mid_request
):
    note = make_note("ann", body="before")
    grant_team(note["id"], "beta", "viewer")  # cat
    revoke_and_save_mid_request(note["id"], "beta")
    seen = fetch(client, headers["cat"], note["id"])
    assert seen.status_code == 200
    assert (seen.json()["version"], seen.json()["body"]) == (1, "before")
    assert seen.headers["ETag"] == '"1"'
    assert fetch(client, headers["cat"], note["id"]).status_code == 404
    assert fetch(client, headers["ann"], note["id"]).json()["body"] == "after"
