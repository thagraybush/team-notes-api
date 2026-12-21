from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

TITLE_MAX = 200
BODY_MAX = 100_000


class NoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=TITLE_MAX)
    body: str = Field(default="", max_length=BODY_MAX)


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


class Problem(BaseModel):
    """RFC 9457 problem details. Some errors add members, such as `errors` on a 422."""

    model_config = ConfigDict(extra="allow")

    type: str = "about:blank"
    title: str
    status: int
    detail: str
