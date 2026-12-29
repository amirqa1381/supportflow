from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.organizations.invitations import generate_token
from apps.organizations.models import (
    Invitation,
    InvitationStatus,
    Organization,
    Role,
)

pytestmark = pytest.mark.django_db


def make_org(slug="acme"):
    return Organization.objects.create(name=slug.title(), slug=slug)


def build(org, email="anna@example.com", **extra):
    """An UNSAVED invitation. Saving it with bulk_create skips save()."""
    extra.setdefault("role", Role.AGENT)
    extra.setdefault("expires_at", timezone.now() + timedelta(days=7))
    extra.setdefault("token_hash", generate_token()[1])
    return Invitation(organization=org, email=email, **extra)


def make_invitation(org, email="anna@example.com", **extra):
    invitation = build(org, email, **extra)
    invitation.save()
    return invitation


def test_email_is_trimmed_and_lowercased_on_save():
    invitation = make_invitation(make_org(), email="  Anna@Example.COM ")

    invitation.refresh_from_db()
    assert invitation.email == "anna@example.com"


def test_db_rejects_a_second_pending_invitation_for_the_same_email():
    org = make_org()
    make_invitation(org, "anna@example.com")

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            # bulk_create skips save(), so the email is NOT lowercased here:
            # only the Lower("email") partial unique index can stop this.
            Invitation.objects.bulk_create([build(org, "ANNA@example.com")])


@pytest.mark.parametrize(
    "finished_status",
    [InvitationStatus.ACCEPTED, InvitationStatus.REVOKED, InvitationStatus.EXPIRED],
)
def test_same_email_can_be_invited_again_after_the_first_one_is_finished(
    finished_status,
):
    org = make_org()
    extra = {"accepted_at": timezone.now()} if finished_status == "accepted" else {}
    make_invitation(org, status=finished_status, **extra)

    make_invitation(org)  # a new PENDING one is fine

    assert Invitation.objects.filter(organization=org).count() == 2


def test_same_email_can_have_pending_invitations_in_different_organizations():
    make_invitation(make_org("one"))
    make_invitation(make_org("two"))

    assert Invitation.objects.count() == 2


@pytest.mark.parametrize("bad_role", ["owner", "superhero"])
def test_db_rejects_owner_and_unknown_roles(bad_role):
    org = make_org()

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Invitation.objects.bulk_create([build(org, role=bad_role)])


def test_db_rejects_an_unknown_status():
    org = make_org()

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Invitation.objects.bulk_create([build(org, status="declined")])


def test_db_rejects_an_accepted_invitation_without_a_timestamp():
    org = make_org()

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Invitation.objects.bulk_create(
                [build(org, status=InvitationStatus.ACCEPTED, accepted_at=None)]
            )


def test_db_rejects_a_duplicate_token_hash():
    org = make_org()
    same_hash = generate_token()[1]

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Invitation.objects.bulk_create(
                [
                    build(org, "anna@example.com", token_hash=same_hash),
                    build(org, "bob@example.com", token_hash=same_hash),
                ]
            )


def test_deleting_the_inviter_keeps_the_invitation(user):
    invitation = make_invitation(make_org(), invited_by=user)

    user.delete()

    invitation.refresh_from_db()
    assert invitation.invited_by is None


def test_is_expired_follows_expires_at():
    org = make_org()
    past = make_invitation(
        org, "old@example.com", expires_at=timezone.now() - timedelta(seconds=1)
    )
    future = make_invitation(
        org, "new@example.com", expires_at=timezone.now() + timedelta(days=1)
    )

    assert past.is_expired is True
    assert future.is_expired is False
