import pytest

from app import policy
from app.policy import Action, Decision, decide, effective_role

ALLOW, FORBIDDEN, NOT_FOUND = Decision.ALLOW, Decision.FORBIDDEN, Decision.NOT_FOUND

# The rule as a table: for each action, the decision for no role, viewer, editor and owner.
EXPECTED = {
    Action.READ: (NOT_FOUND, ALLOW, ALLOW, ALLOW),
    Action.LIST_HISTORY: (NOT_FOUND, ALLOW, ALLOW, ALLOW),
    Action.UPDATE: (NOT_FOUND, FORBIDDEN, ALLOW, ALLOW),
    Action.DELETE: (NOT_FOUND, FORBIDDEN, FORBIDDEN, ALLOW),
    Action.LIST_GRANTS: (NOT_FOUND, FORBIDDEN, FORBIDDEN, ALLOW),
    Action.CHANGE_GRANTS: (NOT_FOUND, FORBIDDEN, FORBIDDEN, ALLOW),
}
ROLES = (None, "viewer", "editor", "owner")


def test_table_covers_every_action():
    assert set(EXPECTED) == set(Action)


@pytest.mark.parametrize(
    "role, action, expected",
    [
        (role, action, decisions[i])
        for action, decisions in EXPECTED.items()
        for i, role in enumerate(ROLES)
    ],
)
def test_decide(role, action, expected):
    assert decide(role, action) is expected


@pytest.mark.parametrize("role", policy.ROLES)
def test_every_role_can_read(role):
    # repo.list_notes lists a note for any grant at all, without asking the policy per row.
    # That is only right while every role may read; if this fails, change that query too.
    assert decide(role, Action.READ) is Decision.ALLOW


@pytest.mark.parametrize(
    "owner_grants, old_role, new_role, expected",
    [
        (1, "owner", None, True),
        (1, "owner", "editor", True),
        (1, "owner", "viewer", True),
        (1, "owner", "owner", False),
        (2, "owner", None, False),
        (2, "owner", "viewer", False),
        (1, "editor", None, False),
        (1, None, "viewer", False),
        (1, "viewer", "owner", False),
    ],
)
def test_leaves_no_owner(owner_grants, old_role, new_role, expected):
    assert policy.leaves_no_owner(owner_grants, old_role, new_role) is expected


def test_action_missing_from_minimum_role_is_denied(monkeypatch):
    # Deny by default: an action added without a table entry must not be allowed to anyone.
    monkeypatch.delitem(policy.MINIMUM_ROLE, Action.READ)
    assert decide("owner", Action.READ) is FORBIDDEN


@pytest.mark.parametrize(
    "roles, expected",
    [
        ([], None),
        (["viewer"], "viewer"),
        (["viewer", "editor"], "editor"),
        (["editor", "viewer"], "editor"),
        (["owner", "viewer", "editor"], "owner"),
    ],
)
def test_highest_grant_wins(roles, expected):
    assert effective_role(roles) == expected
