import base64
import json
import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Query, Response

from app import db, errors, policy, repo, schemas
from app.auth import User, current_user
from app.errors import ProblemError

Conn = Annotated[sqlite3.Connection, Depends(db.get_conn)]
CurrentUser = Annotated[User, Depends(current_user)]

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


def _encode_cursor(row: sqlite3.Row) -> str:
    raw = json.dumps([row["created_at"], row["id"]]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except ValueError:
        value = None
    if not (isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value)):
        raise ProblemError(422, "The cursor is not valid.")
    return value[0], value[1]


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
    row = repo.create_note(conn, user.id, payload.title, payload.body)
    response.headers["ETag"] = _etag(row["version"])
    response.headers["Location"] = f"/v1/notes/{row['id']}"
    return schemas.Note.model_validate(dict(row))


@v1.get("/notes")
def list_notes(
    user: CurrentUser,
    conn: Conn,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    # Real cursors are about 100 characters. The cap stops deeply nested JSON from reaching
    # json.loads, which raises RecursionError (a 500) on some Python versions.
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> schemas.NoteList:
    after = _decode_cursor(cursor) if cursor is not None else None
    rows = repo.list_notes(conn, user.id, after, limit + 1)
    page = rows[:limit]
    return schemas.NoteList(
        items=[schemas.NoteSummary.model_validate(dict(row)) for row in page],
        next_cursor=_encode_cursor(page[-1]) if len(rows) > limit else None,
    )


@v1.get("/notes/{note_id}")
def get_note(note_id: str, response: Response, user: CurrentUser, conn: Conn) -> schemas.Note:
    _authorize(conn, note_id, user, policy.Action.READ)
    row = repo.get_note(conn, note_id)
    if row is None:  # Deleted between the role check and this read.
        raise errors.not_found()
    response.headers["ETag"] = _etag(row["version"])
    return schemas.Note.model_validate(dict(row))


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
