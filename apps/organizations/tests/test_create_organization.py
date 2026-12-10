from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.organizations.models import Membership, Organization, Role
from apps.organizations.serializers import OrganizationCreateSerializer

URL = "/api/organizations/"

pytestmark = pytest.mark.django_db


def test_create_organization_success(auth_client, user):
    response = auth_client.post(
        URL, {"name": "Acme Inc", "slug": "acme"}, format="json"
    )

    assert response.status_code == 201
    assert set(response.data) == {"id", "name", "slug"}
    org = Organization.objects.get(slug="acme")
    assert response.data["id"] == str(org.id)
    membership = Membership.objects.get(organization=org)
    assert membership.user == user
    assert membership.role == Role.OWNER
    assert membership.is_active is True


def test_slug_is_stored_lowercase(auth_client):
    response = auth_client.post(
        URL, {"name": "Acme", "slug": "Acme-HQ"}, format="json"
    )

    assert response.status_code == 201
    assert Organization.objects.filter(slug="acme-hq").exists()


def test_requires_authentication(api_client):
    response = api_client.post(URL, {"name": "Acme", "slug": "acme"}, format="json")

    assert response.status_code == 401
    assert Organization.objects.count() == 0


def test_privileged_fields_in_body_are_ignored(auth_client, user):
    response = auth_client.post(
        URL,
        {
            "name": "Acme",
            "slug": "acme",
            "is_active": False,
            "settings": {"hacked": True},
            "role": "admin",
            "user": "00000000-0000-0000-0000-000000000000",
        },
        format="json",
    )

    assert response.status_code == 201
    # Prove it from the database, not from the response.
    org = Organization.objects.get(slug="acme")
    assert org.is_active is True
    assert org.settings == {}
    membership = Membership.objects.get(organization=org)
    assert membership.role == Role.OWNER
    assert membership.user == user


def test_duplicate_slug_differing_by_case_is_rejected(auth_client):
    Organization.objects.create(name="Existing", slug="acme")

    response = auth_client.post(URL, {"name": "New", "slug": "ACME"}, format="json")

    assert response.status_code == 400
    assert "slug" in response.data
    assert Organization.objects.count() == 1


def test_invalid_slug_is_rejected(auth_client):
    response = auth_client.post(
        URL, {"name": "Acme", "slug": "not valid!"}, format="json"
    )

    assert response.status_code == 400
    assert "slug" in response.data


def test_name_is_required(auth_client):
    response = auth_client.post(URL, {"slug": "acme"}, format="json")

    assert response.status_code == 400
    assert "name" in response.data


def test_name_does_not_need_to_be_unique(auth_client, make_user):
    auth_client.post(URL, {"name": "Acme", "slug": "acme-one"}, format="json")
    other_client = APIClient()
    other_client.force_authenticate(user=make_user("other@example.com"))

    response = other_client.post(
        URL, {"name": "Acme", "slug": "acme-two"}, format="json"
    )

    assert response.status_code == 201


def test_slug_race_is_a_400_not_a_500(auth_client):
    Organization.objects.create(name="Existing", slug="acme")

    # Simulate losing the race: the friendly check passes (only lowercases),
    # so the database constraint is what stops the duplicate.
    with patch.object(
        OrganizationCreateSerializer,
        "validate_slug",
        side_effect=lambda value: value.lower(),
    ):
        response = auth_client.post(
            URL, {"name": "New", "slug": "ACME"}, format="json"
        )

    assert response.status_code == 400
    assert "slug" in response.data
    assert Organization.objects.count() == 1


def test_membership_failure_rolls_back_the_organization(auth_client):
    with patch.object(
        Membership.objects, "create", side_effect=RuntimeError("boom")
    ):
        with pytest.raises(RuntimeError):
            auth_client.post(URL, {"name": "Acme", "slug": "acme"}, format="json")

    # Atomicity: no organization without its owner membership.
    assert Organization.objects.count() == 0
    assert Membership.objects.count() == 0


def test_creation_is_throttled(auth_client):
    for i in range(10):
        response = auth_client.post(
            URL, {"name": f"Org {i}", "slug": f"org-{i}"}, format="json"
        )
        assert response.status_code == 201

    response = auth_client.post(
        URL, {"name": "Org 11", "slug": "org-11"}, format="json"
    )

    assert response.status_code == 429