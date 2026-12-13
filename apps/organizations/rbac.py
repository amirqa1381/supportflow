"""
Role-based access control, defined in code.

Why in code and not in the database or the JWT:
- It is versioned in git, reviewed in pull requests and covered by tests.
- Nobody can grant themselves a permission by editing data.
- The user's ROLE is read from the database (Membership) on every request,
  never from the token, so a removed or demoted member loses access at once.

Cost: changing the matrix needs a deploy. If that ever becomes a problem,
the same shape can move to database tables (approved decision, not needed now).
"""

from .models import Role

# Permission codes. Plain strings so they are easy to log and test.
ORGANIZATION_VIEW = "organization.view"
ORGANIZATION_UPDATE = "organization.update"
MEMBER_VIEW = "member.view"
MEMBER_INVITE = "member.invite"
MEMBER_CHANGE_ROLE = "member.change_role"
MEMBER_REMOVE = "member.remove"
INVITATION_MANAGE = "invitation.manage"

ALL_PERMISSIONS = frozenset(
    {
        ORGANIZATION_VIEW,
        ORGANIZATION_UPDATE,
        MEMBER_VIEW,
        MEMBER_INVITE,
        MEMBER_CHANGE_ROLE,
        MEMBER_REMOVE,
        INVITATION_MANAGE,
    }
)

# frozenset: immutable, so no code can modify the matrix at runtime.
ROLE_PERMISSIONS = {
    # Owner: full organization control. Every new permission code added to
    # ALL_PERMISSIONS is granted to owners automatically.
    Role.OWNER: ALL_PERMISSIONS,
    # Admin: manages the organization, members and invitations. The extra
    # rules (an admin cannot touch owners or other admins) are NOT here: they
    # depend on the target member and are checked in the member endpoints.
    Role.ADMIN: ALL_PERMISSIONS,
    # Agent: reads the organization and its members.
    Role.AGENT: frozenset({ORGANIZATION_VIEW, MEMBER_VIEW}),
    # Customer: can only see the organization they belong to.
    Role.CUSTOMER: frozenset({ORGANIZATION_VIEW}),
}


def role_permissions(role) -> frozenset:
    """Permissions of a role. An unknown role gets NONE (fail safe)."""
    return ROLE_PERMISSIONS.get(role, frozenset())


def role_has_permission(role, permission: str) -> bool:
    """True only if the role is known AND the permission is granted to it.

    A typo in a permission code never matches, so the answer is "denied".
    """
    return permission in role_permissions(role)