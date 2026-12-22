from fastapi.testclient import TestClient

from app.main import create_app
from app.schemas import TITLE_MAX


def assert_problem(response, status: int) -> dict:
    assert response.status_code == status
    assert response.headers["Content-Type"] == "application/problem+json"
    body = response.json()
    assert body["status"] == status
    assert body["type"] == "about:blank"
    assert body["title"]
    assert body["detail"]
    return body


def test_unknown_path_is_problem_404(client, headers):
    assert_problem(client.get("/v1/nothing-here", headers=headers["ann"]), 404)
    assert_problem(client.get("/nothing-here"), 404)


def test_wrong_method_is_problem_405(client):
    response = client.delete("/health")
    assert_problem(response, 405)
    assert response.headers["Allow"] == "GET"


def test_invalid_json_is_problem_422(client, headers):
    response = client.post(
        "/v1/notes",
        content=b"{not json",
        headers={**headers["ann"], "Content-Type": "application/json"},
    )
    assert_problem(response, 422)


def test_validation_error_lists_fields_without_echoing_input(client, headers):
    # The marker is in the field that fails: that's the value a validation error would quote.
    title = "secret title " + "x" * TITLE_MAX
    response = client.post(
        "/v1/notes", json={"title": title, "body": "secret text"}, headers=headers["ann"]
    )
    body = assert_problem(response, 422)
    assert body["errors"][0]["loc"] == ["body", "title"]
    assert "secret" not in str(body)


def test_unexpected_error_is_problem_500_without_internals(db_path):
    app = create_app(db_path)

    def boom() -> None:
        raise RuntimeError("SELECT * FROM secret_table")

    app.add_api_route("/boom", boom)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        body = assert_problem(test_client.get("/boom"), 500)
    assert "secret_table" not in str(body)
    assert "Traceback" not in str(body)


def test_openapi_documents_every_v1_error_as_problem_json(client):
    spec = client.get("/openapi.json").json()
    assert "HTTPValidationError" not in spec.get("components", {}).get("schemas", {})
    for path, operations in spec["paths"].items():
        if not path.startswith("/v1/"):
            continue
        for operation in operations.values():
            errors = {code: r for code, r in operation["responses"].items() if code[0] in "45"}
            assert set(errors) == {"4XX", "5XX"}, path
            for response in errors.values():
                assert list(response["content"]) == ["application/problem+json"]
                schema = response["content"]["application/problem+json"]["schema"]
                assert {"type", "title", "status", "detail"} <= set(schema["properties"])


def test_openapi_and_docs_are_served(client):
    assert client.get("/docs").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert all(path.startswith("/v1/") for path in paths if path != "/health")


def test_a_bad_cursor_422_has_an_errors_list_like_every_422(client, headers):
    params = {"cursor": "not-a-cursor"}
    response = client.get("/v1/notes", params=params, headers=headers["ann"])
    body = assert_problem(response, 422)
    assert body["errors"] == [{"loc": ["query", "cursor"], "msg": "The cursor is not valid."}]
