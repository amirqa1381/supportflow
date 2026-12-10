import pytest
from django.db import IntegrityError, transaction

from apps.organizations.models import Membership, Organization, Role

pytestmark = pytest.mark.django_db


def test_slug_is_lowercased_on_save():
    org = Organization.objects.create(name="Acme", slug="ACME")
    org.refresh_from_db()
    assert org.slug == "acme"


def test_db_rejects_slugs_differing_only_by_case():
    Organization.objects.create(name="Acme", slug="acme")
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            # bulk_create skips save(), so nothing lowercases "ACME" here.
            # Only the Lower("slug") constraint in PostgreSQL can stop this.
            Organization.objects.bulk_create(
                [Organization(name="Other", slug="ACME")]
            )


def test_db_rejects_duplicate_membership(user):
    org = Organization.objects.create(name="Acme", slug="acme")
    Membership.objects.create(user=user, organization=org, role=Role.OWNER)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Membership.objects.create(user=user, organization=org, role=Role.AGENT)


def test_db_rejects_invalid_role(user):
    org = Organization.objects.create(name="Acme", slug="acme")
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            # bulk_create skips full_clean(), so choices are not checked.
            # Only the CHECK constraint can reject "superhero".
            Membership.objects.bulk_create(
                [Membership(user=user, organization=org, role="superhero")]
            )


def test_deleting_inviter_keeps_membership(make_user):
    inviter = make_user("inviter@example.com")
    member = make_user("member@example.com")
    org = Organization.objects.create(name="Acme", slug="acme")
    membership = Membership.objects.create(
        user=member,
        organization=org,
        role=Role.AGENT,
        invited_by=inviter,
    )

    inviter.delete()

    # The Python object is stale: it does not know the DB changed.
    membership.refresh_from_db()
    assert membership.invited_by is None
    assert Membership.objects.filter(pk=membership.pk).exists()