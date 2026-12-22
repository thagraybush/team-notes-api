import re
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.db import DEMO_TOKENS, token_digest
from app.main import app, create_app

# Read from the app's OpenAPI document, so a new /v1/ route that forgets the token check fails
# here. (app.routes holds wrappers for included routers in this FastAPI version, not routes.)
_OPERATIONS = [
    (method.upper(), re.sub(r"\{[^}]+\}", "00000000-0000-4000-8000-000000000000", path), op)
    for path, operations in app.openapi()["paths"].items()
    if path.startswith("/v1/")
    for method, op in operations.items()
]
V1_ENDPOINTS = sorted((method, path) for method, path, _ in _OPERATIONS)
# Those that take a JSON body, which FastAPI parses before the token check (DECISIONS row 20).
V1_BODY_ENDPOINTS = sorted((m, p) for m, p, op in _OPERATIONS if "requestBody" in op)


def test_v1_endpoints_are_found():
    assert ("POST", "/v1/notes") in V1_ENDPOINTS
    assert ("GET", "/v1/notes/00000000-0000-4000-8000-000000000000") in V1_ENDPOINTS
    assert sorted(method for method, _ in V1_BODY_ENDPOINTS) == ["PATCH", "POST", "PUT", "PUT"]


def test_health_needs_no_token(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Basic YW5uOnNlY3JldA==",
        "Token demo-token-ann",
        "Bearer not-a-real-token",
        "Bearer demo-token-ann-extra",
    ],
)
@pytest.mark.parametrize("method, path", V1_ENDPOINTS)
def test_missing_malformed_or_unknown_token_is_401(client, method, path, authorization):
    headers = {} if authorization is None else {"Authorization": authorization}
    response = client.request(method, path, headers=headers, json={"title": "t"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.json()["status"] == 401


@pytest.mark.parametrize("authorization", [None, "Bearer not-a-real-token"])
@pytest.mark.parametrize("method, path", V1_BODY_ENDPOINTS)
def test_a_body_that_is_not_json_is_answered_before_the_token_check(
    client, method, path, authorization
):
    headers = {"Content-Type": "application/json"}
    if authorization is not None:
        headers["Authorization"] = authorization
    response = client.request(method, path, headers=headers, content=b"{not json")
    assert response.status_code == 422
    assert response.headers["Content-Type"] == "application/problem+json"
    assert "WWW-Authenticate" not in response.headers
    # It says only where the body broke, nothing about any note.
    assert [error["loc"][0] for error in response.json()["errors"]] == ["body"]


@pytest.mark.parametrize("authorization", [None, "Bearer not-a-real-token"])
@pytest.mark.parametrize("method, path", V1_BODY_ENDPOINTS)
def test_json_nested_too_deeply_is_400_before_the_token_check(client, method, path, authorization):
    # Python's parser gives up at this depth. It must stay a 400 problem, never a 500 (row 20).
    headers = {"Content-Type": "application/json"}
    if authorization is not None:
        headers["Authorization"] = authorization
    response = client.request(method, path, headers=headers, content=b"[" * 200_000)
    assert response.status_code == 400
    assert response.headers["Content-Type"] == "application/problem+json"
    assert "WWW-Authenticate" not in response.headers


@pytest.mark.parametrize(
    "path", ["/v1/notes/", "/v1/notes/00000000-0000-4000-8000-000000000000/versions/"]
)
def test_a_trailing_slash_is_redirected_before_the_token_check(client, path):
    # R17: the redirect only repeats the caller's own path without the slash, so it reveals
    # nothing about any note.
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["Location"].endswith(path.rstrip("/"))
    assert "WWW-Authenticate" not in response.headers


def test_unknown_path_and_wrong_method_are_answered_before_the_token_check(client):
    assert client.get("/v1/nothing-here").status_code == 404
    assert client.delete("/v1/notes").status_code == 405


def test_public_paths_need_no_token(client):
    for path in ("/health", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 200, path


def test_401_body_is_the_same_for_every_bad_token(client):
    bodies = {
        str(client.get("/v1/notes", headers=h).json())
        for h in [{}, {"Authorization": "Basic x"}, {"Authorization": "Bearer nope"}]
    }
    assert len(bodies) == 1


def test_bearer_scheme_is_case_insensitive(client):
    response = client.get("/v1/notes", headers={"Authorization": "bearer demo-token-ann"})
    assert response.status_code == 200


def test_every_demo_token_works(client, headers):
    for name in DEMO_TOKENS:
        assert client.get("/v1/notes", headers=headers[name]).status_code == 200


@pytest.mark.usefixtures("client")  # starting the app seeds the database
def test_tokens_are_stored_only_as_sha256_digests(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        stored = {row[0] for row in conn.execute("SELECT token_sha256 FROM tokens")}
    assert stored == {token_digest(token) for token in DEMO_TOKENS.values()}
    assert not stored & set(DEMO_TOKENS.values())


def test_seed_runs_once(db_path):
    for _ in range(2):
        with TestClient(create_app(db_path)):
            pass
    count_queries = {
        "users": "SELECT COUNT(*) FROM users",
        "teams": "SELECT COUNT(*) FROM teams",
        "memberships": "SELECT COUNT(*) FROM memberships",
        "tokens": "SELECT COUNT(*) FROM tokens",
    }
    with closing(sqlite3.connect(db_path)) as conn:
        counts = {table: conn.execute(sql).fetchone()[0] for table, sql in count_queries.items()}
    assert counts == {"users": 4, "teams": 2, "memberships": 4, "tokens": 4}


@pytest.mark.usefixtures("client")  # starting the app seeds the database
def test_seed_covers_every_access_case(db_path):
    """R18: two teams, a user in both, a user in none."""
    with closing(sqlite3.connect(db_path)) as conn:
        per_user = dict(
            conn.execute(
                "SELECT u.name, COUNT(m.team_id) FROM users u"
                " LEFT JOIN memberships m ON m.user_id = u.id GROUP BY u.id"
            ).fetchall()
        )
    assert per_user == {"ann": 1, "bob": 2, "cat": 1, "dan": 0}
