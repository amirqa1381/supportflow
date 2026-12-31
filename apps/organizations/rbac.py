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
TICKET_CREATE = "ticket.create"
TICKET_VIEW_ALL = "ticket.view_all"
TICKET_VIEW_OWN = "ticket.view_own"
TICKET_CHANGE_STATUS = "ticket.change_status"
TICKET_CHANGE_PRIORITY = "ticket.change_priority"
TICKET_ASSIGN = "ticket.assign"

ALL_PERMISSIONS = frozenset(
    {
        ORGANIZATION_VIEW,
        ORGANIZATION_UPDATE,
        MEMBER_VIEW,
        MEMBER_INVITE,
        MEMBER_CHANGE_ROLE,
        MEMBER_REMOVE,
        INVITATION_MANAGE,
        TICKET_CREATE,
        TICKET_VIEW_ALL,
        TICKET_VIEW_OWN,
        TICKET_CHANGE_STATUS,
        TICKET_CHANGE_PRIORITY,
        TICKET_ASSIGN,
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
    # Agent: reads the organization and its members, and works on tickets.
    # ticket.change_status / ticket.change_priority are granted here as the
    # base capability, but an agent may only exercise them on a ticket they are
    # assigned to; that target-dependent rule lives in can_act_on_ticket().
    Role.AGENT: frozenset(
        {
            ORGANIZATION_VIEW,
            MEMBER_VIEW,
            TICKET_CREATE,
            TICKET_VIEW_ALL,
            TICKET_VIEW_OWN,
            TICKET_CHANGE_STATUS,
            TICKET_CHANGE_PRIORITY,
        }
    ),
    # Customer: sees the organization they belong to and their own tickets.
    # No ticket.view_all: a customer never sees other people's tickets.
    Role.CUSTOMER: frozenset({ORGANIZATION_VIEW, TICKET_CREATE, TICKET_VIEW_OWN}),
}


def role_permissions(role) -> frozenset:
    """Permissions of a role. An unknown role gets NONE (fail safe)."""
    return ROLE_PERMISSIONS.get(role, frozenset())


def role_has_permission(role, permission: str) -> bool:
    """True only if the role is known AND the permission is granted to it.

    A typo in a permission code never matches, so the answer is "denied".
    """
    return permission in role_permissions(role)


# Who may manage whom (the rule the matrix cannot express, because it depends
# on the member being acted on). Key: the ACTOR's role. Value: the roles that
# actor may touch as a target AND may grant as a new role. Roles that are not
# keys (agent, customer, anything unknown) manage nothing.
MANAGEABLE_ROLES = {
    Role.OWNER: frozenset({Role.OWNER, Role.ADMIN, Role.AGENT, Role.CUSTOMER}),
    Role.ADMIN: frozenset({Role.AGENT, Role.CUSTOMER}),
}


def can_manage_role(actor_role, target_role) -> bool:
    """True if an actor with `actor_role` may act on a member holding
    `target_role`, or hand that role out. Unknown roles are denied."""
    return target_role in MANAGEABLE_ROLES.get(actor_role, frozenset())


# Ticket permissions an agent may exercise ONLY on tickets assigned to them.
# Owners and admins are unrestricted (they hold these via ALL_PERMISSIONS) and
# customers never hold them. Like MANAGEABLE_ROLES, this rule depends on the
# target (here: whether the actor is the ticket's assignee), so it cannot live
# in the flat ROLE_PERMISSIONS matrix and is checked in the ticket endpoints.
AGENT_ASSIGNED_ONLY_PERMISSIONS = frozenset(
    {TICKET_CHANGE_STATUS, TICKET_CHANGE_PRIORITY}
)


def can_act_on_ticket(actor_role, permission: str, *, is_assignee: bool) -> bool:
    """True if `actor_role` may exercise `permission` on a ticket.

    Most ticket permissions depend only on the role. `ticket.change_status`
    and `ticket.change_priority` are the exception: an agent may exercise them
    only on a ticket they are assigned to, so the caller must pass whether the
    actor is that ticket's assignee.
    """
    if not role_has_permission(actor_role, permission):
        return False
    if permission in AGENT_ASSIGNED_ONLY_PERMISSIONS and actor_role == Role.AGENT:
        return is_assignee
    return True
