import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from typing import get_args

import pytest

from app import policy, schemas
from app.db import DEMO_TEAMS, DEMO_USERS


def grant_url(note_id, grantee):
    kind, ids = ("teams", DEMO_TEAMS) if grantee in DEMO_TEAMS else ("users", DEMO_USERS)
    return f"/v1/notes/{note_id}/grants/{kind}/{ids[grantee]}"


def put_grant(client, headers, note_id, grantee, role):
    return client.put(grant_url(note_id, grantee), json={"role": role}, headers=headers)


def drop_grant(client, headers, note_id, grantee):
    return client.delete(grant_url(note_id, grantee), headers=headers)


def grants(client, headers, note_id, owner="ann"):
    response = client.get(f"/v1/notes/{note_id}/grants", headers=headers[owner])
    assert response.status_code == 200, response.text
    return [(g["type"], g["id"], g["role"]) for g in response.json()["items"]]


def listed(client, headers, user):
    return [item["id"] for item in client.get("/v1/notes", headers=headers[user]).json()["items"]]


def owner_grants(db_path, note_id):
    with closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(
            "SELECT count(*) FROM grants WHERE note_id = ? AND role = 'owner'", (note_id,)
        ).fetchone()[0]


LONG_AGO = datetime(2020, 1, 1, tzinfo=timezone.utc)


def backdate_update(db_path, note_id, user):
    """Set updated_at on the user's grant to LONG_AGO, so a test can see whether a request moves
    it without depending on the clock ticking between two requests."""
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            "UPDATE grants SET updated_at = ? WHERE note_id = ? AND user_id = ?",
            (LONG_AGO.isoformat(timespec="microseconds"), note_id, DEMO_USERS[user]),
        )


def assert_problem(response, status):
    assert response.status_code == status, response.text
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.json()["status"] == status


def test_roles_agree_with_the_policy():
    assert get_args(schemas.Role) == policy.ROLES


def test_owner_lists_every_grant_oldest_first(client, headers, make_note, share):
    note = make_note("ann")
    share(note["id"], "cat", "viewer")
    share(note["id"], "beta", "editor")
    response = client.get(f"/v1/notes/{note['id']}/grants", headers=headers["ann"])
    assert response.status_code == 200
    items = response.json()["items"]
    assert [(g["type"], g["id"], g["role"]) for g in items] == [
        ("user", DEMO_USERS["ann"], "owner"),
        ("user", DEMO_USERS["cat"], "viewer"),
        ("team", DEMO_TEAMS["beta"], "editor"),
    ]
    assert set(response.json()) == {"items"}  # not paged (DECISIONS row 18)
    for item in items:
        assert datetime.fromisoformat(item["created_at"]) == datetime.fromisoformat(
            item["updated_at"]
        )


def test_each_grant_list_holds_only_its_own_notes_grants(client, headers, make_note, share):
    anns = make_note("ann")
    share(anns["id"], "cat", "viewer")
    dans = make_note("dan")
    share(dans["id"], "beta", "editor", owner="dan")
    assert grants(client, headers, anns["id"]) == [
        ("user", DEMO_USERS["ann"], "owner"),
        ("user", DEMO_USERS["cat"], "viewer"),
    ]
    assert grants(client, headers, dans["id"], owner="dan") == [
        ("user", DEMO_USERS["dan"], "owner"),
        ("team", DEMO_TEAMS["beta"], "editor"),
    ]


@pytest.mark.parametrize(
    "grantee, readers, others",
    [("cat", ["cat"], ["bob", "dan"]), ("beta", ["bob", "cat"], ["dan"])],
)
def test_a_grant_shares_the_note_and_removing_it_unshares(
    client, headers, make_note, grantee, readers, others
):
    note = make_note("ann")
    url = f"/v1/notes/{note['id']}"
    created = put_grant(client, headers["ann"], note["id"], grantee, "viewer")
    assert created.status_code == 201
    assert "Location" not in created.headers  # DECISIONS row 16
    assert created.json()["role"] == "viewer"
    for user in readers:
        assert client.get(url, headers=headers[user]).status_code == 200
        assert note["id"] in listed(client, headers, user)
    for user in others:
        assert client.get(url, headers=headers[user]).status_code == 404
        assert note["id"] not in listed(client, headers, user)

    removed = drop_grant(client, headers["ann"], note["id"], grantee)
    assert removed.status_code == 204
    assert removed.content == b""
    for user in readers:
        assert client.get(url, headers=headers[user]).status_code == 404
        assert note["id"] not in listed(client, headers, user)


def test_the_same_put_twice_gives_the_same_result(client, headers, make_note, db_path):
    note = make_note("ann")
    first = put_grant(client, headers["ann"], note["id"], "cat", "viewer")
    again = put_grant(client, headers["ann"], note["id"], "cat", "viewer")
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()

    backdate_update(db_path, note["id"], "cat")
    repeated = put_grant(client, headers["ann"], note["id"], "cat", "viewer")
    assert repeated.status_code == 200
    assert datetime.fromisoformat(repeated.json()["updated_at"]) == LONG_AGO
    changed = put_grant(client, headers["ann"], note["id"], "cat", "editor")
    assert changed.status_code == 200
    assert changed.json()["role"] == "editor"
    assert changed.json()["created_at"] == first.json()["created_at"]
    assert datetime.fromisoformat(changed.json()["updated_at"]) > LONG_AGO
    # one grant per user per note: the second PUT replaced the role
    assert grants(client, headers, note["id"]) == [
        ("user", DEMO_USERS["ann"], "owner"),
        ("user", DEMO_USERS["cat"], "editor"),
    ]


@pytest.mark.parametrize(
    "path",
    [
        "users/" + str(uuid.uuid4()),
        "teams/" + str(uuid.uuid4()),
        "users/" + DEMO_TEAMS["beta"],  # a team's ID is not a user
        "teams/" + DEMO_USERS["cat"],
        "users/not-a-uuid",
    ],
)
def test_granting_to_an_unknown_user_or_team_is_422(client, headers, make_note, path):
    note = make_note("ann")
    response = client.put(
        f"/v1/notes/{note['id']}/grants/{path}", json={"role": "viewer"}, headers=headers["ann"]
    )
    assert_problem(response, 422)
    field = "user_id" if path.startswith("users/") else "team_id"
    assert response.json()["errors"] == [
        {"loc": ["path", field], "msg": "No user or team has this ID."}
    ]
    assert grants(client, headers, note["id"]) == [("user", DEMO_USERS["ann"], "owner")]


@pytest.mark.parametrize(
    "payload", [{"role": "admin"}, {"role": ""}, {"role": None}, {}, {"role": "viewer", "x": 1}]
)
def test_a_bad_role_is_422(client, headers, make_note, payload):
    note = make_note("ann")
    response = client.put(grant_url(note["id"], "cat"), json=payload, headers=headers["ann"])
    assert_problem(response, 422)


def test_unknown_grantee_is_checked_after_the_role(client, headers, make_note, share):
    note = make_note("ann")
    share(note["id"], "cat", "viewer")
    unknown = f"/v1/notes/{note['id']}/grants/users/{uuid.uuid4()}"
    assert_problem(client.put(unknown, json={"role": "viewer"}, headers=headers["dan"]), 404)
    assert_problem(client.put(unknown, json={"role": "viewer"}, headers=headers["cat"]), 403)


@pytest.mark.parametrize("role", ["viewer", "editor"])
def test_editors_and_viewers_cannot_change_any_grant_not_even_their_own(
    client, headers, make_note, share, role
):
    note = make_note("ann")
    share(note["id"], "bob", role)
    share(note["id"], "cat", "viewer")
    before = grants(client, headers, note["id"])
    for response in (
        put_grant(client, headers["bob"], note["id"], "bob", "owner"),
        drop_grant(client, headers["bob"], note["id"], "bob"),
        put_grant(client, headers["bob"], note["id"], "cat", "editor"),
        drop_grant(client, headers["bob"], note["id"], "cat"),
        put_grant(client, headers["bob"], note["id"], "dan", "viewer"),
        # Grants that don't exist: still 403, so the answer can't tell anyone which exist.
        drop_grant(client, headers["bob"], note["id"], "dan"),
        drop_grant(client, headers["bob"], note["id"], "alpha"),
        client.delete(
            f"/v1/notes/{note['id']}/grants/users/{uuid.uuid4()}", headers=headers["bob"]
        ),
    ):
        assert_problem(response, 403)
    assert grants(client, headers, note["id"]) == before


def test_the_last_owner_cannot_be_removed_or_downgraded(client, headers, make_note):
    note = make_note("ann")
    for response in (
        drop_grant(client, headers["ann"], note["id"], "ann"),
        put_grant(client, headers["ann"], note["id"], "ann", "editor"),
        put_grant(client, headers["ann"], note["id"], "ann", "viewer"),
    ):
        assert_problem(response, 409)
    assert grants(client, headers, note["id"]) == [("user", DEMO_USERS["ann"], "owner")]
    assert put_grant(client, headers["ann"], note["id"], "ann", "owner").status_code == 200


def test_with_a_second_owner_the_first_can_step_down(client, headers, make_note, share, db_path):
    note = make_note("ann")
    share(note["id"], "bob", "owner")
    assert put_grant(client, headers["ann"], note["id"], "ann", "editor").status_code == 200
    assert_problem(drop_grant(client, headers["bob"], note["id"], "bob"), 409)
    assert owner_grants(db_path, note["id"]) == 1


def test_owners_of_other_notes_do_not_count(client, headers, make_note):
    make_note("bob")
    note = make_note("ann")
    for response in (
        put_grant(client, headers["ann"], note["id"], "ann", "editor"),
        drop_grant(client, headers["ann"], note["id"], "ann"),
    ):
        assert_problem(response, 409)


def test_a_grant_on_another_note_is_left_alone(client, headers, make_note, share):
    cats = make_note("cat")
    share(cats["id"], "bob", "editor", owner="cat")
    note = make_note("ann")
    assert_problem(drop_grant(client, headers["ann"], note["id"], "bob"), 404)
    assert put_grant(client, headers["ann"], note["id"], "bob", "viewer").status_code == 201
    assert grants(client, headers, cats["id"], owner="cat") == [
        ("user", DEMO_USERS["cat"], "owner"),
        ("user", DEMO_USERS["bob"], "editor"),
    ]


def test_a_team_owner_grant_counts_as_an_owner(client, headers, make_note, share):
    note = make_note("ann")
    share(note["id"], "alpha", "owner")  # ann and bob are in alpha
    assert drop_grant(client, headers["ann"], note["id"], "ann").status_code == 204
    # R11: removing ann's own grant leaves ann's owner role through alpha.
    assert grants(client, headers, note["id"]) == [("team", DEMO_TEAMS["alpha"], "owner")]
    assert_problem(drop_grant(client, headers["ann"], note["id"], "alpha"), 409)
    assert_problem(put_grant(client, headers["ann"], note["id"], "alpha", "editor"), 409)


def test_the_highest_grant_wins(client, headers, make_note, share):
    note = make_note("ann")
    share(note["id"], "cat", "viewer")
    share(note["id"], "beta", "editor")  # cat is in beta
    url = f"/v1/notes/{note['id']}"

    def edit(version):
        return client.patch(
            url, json={"body": f"v{version + 1}"},
            headers={**headers["cat"], "If-Match": f'"{version}"'},
        )

    assert edit(1).status_code == 200
    assert drop_grant(client, headers["ann"], note["id"], "cat").status_code == 204
    assert edit(2).status_code == 200  # the team grant still applies
    assert put_grant(client, headers["ann"], note["id"], "beta", "viewer").status_code == 200
    assert_problem(edit(3), 403)
    assert drop_grant(client, headers["ann"], note["id"], "beta").status_code == 204
    assert_problem(client.get(url, headers=headers["cat"]), 404)


def test_the_highest_of_two_team_grants_wins(client, headers, make_note, share):
    note = make_note("ann")
    share(note["id"], "alpha", "viewer")
    share(note["id"], "beta", "editor")  # bob is in both teams
    url = f"/v1/notes/{note['id']}"

    def edit(version):
        return client.patch(
            url, json={"body": f"v{version + 1}"},
            headers={**headers["bob"], "If-Match": f'"{version}"'},
        )

    assert edit(1).status_code == 200
    assert drop_grant(client, headers["ann"], note["id"], "beta").status_code == 204
    assert_problem(edit(2), 403)
    assert client.get(url, headers=headers["bob"]).status_code == 200


def test_grant_changes_leave_the_note_version_alone(client, headers, make_note):
    note = make_note("ann")
    put_grant(client, headers["ann"], note["id"], "cat", "viewer")
    put_grant(client, headers["ann"], note["id"], "cat", "editor")
    put_grant(client, headers["ann"], note["id"], "beta", "viewer")
    drop_grant(client, headers["ann"], note["id"], "cat")
    url = f"/v1/notes/{note['id']}"
    fetched = client.get(url, headers=headers["ann"])
    assert fetched.json() == note
    assert fetched.headers["ETag"] == '"1"'
    polled = client.get(url, headers={**headers["ann"], "If-None-Match": '"1"'})
    assert polled.status_code == 304
    history = client.get(f"{url}/versions", headers=headers["ann"]).json()["items"]
    assert [item["version"] for item in history] == [1]


def test_a_grant_list_is_the_one_its_role_check_saw(
    client, headers, make_note, share, revoke_and_save_mid_request
):
    note = make_note("ann")
    share(note["id"], "beta", "owner")  # cat
    revoke_and_save_mid_request(note["id"], "beta")
    url = f"/v1/notes/{note['id']}/grants"
    items = client.get(url, headers=headers["cat"]).json()["items"]
    assert [(g["type"], g["role"]) for g in items] == [("user", "owner"), ("team", "owner")]
    assert client.get(url, headers=headers["cat"]).status_code == 404
    assert grants(client, headers, note["id"]) == [("user", DEMO_USERS["ann"], "owner")]


def test_grants_endpoints_give_404_on_a_deleted_note(
    client, headers, make_note, share, soft_delete
):
    note = make_note("ann")
    share(note["id"], "cat", "viewer")
    soft_delete(note["id"])
    unknown = client.get(f"/v1/notes/{uuid.uuid4()}/grants", headers=headers["ann"]).json()
    for response in (
        client.get(f"/v1/notes/{note['id']}/grants", headers=headers["ann"]),
        put_grant(client, headers["ann"], note["id"], "dan", "viewer"),
        put_grant(client, headers["ann"], note["id"], "cat", "editor"),
        drop_grant(client, headers["ann"], note["id"], "cat"),
    ):
        assert_problem(response, 404)
        assert response.json() == unknown


def test_removing_a_grant_that_does_not_exist_is_404(client, headers, make_note):
    note = make_note("ann")
    missing_note = client.get(f"/v1/notes/{uuid.uuid4()}", headers=headers["ann"]).json()
    for response in (
        drop_grant(client, headers["ann"], note["id"], "cat"),
        client.delete(
            f"/v1/notes/{note['id']}/grants/users/{uuid.uuid4()}", headers=headers["ann"]
        ),
    ):
        assert_problem(response, 404)
        # The owner can see the note, so this 404 says the grant is missing, not the note.
        assert response.json()["detail"] != missing_note["detail"]


@pytest.mark.parametrize(
    "moves, statuses, roles_left",
    [
        # ann and bob remove each other: the second sees it no longer has a role.
        ([("ann", "bob", None), ("bob", "ann", None)], [204, 404], ["owner"]),
        # ann and bob both step down: the second would leave no owner.
        ([("ann", "ann", "editor"), ("bob", "bob", "editor")], [200, 409], ["editor", "owner"]),
        # ann and bob both remove their own grants: the second would leave no owner.
        ([("ann", "ann", None), ("bob", "bob", None)], [204, 409], ["owner"]),
    ],
    ids=["remove each other", "both step down", "both remove themselves"],
)
def test_two_owners_acting_at_once_always_leave_one_owner(
    client, headers, make_note, share, db_path, moves, statuses, roles_left
):
    barrier = threading.Barrier(2, timeout=10)

    def act(note_id, caller, grantee, role):
        barrier.wait()
        if role is None:
            return drop_grant(client, headers[caller], note_id, grantee)
        return put_grant(client, headers[caller], note_id, grantee, role)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for _ in range(20):
            note = make_note("ann")
            share(note["id"], "bob", "owner")
            futures = [pool.submit(act, note["id"], *move) for move in moves]
            responses = [future.result() for future in futures]
            assert sorted(r.status_code for r in responses) == statuses, [
                r.text for r in responses
            ]
            assert owner_grants(db_path, note["id"]) == 1
            with closing(sqlite3.connect(db_path)) as conn:
                left = conn.execute(
                    "SELECT role FROM grants WHERE note_id = ? ORDER BY role", (note["id"],)
                ).fetchall()
            assert [role for (role,) in left] == roles_left
