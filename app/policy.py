"""Who may do what to a note. Plain Python, so the whole rule can be read and tested alone.

A user's role on a note is the highest grant that names them or one of their teams. No grant
(or a deleted note) means no role: the note is 404, so its existence isn't revealed. A role
that is too low for the action is 403. Anything not listed here is refused.
"""

from collections.abc import Iterable
from enum import Enum

ROLES = ("viewer", "editor", "owner")
_RANK = {role: rank for rank, role in enumerate(ROLES)}


class Action(Enum):
    READ = "read"
    LIST_HISTORY = "list_history"
    UPDATE = "update"
    DELETE = "delete"
    LIST_GRANTS = "list_grants"
    CHANGE_GRANTS = "change_grants"


class Decision(Enum):
    ALLOW = "allow"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"


MINIMUM_ROLE = {
    Action.READ: "viewer",
    Action.LIST_HISTORY: "viewer",
    Action.UPDATE: "editor",
    Action.DELETE: "owner",
    Action.LIST_GRANTS: "owner",
    Action.CHANGE_GRANTS: "owner",
}


def effective_role(roles: Iterable[str]) -> str | None:
    return max(roles, key=_RANK.__getitem__, default=None)


def decide(role: str | None, action: Action) -> Decision:
    if role is None:
        return Decision.NOT_FOUND
    needed = MINIMUM_ROLE.get(action)
    if needed is None or _RANK[role] < _RANK[needed]:
        return Decision.FORBIDDEN
    return Decision.ALLOW


def leaves_no_owner(owner_grants: int, old_role: str | None, new_role: str | None) -> bool:
    """Would changing one grant from old_role to new_role (None: removed) leave the note with no
    owner grant (R10)? A team's owner grant counts, whoever is in the team (DECISIONS row 30)."""
    return old_role == "owner" and new_role != "owner" and owner_grants <= 1
