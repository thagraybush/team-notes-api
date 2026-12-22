import pytest


def search(client, headers, q, **params) -> dict:
    response = client.get("/v1/notes", params={"q": q, **params}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def titles(page: dict) -> list[str]:
    return sorted(item["title"] for item in page["items"])


def test_search_matches_the_title_or_the_body_ignoring_case(client, headers, make_note):
    make_note("ann", title="Quarterly PLAN", body="Numbers")
    make_note("ann", title="Lunch", body="Plan the menu")
    make_note("ann", title="Other", body="Nothing here")
    assert titles(search(client, headers["ann"], "plan")) == ["Lunch", "Quarterly PLAN"]


def test_search_never_shows_a_strangers_note_or_a_deleted_one(client, headers, make_note):
    make_note("ann", title="Ann's plan")
    make_note("ann", title="Hidden", body="Ann's secret plan")
    make_note("dan", title="Dan's plan")
    for title, body in (("Old plan", "Some text"), ("Removed", "Old secret plan")):
        gone = make_note("dan", title=title, body=body)
        deleted = client.delete(
            f"/v1/notes/{gone['id']}", headers={**headers["dan"], "If-Match": '"1"'}
        )
        assert deleted.status_code == 204
    # Body-only matches too, so the filters must hold for the body's match as well as the title's.
    assert titles(search(client, headers["dan"], "plan")) == ["Dan's plan"]


def test_search_finds_a_note_shared_with_the_callers_team(client, headers, make_note, share):
    note = make_note("ann", title="Team plan")
    assert titles(search(client, headers["bob"], "team plan")) == []
    share(note["id"], "alpha", "viewer")  # bob is in alpha
    assert titles(search(client, headers["bob"], "team plan")) == ["Team plan"]


def test_search_pages_through_every_match_once(client, headers, make_note):
    for n in range(5):
        make_note("ann", title=f"plan {n}")
        make_note("ann", title=f"other {n}")
    seen, cursor = [], None
    # Bounded, so a cursor that never runs out fails the test instead of hanging it.
    for pages in range(1, 10):
        params = {"limit": 2} if cursor is None else {"limit": 2, "cursor": cursor}
        page = search(client, headers["ann"], "plan", **params)
        seen += [item["title"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    else:
        pytest.fail("the cursor never ran out")
    assert sorted(seen) == [f"plan {n}" for n in range(5)]
    assert pages == 3


@pytest.mark.parametrize(
    ("q", "expected"),
    [("100%", ["100% done"]), ("a_b", ["a_b"]), ("c\\d", ["c\\d"])],
)
def test_percent_underscore_and_backslash_match_only_themselves(
    client, headers, make_note, q, expected
):
    for title in ("100% done", "1000 done", "a_b", "axb", "c\\d", "cd"):
        make_note("ann", title=title)
    assert titles(search(client, headers["ann"], q)) == expected


def test_case_is_ignored_for_ascii_letters_only(client, headers, make_note):
    make_note("ann", title="Élan")
    assert titles(search(client, headers["ann"], "ÉLAN")) == ["Élan"]
    assert titles(search(client, headers["ann"], "élan")) == []


def test_a_search_term_may_be_200_characters(client, headers, make_note):
    make_note("ann", title="x" * 200)
    assert titles(search(client, headers["ann"], "x" * 200)) == ["x" * 200]


@pytest.mark.parametrize("q", ["", "x" * 201, "a\x00b"])
def test_an_empty_over_long_or_nul_search_term_is_422(client, headers, q):
    response = client.get("/v1/notes", params={"q": q}, headers=headers["ann"])
    assert response.status_code == 422
    assert response.headers["Content-Type"] == "application/problem+json"
    assert [error["loc"] for error in response.json()["errors"]] == [["query", "q"]]
