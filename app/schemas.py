from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

TITLE_MAX = 200
BODY_MAX = 100_000
# The same roles as app/policy.py's ROLES; tests/test_sharing.py checks they agree.
Role = Literal["viewer", "editor", "owner"]


class NoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=TITLE_MAX)
    body: str = Field(default="", max_length=BODY_MAX)


class NoteUpdate(BaseModel):
    """A PATCH body. A field left out keeps its value."""

    model_config = ConfigDict(extra="forbid")

    # str, not str | None: null would read as "remove", and neither field can be removed (an
    # empty body is ""), so null is a 422 and /docs doesn't offer it. None is only the value
    # of a field left out; Pydantic doesn't validate defaults.
    title: str = Field(default=None, min_length=1, max_length=TITLE_MAX)
    body: str = Field(default=None, max_length=BODY_MAX)

    @model_validator(mode="after")
    def _names_a_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send a title, a body or both")
        return self


class NoteSummary(BaseModel):
    id: str
    title: str
    version: int
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime


class Note(NoteSummary):
    body: str


class NoteList(BaseModel):
    items: list[NoteSummary]
    next_cursor: str | None


class NoteVersion(BaseModel):
    version: int
    title: str
    body: str
    saved_by: str
    saved_at: datetime


class NoteVersionList(BaseModel):
    items: list[NoteVersion]
    next_cursor: str | None


class GrantChange(BaseModel):
    """A PUT body: the role to give. The user or team is named in the path."""

    model_config = ConfigDict(extra="forbid")

    role: Role


class Grant(BaseModel):
    type: Literal["user", "team"]
    id: str
    role: Role
    created_at: datetime
    updated_at: datetime


class GrantList(BaseModel):
    items: list[Grant]


class Problem(BaseModel):
    """RFC 9457 problem details. Some errors add members, such as `errors` on a 422."""

    model_config = ConfigDict(extra="allow")

    type: str = "about:blank"
    title: str
    status: int
    detail: str
