import pytest

from apps.organizations.models import Role
from apps.organizations.rbac import (
    ROLE_PERMISSIONS,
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
]

EXPECTED = {
    Role.OWNER: set(ALL_CODES),
    Role.ADMIN: set(ALL_CODES),
    Role.AGENT: {"organization.view", "member.view"},
    Role.CUSTOMER: {"organization.view"},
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