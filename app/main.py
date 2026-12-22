import base64
import json
import os
import re
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Response

from app import db, errors, policy, repo, schemas
from app.auth import User, current_user
from app.errors import ProblemError

Conn = Annotated[sqlite3.Connection, Depends(db.get_conn)]
CurrentUser = Annotated[User, Depends(current_user)]
Limit = Annotated[int, Query(ge=1, le=100)]
# Real cursors are about 100 characters. The cap stops deeply nested JSON from reaching
# json.loads, which raises RecursionError (a 500) on some Python versions.
Cursor = Annotated[str | None, Query(max_length=256)]
IfMatch = Annotated[
    str | None, Header(description="The ETag of the version this change is based on.")
]
IfNoneMatch = Annotated[
    str | None, Header(description="The ETag the app already has; a match gives 304.")
]

# Strong ETags only, digits written exactly as the server writes them: If-Match uses strong
# comparison, and "01" is not the same tag as "1". At most 18 digits, so the number always
# fits SQLite's 64-bit integer; a longer one would fail to bind (a 500) instead of a 412.
_STRONG_ETAG = re.compile(r'"([1-9][0-9]{0,17})"')

# Every /v1/ error is problem+json (app/errors.py). One shared entry says so in /docs and
# replaces FastAPI's default 422 schema, which isn't what the service sends.
_PROBLEM_CONTENT = {"application/problem+json": {"schema": schemas.Problem.model_json_schema()}}
public = APIRouter()
v1 = APIRouter(
    prefix="/v1",
    responses={"4XX": {"content": _PROBLEM_CONTENT}, "5XX": {"content": _PROBLEM_CONTENT}},
)


def _etag(version: int) -> str:
    return f'"{version}"'


def _note_headers(version: int) -> dict[str, str]:
    # no-cache lets a cache keep the note but makes it ask before reusing it, so a poll never
    # gets an old copy; private keeps it out of shared caches (R15).
    return {"ETag": _etag(version), "Cache-Control": "private, no-cache"}


def _if_match_version(if_match: str | None) -> int | None:
    """The version an If-Match names. None if it can't name one, which no note matches."""
    if if_match is None or if_match.strip() == "*":
        raise errors.precondition_required()
    match = _STRONG_ETAG.fullmatch(if_match.strip())
    return int(match.group(1)) if match else None


def _none_match(if_none_match: str, etag: str) -> bool:
    """RFC 9110 If-None-Match: "*", or a list of tags compared weakly."""
    if if_none_match.strip() == "*":
        return True
    return any(tag.strip().removeprefix("W/") == etag for tag in if_none_match.split(","))


def _stale(conn: sqlite3.Connection, note_id: str) -> ProblemError:
    # Called inside the write transaction after the role check, so the note is still there.
    version = repo.get_note(conn, note_id)["version"]
    return errors.precondition_failed(version, _etag(version))


def _encode_cursor(key: list) -> str:
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode().rstrip("=")


def _cursor_value_ok(value: object, expected: type) -> bool:
    # type() rather than isinstance(): JSON true is a bool, and bool passes as an int.
    if type(value) is not expected:
        return False
    # Real cursors hold a version from 1 up, or ASCII text (a time, a UUID). Anything else may
    # not bind in sqlite3, which is a 500: an int past 64 bits, or a lone surrogate ("\ud800").
    return 0 < value < 2**63 if expected is int else value.isascii()


def _decode_cursor(cursor: str, *types: type) -> list:
    """The key in a cursor that holds one value of each given type, in order; otherwise 422."""
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except ValueError:
        value = None
    if not (
        isinstance(value, list)
        and len(value) == len(types)
        and all(_cursor_value_ok(v, t) for v, t in zip(value, types))
    ):
        raise ProblemError(422, "The cursor is not valid.")
    return value


def _authorize(conn: sqlite3.Connection, note_id: str, user: User, action: policy.Action) -> None:
    role = policy.effective_role(repo.roles_on_note(conn, note_id, user.id))
    decision = policy.decide(role, action)
    if decision is policy.Decision.NOT_FOUND:
        raise errors.not_found()
    if decision is policy.Decision.FORBIDDEN:
        raise errors.forbidden()


@public.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@v1.post("/notes", status_code=201)
def create_note(
    payload: schemas.NoteCreate, response: Response, user: CurrentUser, conn: Conn
) -> schemas.Note:
    with db.write_transaction(conn):
        row = repo.create_note(conn, user.id, payload.title, payload.body)
    response.headers.update(_note_headers(row["version"]))
    response.headers["Location"] = f"/v1/notes/{row['id']}"
    return schemas.Note.model_validate(dict(row))


@v1.get("/notes")
def list_notes(
    user: CurrentUser, conn: Conn, limit: Limit = 50, cursor: Cursor = None
) -> schemas.NoteList:
    after = tuple(_decode_cursor(cursor, str, str)) if cursor is not None else None
    rows = repo.list_notes(conn, user.id, after, limit + 1)
    page = rows[:limit]
    return schemas.NoteList(
        items=[schemas.NoteSummary.model_validate(dict(row)) for row in page],
        next_cursor=(
            _encode_cursor([page[-1]["created_at"], page[-1]["id"]]) if len(rows) > limit else None
        ),
    )


@v1.get(
    "/notes/{note_id}",
    response_model=schemas.Note,
    responses={304: {"description": "Not modified: If-None-Match names the current ETag."}},
)
def get_note(
    note_id: str,
    response: Response,
    user: CurrentUser,
    conn: Conn,
    if_none_match: IfNoneMatch = None,
) -> Response | schemas.Note:
    # The role check comes first, so only a reader can ever get a 304 (R16). Both reads share
    # one snapshot, so the note the role check found is the one returned.
    with db.read_transaction(conn):
        _authorize(conn, note_id, user, policy.Action.READ)
        row = repo.get_note(conn, note_id)
    headers = _note_headers(row["version"])
    if if_none_match is not None and _none_match(if_none_match, headers["ETag"]):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return schemas.Note.model_validate(dict(row))


@v1.patch("/notes/{note_id}")
def update_note(
    note_id: str,
    payload: schemas.NoteUpdate,
    response: Response,
    user: CurrentUser,
    conn: Conn,
    if_match: IfMatch = None,
) -> schemas.Note:
    with db.write_transaction(conn):
        _authorize(conn, note_id, user, policy.Action.UPDATE)
        expected = _if_match_version(if_match)
        if not repo.update_note(conn, note_id, expected, user.id, payload.title, payload.body):
            raise _stale(conn, note_id)
        # Read inside the transaction, so the response shows this save, not a later one.
        row = repo.get_note(conn, note_id)
    response.headers.update(_note_headers(row["version"]))
    return schemas.Note.model_validate(dict(row))


@v1.delete("/notes/{note_id}", status_code=204)
def delete_note(note_id: str, user: CurrentUser, conn: Conn, if_match: IfMatch = None) -> None:
    with db.write_transaction(conn):
        _authorize(conn, note_id, user, policy.Action.DELETE)
        if not repo.delete_note(conn, note_id, _if_match_version(if_match)):
            raise _stale(conn, note_id)


@v1.get("/notes/{note_id}/versions")
def list_versions(
    note_id: str, user: CurrentUser, conn: Conn, limit: Limit = 50, cursor: Cursor = None
) -> schemas.NoteVersionList:
    # A bad cursor is 422 before the role check, the same whether or not the note exists.
    before = _decode_cursor(cursor, int)[0] if cursor is not None else None
    with db.read_transaction(conn):
        _authorize(conn, note_id, user, policy.Action.LIST_HISTORY)
        rows = repo.list_versions(conn, note_id, before, limit + 1)
    page = rows[:limit]
    return schemas.NoteVersionList(
        items=[schemas.NoteVersion.model_validate(dict(row)) for row in page],
        next_cursor=_encode_cursor([page[-1]["version"]]) if len(rows) > limit else None,
    )


def create_app(db_path: str | None = None) -> FastAPI:
    # Schema and seed run at startup, not here, so importing this module (as the tests do)
    # never creates or changes ./app.db.
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db.init_db(app.state.db_path)
        yield

    app = FastAPI(title="Shared Notes API", version="1.0.0", lifespan=lifespan)
    app.state.db_path = db_path or os.environ.get("APP_DB_PATH", "./app.db")
    errors.install(app)
    app.include_router(public)
    app.include_router(v1)
    return app


app = create_app()
