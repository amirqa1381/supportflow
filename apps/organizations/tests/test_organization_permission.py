import uuid

import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.organizations.models import Membership, Organization, Role

pytestmark = [
    pytest.mark.django_db,
    # Replaces ROOT_URLCONF for this module: only the demo route exists here.
    pytest.mark.urls("apps.organizations.tests.rbac_test_urls"),
]


def demo_url(org_id):
    return f"/orgs/{org_id}/demo/"


def make_org(slug, **extra):
    return Organization.objects.create(name=slug.title(), slug=slug, **extra)


def join(user, org, role=Role.AGENT, is_active=True):
    return Membership.objects.create(
        user=user, organization=org, role=role, is_active=is_active
    )


# --- authentication comes first ------------------------------------------------


def test_no_token_is_401(api_client):
    org = make_org("acme")

    response = api_client.get(demo_url(org.id))

    assert response.status_code == 401


# --- the happy path ------------------------------------------------------------


@pytest.mark.parametrize("role", list(Role))
def test_every_role_can_view(auth_client, user, role):
    org = make_org("acme")
    join(user, org, role)

    response = auth_client.get(demo_url(org.id))

    assert response.status_code == 200
    assert response.data["role"] == role
    assert response.data["organization"] == str(org.id)


# --- tenant isolation: 404, never 403 --------------------------------------------


def test_non_member_gets_404(auth_client):
    org = make_org("acme")

    response = auth_client.get(demo_url(org.id))

    assert response.status_code == 404


def test_member_of_another_organization_gets_404(auth_client, user):
    """Cross-tenant negative test."""
    mine = make_org("mine")
    theirs = make_org("theirs")
    join(user, mine, Role.OWNER)  # a powerful role, but in the WRONG tenant

    # Sanity check: the user's own organization works, so the 404 below
    # is caused by the tenant boundary and not by a broken setup.
    assert auth_client.get(demo_url(mine.id)).status_code == 200

    response = auth_client.get(demo_url(theirs.id))

    assert response.status_code == 404


def test_owner_role_elsewhere_does_not_leak_into_another_tenant(
    auth_client, user, make_user
):
    """Being owner of org A must not allow a PATCH on org B."""
    a = make_org("org-a")
    b = make_org("org-b")
    join(user, a, Role.OWNER)
    join(make_user("boss@example.com"), b, Role.OWNER)

    response = auth_client.patch(demo_url(b.id), {}, format="json")

    assert response.status_code == 404


def test_inactive_membership_gets_404(auth_client, user):
    org = make_org("acme")
    join(user, org, Role.OWNER, is_active=False)

    response = auth_client.get(demo_url(org.id))

    assert response.status_code == 404


def test_inactive_organization_gets_404_even_for_the_owner(auth_client, user):
    org = make_org("acme", is_active=False)
    join(user, org, Role.OWNER)

    response = auth_client.get(demo_url(org.id))

    assert response.status_code == 404


def test_unknown_organization_gets_404(auth_client):
    response = auth_client.get(demo_url(uuid.uuid4()))

    assert response.status_code == 404


@pytest.mark.parametrize(
    "bad_id", ["not-a-uuid", "123", "00000000-0000-0000-0000-00000000000"]
)
def test_malformed_org_id_gets_404_not_500(auth_client, bad_id):
    response = auth_client.get(demo_url(bad_id))

    assert response.status_code == 404


def test_missing_and_foreign_organizations_look_identical(auth_client):
    """Enumeration defense: the caller must not learn which ids exist."""
    foreign = make_org("foreign")  # exists, but the user is not a member

    missing = auth_client.get(demo_url(uuid.uuid4()))
    existing = auth_client.get(demo_url(foreign.id))

    assert missing.status_code == existing.status_code == 404
    assert missing.data == existing.data


# --- authorization inside the tenant: 403 -------------------------------------


@pytest.mark.parametrize(
    "role, expected_status",
    [
        (Role.OWNER, 200),
        (Role.ADMIN, 200),
        (Role.AGENT, 403),
        (Role.CUSTOMER, 403),
    ],
)
def test_update_permission_depends_on_the_role(
    auth_client, user, role, expected_status
):
    org = make_org("acme")
    join(user, org, role)

    response = auth_client.patch(demo_url(org.id), {}, format="json")

    assert response.status_code == expected_status


def test_method_not_listed_in_required_permissions_is_denied(auth_client, user):
    org = make_org("acme")
    join(user, org, Role.OWNER)  # even the most powerful role

    response = auth_client.delete(demo_url(org.id))

    assert response.status_code == 403


# --- the database is checked on EVERY request ------------------------------------


def test_role_and_status_changes_take_effect_immediately(auth_client, user):
    org = make_org("acme")
    membership = join(user, org, Role.ADMIN)
    url = demo_url(org.id)
    assert auth_client.patch(url, {}, format="json").status_code == 200

    membership.role = Role.CUSTOMER
    membership.save(update_fields=["role"])
    assert auth_client.patch(url, {}, format="json").status_code == 403

    membership.is_active = False
    membership.save(update_fields=["is_active"])
    assert auth_client.patch(url, {}, format="json").status_code == 404


def test_permission_check_uses_a_single_query(
    auth_client, user, django_assert_num_queries
):
    org = make_org("acme")
    join(user, org, Role.OWNER)

    # One query: membership joined with its organization (select_related).
    # force_authenticate means no query for the user itself.
    with django_assert_num_queries(1):
        response = auth_client.get(demo_url(org.id))

    assert response.status_code == 200


# --- hardening: the class must not depend on its caller ---------------------------


def test_anonymous_caller_is_401_even_without_is_authenticated(api_client):
    org = make_org("acme")

    response = api_client.get(f"/orgs/{org.id}/only-org-permission/")

    assert response.status_code == 401


def test_view_without_required_permissions_is_a_configuration_error(auth_client):
    org = make_org("acme")
    # The user is NOT a member: the mistake must still surface, not hide
    # behind a 404.
    with pytest.raises(ImproperlyConfigured):
        auth_client.get(f"/orgs/{org.id}/misconfigured/")


def test_route_without_org_id_is_a_configuration_error(auth_client):
    with pytest.raises(ImproperlyConfigured):
        auth_client.get("/no-org/")


def test_head_request_uses_the_get_permission(auth_client, user):
    org = make_org("acme")
    other = make_org("other")
    join(user, org, Role.CUSTOMER)  # the lowest role may still view

    assert auth_client.head(demo_url(org.id)).status_code == 200
    # HEAD must not weaken the tenant boundary either.
    assert auth_client.head(demo_url(other.id)).status_code == 404
