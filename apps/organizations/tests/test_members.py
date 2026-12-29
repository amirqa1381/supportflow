import uuid
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.organizations.models import Membership, Organization, Role
from apps.organizations.views import MemberDetailView

pytestmark = pytest.mark.django_db


def org_url(org):
    return f"/api/organizations/{org.id}/"


def members_url(org):
    return f"{org_url(org)}members/"


def member_url(org, membership):
    return f"{members_url(org)}{membership.id}/"


def make_org(slug="acme", **extra):
    return Organization.objects.create(name=slug.title(), slug=slug, **extra)


def join(user, org, role=Role.AGENT, is_active=True):
    return Membership.objects.create(
        user=user, organization=org, role=role, is_active=is_active
    )


@pytest.fixture
def org():
    return make_org()


@pytest.fixture
def add_member(make_user, org):
    """Create one more member (a new user) in `org`, or in `target_org`."""
    counter = {"n": 0}

    def _add(role, is_active=True, target_org=None):
        counter["n"] += 1
        member_user = make_user(f"member{counter['n']}@example.com")
        return join(member_user, target_org or org, role, is_active)

    return _add


# --- GET members: who can list ------------------------------------------------


def test_member_list_requires_authentication(api_client, org):
    assert api_client.get(members_url(org)).status_code == 401


@pytest.mark.parametrize(
    "role, expected_status",
    [
        (Role.OWNER, 200),
        (Role.ADMIN, 200),
        (Role.AGENT, 200),
        (Role.CUSTOMER, 403),  # customers must not see other customers' emails
    ],
)
def test_member_list_permission_depends_on_the_role(
    auth_client, user, org, add_member, role, expected_status
):
    join(user, org, role)
    add_member(Role.AGENT)

    assert auth_client.get(members_url(org)).status_code == expected_status


def test_non_member_gets_404_on_the_member_list(auth_client, org):
    assert auth_client.get(members_url(org)).status_code == 404


def test_member_of_another_organization_gets_404_on_the_member_list(
    auth_client, user, org
):
    mine = make_org("mine")
    join(user, mine, Role.OWNER)

    assert auth_client.get(members_url(mine)).status_code == 200
    assert auth_client.get(members_url(org)).status_code == 404


def test_list_shows_only_active_members_of_this_organization(
    auth_client, user, org, add_member
):
    join(user, org, Role.OWNER)
    add_member(Role.AGENT, is_active=False)  # removed: must be hidden
    add_member(Role.AGENT, target_org=make_org("other"))  # other tenant: hidden
    visible = add_member(Role.CUSTOMER)

    response = auth_client.get(members_url(org))

    emails = [item["user"]["email"] for item in response.data["results"]]
    assert sorted(emails) == sorted(["owner@example.com", visible.user.email])
    assert response.data["count"] == 2


def test_list_exposes_only_whitelisted_fields(auth_client, user, org, add_member):
    join(user, org, Role.OWNER)
    add_member(Role.AGENT)

    response = auth_client.get(members_url(org))

    item = response.data["results"][0]
    assert set(item) == {"id", "role", "joined_at", "user"}
    assert set(item["user"]) == {"id", "email", "first_name", "last_name"}
    body = response.content.decode()
    assert "password" not in body
    assert "is_staff" not in body


def test_list_query_count_does_not_grow_with_the_number_of_members(
    auth_client, user, org, add_member
):
    join(user, org, Role.OWNER)
    add_member(Role.AGENT)
    with CaptureQueriesContext(connection) as few:
        assert auth_client.get(members_url(org)).status_code == 200

    for _ in range(7):
        add_member(Role.AGENT)
    with CaptureQueriesContext(connection) as many:
        assert auth_client.get(members_url(org)).status_code == 200

    assert len(many) == len(few)


# --- PATCH: changing a role -------------------------------------------------------


@pytest.mark.parametrize(
    "actor_role, start_role, new_role",
    [
        (Role.OWNER, Role.AGENT, Role.ADMIN),
        (Role.OWNER, Role.CUSTOMER, Role.AGENT),
        (Role.OWNER, Role.ADMIN, Role.AGENT),
        (Role.OWNER, Role.AGENT, Role.OWNER),
        (Role.ADMIN, Role.AGENT, Role.CUSTOMER),
        (Role.ADMIN, Role.CUSTOMER, Role.AGENT),
    ],
)
def test_allowed_role_changes(
    auth_client, user, org, add_member, actor_role, start_role, new_role
):
    join(user, org, actor_role)
    target = add_member(start_role)

    response = auth_client.patch(
        member_url(org, target), {"role": new_role}, format="json"
    )

    assert response.status_code == 200
    assert response.data["role"] == new_role
    assert response.data["id"] == str(target.id)
    target.refresh_from_db()
    assert target.role == new_role


@pytest.mark.parametrize(
    "actor_role, start_role, new_role",
    [
        (Role.ADMIN, Role.AGENT, Role.ADMIN),  # an admin cannot grant admin
        (Role.ADMIN, Role.AGENT, Role.OWNER),  # ...or owner
        (Role.ADMIN, Role.ADMIN, Role.AGENT),  # ...or touch another admin
        (Role.ADMIN, Role.OWNER, Role.AGENT),  # ...or touch an owner
        (Role.AGENT, Role.CUSTOMER, Role.AGENT),  # no permission at all
        (Role.CUSTOMER, Role.AGENT, Role.CUSTOMER),  # no permission at all
    ],
)
def test_denied_role_changes_leave_the_database_unchanged(
    auth_client, user, org, add_member, actor_role, start_role, new_role
):
    join(user, org, actor_role)
    target = add_member(start_role)

    response = auth_client.patch(
        member_url(org, target), {"role": new_role}, format="json"
    )

    assert response.status_code == 403
    target.refresh_from_db()
    assert target.role == start_role


@pytest.mark.parametrize(
    "actor_role, new_role",
    [(Role.OWNER, Role.ADMIN), (Role.ADMIN, Role.OWNER)],
)
def test_nobody_can_change_their_own_role(
    auth_client, user, org, add_member, actor_role, new_role
):
    actor = join(user, org, actor_role)
    add_member(Role.OWNER)  # another owner exists, so this is not a last-owner case

    response = auth_client.patch(
        member_url(org, actor), {"role": new_role}, format="json"
    )

    assert response.status_code == 403
    actor.refresh_from_db()
    assert actor.role == actor_role


def test_owner_can_demote_another_owner_but_never_themselves(
    auth_client, user, org, add_member
):
    me = join(user, org, Role.OWNER)
    other_owner = add_member(Role.OWNER)

    first = auth_client.patch(
        member_url(org, other_owner), {"role": "agent"}, format="json"
    )
    second = auth_client.patch(member_url(org, me), {"role": "agent"}, format="json")

    assert first.status_code == 200
    assert second.status_code == 403
    me.refresh_from_db()
    other_owner.refresh_from_db()
    assert me.role == Role.OWNER  # the organization still has an owner
    assert other_owner.role == Role.AGENT


def test_invalid_role_is_rejected(auth_client, user, org, add_member):
    join(user, org, Role.OWNER)
    target = add_member(Role.AGENT)

    response = auth_client.patch(
        member_url(org, target), {"role": "superhero"}, format="json"
    )

    assert response.status_code == 400
    assert "role" in response.data
    target.refresh_from_db()
    assert target.role == Role.AGENT


def test_role_is_required(auth_client, user, org, add_member):
    join(user, org, Role.OWNER)
    target = add_member(Role.AGENT)

    response = auth_client.patch(member_url(org, target), {}, format="json")

    assert response.status_code == 400
    assert "role" in response.data


def test_fields_other_than_role_in_the_body_are_ignored(
    auth_client, user, org, add_member
):
    join(user, org, Role.OWNER)
    target = add_member(Role.AGENT)
    original_user_id = target.user_id
    other_org = make_org("other")

    response = auth_client.patch(
        member_url(org, target),
        {
            "role": "customer",
            "is_active": False,
            "user": str(uuid.uuid4()),
            "organization": str(other_org.id),
        },
        format="json",
    )

    assert response.status_code == 200
    target.refresh_from_db()
    assert target.role == Role.CUSTOMER
    assert target.is_active is True
    assert target.user_id == original_user_id
    assert target.organization_id == org.id


def test_actor_demoted_during_the_request_is_rechecked(
    auth_client, user, org, add_member
):
    """The role is re-read under the lock, so a stale permission check fails."""
    actor = join(user, org, Role.ADMIN)
    target = add_member(Role.AGENT)
    original = MemberDetailView._lock_rows

    def demote_then_lock(self, target_pk):
        # Simulates the actor being demoted after the permission check ran
        # and before the locked re-read.
        Membership.objects.filter(pk=actor.pk).update(role=Role.CUSTOMER)
        return original(self, target_pk)

    with patch.object(MemberDetailView, "_lock_rows", demote_then_lock):
        response = auth_client.patch(
            member_url(org, target), {"role": "customer"}, format="json"
        )

    assert response.status_code == 403
    target.refresh_from_db()
    assert target.role == Role.AGENT


def test_last_owner_cannot_be_demoted_even_if_the_policy_allowed_it(
    auth_client, user, org, add_member
):
    """
    Defense in depth. With the current rules this state cannot be reached by
    normal requests (only an owner may touch an owner, and nobody may touch
    themselves), so we force the policy to say yes and check the safety net.
    """
    join(user, org, Role.ADMIN)
    sole_owner = add_member(Role.OWNER)

    with patch("apps.organizations.views.can_manage_role", return_value=True):
        response = auth_client.patch(
            member_url(org, sole_owner), {"role": "agent"}, format="json"
        )

    assert response.status_code == 400
    sole_owner.refresh_from_db()
    assert sole_owner.role == Role.OWNER


# --- DELETE: removing a member -----------------------------------------------------


@pytest.mark.parametrize(
    "actor_role, target_role, expected_status",
    [
        (Role.ADMIN, Role.AGENT, 204),
        (Role.ADMIN, Role.CUSTOMER, 204),
        (Role.ADMIN, Role.ADMIN, 403),
        (Role.ADMIN, Role.OWNER, 403),
        (Role.OWNER, Role.ADMIN, 204),
        (Role.OWNER, Role.OWNER, 204),
        (Role.AGENT, Role.CUSTOMER, 403),
        (Role.CUSTOMER, Role.AGENT, 403),
    ],
)
def test_who_may_remove_whom(
    auth_client, user, org, add_member, actor_role, target_role, expected_status
):
    join(user, org, actor_role)
    target = add_member(target_role)

    response = auth_client.delete(member_url(org, target))

    assert response.status_code == expected_status
    target.refresh_from_db()
    assert target.is_active is (expected_status != 204)


def test_removal_is_a_soft_delete(auth_client, user, org, add_member):
    join(user, org, Role.OWNER)
    target = add_member(Role.AGENT)

    response = auth_client.delete(member_url(org, target))

    assert response.status_code == 204
    row = Membership.objects.get(pk=target.pk)  # the row still exists
    assert row.is_active is False
    assert row.role == Role.AGENT
    listed = auth_client.get(members_url(org))
    assert str(target.id) not in [item["id"] for item in listed.data["results"]]


def test_nobody_can_remove_themselves(auth_client, user, org, add_member):
    me = join(user, org, Role.OWNER)
    add_member(Role.OWNER)

    response = auth_client.delete(member_url(org, me))

    assert response.status_code == 403
    me.refresh_from_db()
    assert me.is_active is True


def test_removed_member_loses_access_immediately(auth_client, user, org, make_user):
    join(user, org, Role.OWNER)
    member_user = make_user("leaver@example.com")
    membership = join(member_user, org, Role.AGENT)
    member_client = APIClient()
    member_client.force_authenticate(user=member_user)
    assert member_client.get(org_url(org)).status_code == 200

    assert auth_client.delete(member_url(org, membership)).status_code == 204

    assert member_client.get(org_url(org)).status_code == 404


def test_last_owner_cannot_be_removed_even_if_the_policy_allowed_it(
    auth_client, user, org, add_member
):
    """Defense in depth, same idea as the demotion test above."""
    join(user, org, Role.ADMIN)
    sole_owner = add_member(Role.OWNER)

    with patch("apps.organizations.views.can_manage_role", return_value=True):
        response = auth_client.delete(member_url(org, sole_owner))

    assert response.status_code == 400
    sole_owner.refresh_from_db()
    assert sole_owner.is_active is True


# --- tenant isolation and bad ids ----------------------------------------------------


def test_member_id_from_another_organization_gets_404(
    auth_client, user, org, add_member
):
    """Cross-tenant IDOR test: the other tenant's data must not change."""
    mine = make_org("mine")
    join(user, mine, Role.OWNER)
    victim = add_member(Role.AGENT)  # a member of `org`, not of `mine`

    # Through my own organization's URL: the id is not in my tenant.
    patched = auth_client.patch(
        member_url(mine, victim), {"role": "admin"}, format="json"
    )
    deleted = auth_client.delete(member_url(mine, victim))
    # Through their organization's URL: I am not a member there at all.
    patched_there = auth_client.patch(
        member_url(org, victim), {"role": "admin"}, format="json"
    )

    assert patched.status_code == deleted.status_code == 404
    assert patched_there.status_code == 404
    victim.refresh_from_db()
    assert victim.role == Role.AGENT
    assert victim.is_active is True


def test_unknown_member_id_gets_404(auth_client, user, org):
    join(user, org, Role.OWNER)
    url = f"{members_url(org)}{uuid.uuid4()}/"

    assert auth_client.patch(url, {"role": "agent"}, format="json").status_code == 404
    assert auth_client.delete(url).status_code == 404


def test_inactive_member_cannot_be_changed_or_removed(
    auth_client, user, org, add_member
):
    join(user, org, Role.OWNER)
    gone = add_member(Role.AGENT, is_active=False)

    patched = auth_client.patch(member_url(org, gone), {"role": "admin"}, format="json")
    deleted = auth_client.delete(member_url(org, gone))

    assert patched.status_code == deleted.status_code == 404


# --- methods and authentication -------------------------------------------------------


def test_get_on_a_single_member_is_not_available(auth_client, user, org, add_member):
    join(user, org, Role.OWNER)
    target = add_member(Role.AGENT)

    # Denied by the permission class before the method is even considered.
    assert auth_client.get(member_url(org, target)).status_code == 403


def test_member_changes_require_authentication(api_client, org, add_member):
    target = add_member(Role.AGENT)

    patched = api_client.patch(
        member_url(org, target), {"role": "admin"}, format="json"
    )
    deleted = api_client.delete(member_url(org, target))

    assert patched.status_code == deleted.status_code == 401
    target.refresh_from_db()
    assert target.role == Role.AGENT
    assert target.is_active is True
