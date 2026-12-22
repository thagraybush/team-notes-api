"""R19 over HTTP: every role against every endpoint about one note, through the real routes."""

import uuid

import pytest

from app.db import DEMO_TEAMS, DEMO_USERS
from app.main import app

# The status for no role, viewer, editor and owner. dan holds the role and is in no team, so
# the team grants acted on here can't change dan's own role. The grant endpoints act on cat and
# team beta, which hold viewer grants, and on team alpha, which has none, so its PUT creates.
CASES = [
    ("GET", "", (404, 200, 200, 200)),
    ("GET", "/versions", (404, 200, 200, 200)),
    ("PATCH", "", (404, 403, 200, 200)),
    ("DELETE", "", (404, 403, 403, 204)),
    ("GET", "/grants", (404, 403, 403, 200)),
    ("PUT", "/grants/users/{user_id}", (404, 403, 403, 200)),
    ("DELETE", "/grants/users/{user_id}", (404, 403, 403, 204)),
    ("PUT", "/grants/teams/{team_id}", (404, 403, 403, 201)),
    ("DELETE", "/grants/teams/{team_id}", (404, 403, 403, 204)),
]
ROLES = (None, "viewer", "editor", "owner")
BODIES = {"PATCH": {"body": "changed"}, "PUT": {"role": "editor"}}
TEAM_ACTED_ON = {"PUT": "alpha", "DELETE": "beta"}


def call(client, headers, method, note_id, suffix):
    path = suffix.format(
        user_id=DEMO_USERS["cat"], team_id=DEMO_TEAMS[TEAM_ACTED_ON.get(method, "beta")]
    )
    return client.request(
        method,
        f"/v1/notes/{note_id}{path}",
        headers={**headers, "If-Match": '"1"'},
        json=BODIES.get(method),
    )


def test_cases_cover_every_endpoint_about_one_note():
    covered = {(method, "/v1/notes/{note_id}" + suffix) for method, suffix, _ in CASES}
    in_app = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/v1/notes/{note_id}")
        for method in operations
    }
    assert covered == in_app


@pytest.mark.parametrize("method, suffix, statuses", CASES)
@pytest.mark.parametrize("role_index", range(len(ROLES)), ids=[str(r) for r in ROLES])
def test_every_role_against_every_endpoint(
    client, headers, make_note, share, method, suffix, statuses, role_index
):
    role, expected = ROLES[role_index], statuses[role_index]
    note = make_note("ann")
    share(note["id"], "cat", "viewer")
    share(note["id"], "beta", "viewer")
    if role:
        share(note["id"], "dan", role)
    before = (
        client.get(f"/v1/notes/{note['id']}", headers=headers["ann"]).json(),
        client.get(f"/v1/notes/{note['id']}/grants", headers=headers["ann"]).json(),
    )

    response = call(client, headers["dan"], method, note["id"], suffix)

    assert response.status_code == expected, response.text
    if expected == 404:
        unknown = call(client, headers["dan"], method, str(uuid.uuid4()), suffix)
        assert response.json() == unknown.json()
    if expected >= 400:
        after = (
            client.get(f"/v1/notes/{note['id']}", headers=headers["ann"]).json(),
            client.get(f"/v1/notes/{note['id']}/grants", headers=headers["ann"]).json(),
        )
        assert after == before  # a refused request changes nothing


@pytest.mark.parametrize("role", ROLES)
def test_the_list_holds_the_note_for_every_role_and_only_then(
    client, headers, make_note, share, role
):
    note = make_note("ann")
    if role:
        share(note["id"], "dan", role)
    items = client.get("/v1/notes", headers=headers["dan"]).json()["items"]
    assert ([item["id"] for item in items] == [note["id"]]) is (role is not None)
