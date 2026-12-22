import json
import logging
import uuid

import pytest
from fastapi.testclient import TestClient

from app import repo
from app.db import DEMO_USERS
from app.main import create_app


def is_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def access_lines(caplog) -> list[dict]:
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "app.access"]


@pytest.mark.parametrize(
    ("path", "who", "status"),
    [
        ("/health", None, 200),
        ("/v1/notes", "ann", 200),
        ("/v1/notes", None, 401),
        ("/v1/notes/00000000-0000-4000-8000-000000000000", "ann", 404),
        ("/v1/notes?limit=0", "ann", 422),
    ],
)
def test_every_response_carries_a_request_id(client, headers, path, who, status):
    response = client.get(path, headers=headers[who] if who else {})
    assert response.status_code == status
    assert is_uuid(response.headers["X-Request-ID"])


def break_the_list(monkeypatch):
    def broken(*args):
        raise RuntimeError("forced failure")

    monkeypatch.setattr(repo, "list_notes", broken)


def test_a_500_carries_the_request_id_and_writes_its_log_line(
    db_path, headers, monkeypatch, caplog
):
    break_the_list(monkeypatch)
    caplog.set_level(logging.INFO, logger="app.access")
    with TestClient(create_app(db_path), raise_server_exceptions=False) as client:
        response = client.get("/v1/notes", headers={**headers["ann"], "X-Request-ID": "trace-500"})
    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "trace-500"
    [line] = access_lines(caplog)
    assert (line["status"], line["request_id"], line["user_id"]) == (
        500,
        "trace-500",
        DEMO_USERS["ann"],
    )
    assert "forced failure" not in json.dumps(line)


def test_a_500_traceback_names_its_request_id(db_path, headers, monkeypatch):
    break_the_list(monkeypatch)
    with TestClient(create_app(db_path)) as client, pytest.raises(RuntimeError) as failure:
        client.get("/v1/notes", headers={**headers["ann"], "X-Request-ID": "trace-500"})
    assert "request_id: trace-500" in getattr(failure.value, "__notes__", [])


@pytest.mark.parametrize("given", ["abc-123", "A.b_C-9", "x" * 64])
def test_a_safe_request_id_is_echoed(client, given):
    assert client.get("/health", headers={"X-Request-ID": given}).headers["X-Request-ID"] == given


@pytest.mark.parametrize("given", ["", "x" * 65, "a b", "<tag>", "a/b", 'say"hi'])
def test_any_other_request_id_is_replaced(client, given):
    returned = client.get("/health", headers={"X-Request-ID": given}).headers["X-Request-ID"]
    assert returned != given
    assert is_uuid(returned)


def test_each_request_logs_one_line_with_the_route_template(client, headers, make_note, caplog):
    caplog.set_level(logging.INFO, logger="app.access")
    note = make_note("ann")
    caplog.clear()
    client.get(f"/v1/notes/{note['id']}", headers={**headers["ann"], "X-Request-ID": "trace-1"})
    [line] = access_lines(caplog)
    assert isinstance(line.pop("ms"), float)
    assert line == {
        "request_id": "trace-1",
        "method": "GET",
        "route": "/v1/notes/{note_id}",
        "status": 200,
        "user_id": DEMO_USERS["ann"],
    }



def test_the_log_writes_even_if_a_handler_was_attached_first(db_path, caplog, monkeypatch):
    # As when an operator attaches their own handler before the app starts.
    monkeypatch.setattr(logging.getLogger("app.access"), "handlers", [logging.NullHandler()])
    caplog.set_level(logging.NOTSET, logger="app.access")
    with TestClient(create_app(db_path)) as client:
        client.get("/health")
    assert [line["route"] for line in access_lines(caplog)] == ["/health"]


def test_the_log_holds_no_token_body_or_query(client, headers, caplog):
    caplog.set_level(logging.INFO, logger="app.access")
    client.post("/v1/notes", json={"title": "t", "body": "secret body"}, headers=headers["ann"])
    client.get("/v1/notes", params={"q": "secretquery"}, headers=headers["ann"])
    client.get("/v1/notes", headers={"Authorization": "Bearer not-a-real-token"})
    lines = access_lines(caplog)
    assert [(line["status"], line["user_id"]) for line in lines] == [
        (201, DEMO_USERS["ann"]),
        (200, DEMO_USERS["ann"]),
        (401, None),
    ]
    fields = {"request_id", "method", "route", "status", "ms", "user_id"}
    assert all(set(line) == fields for line in lines)
    text = "\n".join(json.dumps(line) for line in lines)
    for secret in ("demo-token-ann", "not-a-real-token", "Bearer", "secret body", "secretquery"):
        assert secret not in text
