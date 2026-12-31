import pytest

from apps.organizations.models import Role
from apps.organizations.rbac import (
    ROLE_PERMISSIONS,
    can_act_on_ticket,
    can_manage_role,
    role_has_permission,
    role_permissions,
)

# The expected matrix is written out here ON PURPOSE, as strings, and not
# imported from rbac.py. If someone edits the matrix by accident, these tests
# fail and force a conscious decision.
ALL_CODES = [
    "organization.view",
    "organization.update",
    "member.view",
    "member.invite",
    "member.change_role",
    "member.remove",
    "invitation.manage",
    "ticket.create",
    "ticket.view_all",
    "ticket.view_own",
    "ticket.change_status",
    "ticket.change_priority",
    "ticket.assign",
]

EXPECTED = {
    Role.OWNER: set(ALL_CODES),
    Role.ADMIN: set(ALL_CODES),
    Role.AGENT: {
        "organization.view",
        "member.view",
        "ticket.create",
        "ticket.view_all",
        "ticket.view_own",
        "ticket.change_status",
        "ticket.change_priority",
    },
    Role.CUSTOMER: {"organization.view", "ticket.create", "ticket.view_own"},
}


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("code", ALL_CODES)
def test_role_has_exactly_the_expected_permissions(role, code):
    assert role_has_permission(role, code) is (code in EXPECTED[role])


def test_every_role_has_an_entry_in_the_matrix():
    # A new Role without a matrix entry would silently get no permissions.
    # That is safe, but we want to notice it, not discover it later.
    assert set(ROLE_PERMISSIONS) == set(Role.values)


def test_unknown_role_has_no_permissions():
    assert role_permissions("superhero") == frozenset()
    for code in ALL_CODES:
        assert role_has_permission("superhero", code) is False


def test_unknown_permission_code_is_denied_for_every_role():
    for role in Role:
        assert role_has_permission(role, "organization.vew") is False


def test_matrix_cannot_be_modified_at_runtime():
    with pytest.raises(AttributeError):
        ROLE_PERMISSIONS[Role.CUSTOMER].add("organization.update")


# --- who may manage whom ------------------------------------------------------

# Written out on purpose, not imported from rbac.py (same reason as above).
MANAGEABLE = {
    Role.OWNER: {Role.OWNER, Role.ADMIN, Role.AGENT, Role.CUSTOMER},
    Role.ADMIN: {Role.AGENT, Role.CUSTOMER},
}


@pytest.mark.parametrize("actor", list(Role))
@pytest.mark.parametrize("target", list(Role))
def test_can_manage_role_matches_the_table(actor, target):
    assert can_manage_role(actor, target) is (target in MANAGEABLE.get(actor, set()))


def test_unknown_roles_manage_nothing_and_cannot_be_managed():
    assert can_manage_role("superhero", Role.CUSTOMER) is False
    assert can_manage_role(Role.OWNER, "superhero") is False


# --- ticket: an agent may only touch tickets assigned to them ------------------

# Written out on purpose, not imported from rbac.py (same reason as above).
ASSIGNED_ONLY = {"ticket.change_status", "ticket.change_priority"}


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("code", ALL_CODES)
@pytest.mark.parametrize("is_assignee", [True, False])
def test_can_act_on_ticket_matches_the_table(role, code, is_assignee):
    expected = code in EXPECTED[role] and not (
        role == Role.AGENT and code in ASSIGNED_ONLY and not is_assignee
    )
    assert can_act_on_ticket(role, code, is_assignee=is_assignee) is expected


def test_unknown_role_can_act_on_no_ticket():
    for code in ALL_CODES:
        assert can_act_on_ticket("superhero", code, is_assignee=True) is False
