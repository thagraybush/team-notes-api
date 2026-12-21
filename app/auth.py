"""Identity: bearer token to user. The one piece to swap for OIDC in production."""

import sqlite3
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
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
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> User:
    if credentials is None:
        raise unauthorized()
    row = repo.user_by_token_digest(conn, token_digest(credentials.credentials))
    if row is None:
        raise unauthorized()
    return User(id=row["id"], name=row["name"])
