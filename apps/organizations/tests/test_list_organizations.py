import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import User
from apps.organizations.models import Membership, Organization, Role

URL = "/api/organizations/"

pytestmark = pytest.mark.django_db


def make_org(slug, name=None, **extra):
    return Organization.objects.create(name=name or slug.title(), slug=slug, **extra)


def join(user, org, role=Role.AGENT, is_active=True):
    return Membership.objects.create(
        user=user, organization=org, role=role, is_active=is_active
    )


def slugs(response):
    return [item["slug"] for item in response.data["results"]]


def test_requires_authentication(api_client):
    response = api_client.get(URL)

    assert response.status_code == 401


def test_user_sees_only_their_own_organizations(auth_client, user, make_user):
    """Cross-tenant negative test: another tenant's data must be absent."""
    bob = make_user("bob@example.com")
    mine = make_org("mine")
    theirs = make_org("theirs")
    join(user, mine, Role.OWNER)
    join(bob, theirs, Role.OWNER)

    response = auth_client.get(URL)

    assert response.status_code == 200
    assert slugs(response) == ["mine"]
    assert response.data["count"] == 1
    assert str(theirs.id) not in str(response.data)


def test_user_in_several_organizations_sees_each_once_in_name_order(auth_client, user):
    for slug, name in [("b-org", "B Org"), ("a-org", "A Org"), ("c-org", "C Org")]:
        join(user, make_org(slug, name))

    response = auth_client.get(URL)

    assert response.status_code == 200
    assert slugs(response) == ["a-org", "b-org", "c-org"]
    assert response.data["count"] == 3


def test_inactive_membership_hides_the_organization(auth_client, user):
    join(user, make_org("visible"))
    join(user, make_org("removed"), is_active=False)

    response = auth_client.get(URL)

    assert slugs(response) == ["visible"]


def test_customer_membership_also_lists_the_organization(auth_client, user):
    join(user, make_org("shop"), role=Role.CUSTOMER)

    response = auth_client.get(URL)

    assert slugs(response) == ["shop"]


def test_inactive_organization_is_hidden(auth_client, user):
    join(user, make_org("active"))
    join(user, make_org("suspended", is_active=False))

    response = auth_client.get(URL)

    assert slugs(response) == ["active"]


def test_response_exposes_only_whitelisted_fields(auth_client, user):
    join(user, make_org("acme", settings={"secret": "value"}))

    response = auth_client.get(URL)

    item = response.data["results"][0]
    assert set(item) == {"id", "name", "slug"}
    assert "settings" not in item


def test_list_is_paginated_and_counts_only_my_organizations(
    auth_client, user, make_user
):
    other = make_user("other@example.com")
    mine = Organization.objects.bulk_create(
        [Organization(name=f"Mine {i:02d}", slug=f"mine-{i:02d}") for i in range(25)]
    )
    theirs = Organization.objects.bulk_create(
        [Organization(name=f"Theirs {i}", slug=f"theirs-{i}") for i in range(5)]
    )
    Membership.objects.bulk_create(
        [Membership(user=user, organization=org, role=Role.AGENT) for org in mine]
        + [Membership(user=other, organization=org, role=Role.AGENT) for org in theirs]
    )

    response = auth_client.get(URL)

    assert response.status_code == 200
    assert response.data["count"] == 25
    assert len(response.data["results"]) == 20
    assert response.data["next"] is not None


def test_query_count_does_not_grow_with_the_number_of_organizations(auth_client, user):
    join(user, make_org("first"))
    with CaptureQueriesContext(connection) as one_org:
        assert auth_client.get(URL).status_code == 200

    for i in range(5):
        join(user, make_org(f"extra-{i}"))
    with CaptureQueriesContext(connection) as many_orgs:
        assert auth_client.get(URL).status_code == 200

    assert len(many_orgs) == len(one_org)


def test_created_organization_shows_up_in_the_list(auth_client):
    created = auth_client.post(URL, {"name": "Acme", "slug": "acme"}, format="json")
    assert created.status_code == 201

    response = auth_client.get(URL)

    assert slugs(response) == ["acme"]


def test_listing_does_not_consume_the_creation_throttle(auth_client):
    # The creation limit is 10 per hour. More than 10 GETs must not use it up.
    for _ in range(12):
        assert auth_client.get(URL).status_code == 200

    response = auth_client.post(URL, {"name": "Acme", "slug": "acme"}, format="json")

    assert response.status_code == 201


@pytest.mark.django_db
def test_removed_member_does_not_see_org_even_if_others_are_active(
    auth_client, user
):
    other = User.objects.create_user(
        email="other@example.com",
        password="Str0ng-Passw0rd!",
        first_name="Ali",
        last_name="Karimi",
    )
    removed_org = Organization.objects.create(name="Removed", slug="removed")
    visible_org = Organization.objects.create(name="Visible", slug="visible")

    Membership.objects.create(
        user=user, organization=removed_org, role="agent", is_active=False
    )
    Membership.objects.create(user=other, organization=removed_org, role="owner")
    Membership.objects.create(user=user, organization=visible_org, role="owner")

    response = auth_client.get("/api/organizations/")

    assert response.status_code == 200
    ids = [item["id"] for item in response.data["results"]]
    assert ids == [str(visible_org.id)]