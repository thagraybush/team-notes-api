"""Identity: bearer token to user. The piece to swap for OIDC in production. Team memberships
would then be copied from the identity provider into the memberships table, so the queries that
decide who can see or edit a note don't change (REQUIREMENTS.md, Assumptions)."""

import sqlite3
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app import repo
from app.db import get_conn, token_digest
from app.errors import unauthorized

# auto_error=False so a missing or malformed header gets our 401 problem, not FastAPI's.
_bearer = HTTPBearer(auto_error=False, description="A demo token from the README.")


@dataclass(frozen=True)
class User:
    id: str
    name: str


def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> User:
    if credentials is None:
        raise unauthorized()
    row = repo.user_by_token_digest(conn, token_digest(credentials.credentials))
    if row is None:
        raise unauthorized()
    # For the access log, which knows the caller only through the request (app/requestlog.py).
    request.state.user_id = row["id"]
    return User(id=row["id"], name=row["name"])
