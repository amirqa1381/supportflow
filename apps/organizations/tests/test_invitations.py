import re
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from apps.organizations.invitations import generate_token, hash_token, new_expiry
from apps.organizations.models import (
    Invitation,
    InvitationStatus,
    Membership,
    Organization,
    Role,
)

pytestmark = pytest.mark.django_db

ACCEPT_URL = "/api/invitations/accept/"


def invitations_url(org):
    return f"/api/organizations/{org.id}/invitations/"


def invitation_url(org, invitation):
    return f"{invitations_url(org)}{invitation.id}/"


def make_org(slug="acme", **extra):
    return Organization.objects.create(name=slug.title(), slug=slug, **extra)


def join(user, org, role=Role.AGENT, is_active=True):
    return Membership.objects.create(
        user=user, organization=org, role=role, is_active=is_active
    )


def make_invitation(org, email="invitee@example.com", **extra):
    """Create an invitation directly. Returns (invitation, raw_token)."""
    raw_token, token_hash = generate_token()
    extra.setdefault("role", Role.AGENT)
    extra.setdefault("expires_at", new_expiry())
    invitation = Invitation.objects.create(
        organization=org, email=email, token_hash=token_hash, **extra
    )
    return invitation, raw_token


def accept(client, token):
    return client.post(ACCEPT_URL, {"token": token}, format="json")


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def org():
    return make_org()


# ================================ CREATE =====================================


def test_create_requires_authentication(api_client, org):
    response = api_client.post(
        invitations_url(org), {"email": "a@example.com", "role": "agent"}, format="json"
    )

    assert response.status_code == 401


@pytest.mark.parametrize("role", [Role.AGENT, Role.CUSTOMER])
def test_agent_and_customer_cannot_invite(auth_client, user, org, role):
    join(user, org, role)

    response = auth_client.post(
        invitations_url(org),
        {"email": "a@example.com", "role": "customer"},
        format="json",
    )

    assert response.status_code == 403
    assert Invitation.objects.count() == 0


def test_non_member_cannot_invite(auth_client, org):
    response = auth_client.post(
        invitations_url(org), {"email": "a@example.com", "role": "agent"}, format="json"
    )

    assert response.status_code == 404


def test_member_of_another_organization_cannot_invite(auth_client, user, org):
    join(user, make_org("mine"), Role.OWNER)

    response = auth_client.post(
        invitations_url(org), {"email": "a@example.com", "role": "agent"}, format="json"
    )

    assert response.status_code == 404
    assert Invitation.objects.count() == 0


@pytest.mark.parametrize(
    "actor_role, invited_role, expected_status",
    [
        (Role.OWNER, Role.ADMIN, 201),
        (Role.OWNER, Role.AGENT, 201),
        (Role.OWNER, Role.CUSTOMER, 201),
        (Role.ADMIN, Role.AGENT, 201),
        (Role.ADMIN, Role.CUSTOMER, 201),
        (Role.ADMIN, Role.ADMIN, 403),  # only an owner can invite an admin
    ],
)
def test_who_may_invite_which_role(
    auth_client, user, org, actor_role, invited_role, expected_status
):
    join(user, org, actor_role)

    response = auth_client.post(
        invitations_url(org),
        {"email": "anna@example.com", "role": invited_role},
        format="json",
    )

    assert response.status_code == expected_status
    assert Invitation.objects.count() == (1 if expected_status == 201 else 0)


def test_owner_role_cannot_be_invited(auth_client, user, org):
    join(user, org, Role.OWNER)

    response = auth_client.post(
        invitations_url(org),
        {"email": "anna@example.com", "role": "owner"},
        format="json",
    )

    assert response.status_code == 400
    assert "role" in response.data
    assert Invitation.objects.count() == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "role": "agent"},
        {"email": "anna@example.com", "role": "superhero"},
        {"role": "agent"},
        {"email": "anna@example.com"},
    ],
    ids=["bad-email", "bad-role", "no-email", "no-role"],
)
def test_invalid_input_is_rejected(auth_client, user, org, payload):
    join(user, org, Role.OWNER)

    response = auth_client.post(invitations_url(org), payload, format="json")

    assert response.status_code == 400
    assert Invitation.objects.count() == 0


def test_response_never_contains_the_token_or_its_hash(auth_client, user, org):
    join(user, org, Role.OWNER)

    response = auth_client.post(
        invitations_url(org),
        {"email": "anna@example.com", "role": "agent"},
        format="json",
    )

    assert response.status_code == 201
    assert set(response.data) == {
        "id",
        "email",
        "role",
        "status",
        "created_at",
        "expires_at",
    }
    stored = Invitation.objects.get()
    assert stored.token_hash not in response.content.decode()
    assert stored.status == InvitationStatus.PENDING
    assert stored.invited_by == user
    assert stored.organization == org
    assert timedelta(days=6) < stored.expires_at - timezone.now() <= timedelta(days=7)


def test_email_is_sent_once_with_a_token_that_matches_the_stored_hash(
    auth_client, user, org, django_capture_on_commit_callbacks
):
    join(user, org, Role.OWNER)

    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client.post(
            invitations_url(org),
            {"email": "anna@example.com", "role": "agent"},
            format="json",
        )

    assert response.status_code == 201
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["anna@example.com"]
    # The token is in the URL FRAGMENT, never in the query string.
    assert "?token=" not in message.body
    raw_token = re.search(r"#token=([A-Za-z0-9_-]+)", message.body).group(1)
    stored = Invitation.objects.get()
    assert stored.token_hash == hash_token(raw_token)
    assert raw_token != stored.token_hash


def test_email_is_trimmed_and_lowercased(auth_client, user, org):
    join(user, org, Role.OWNER)

    response = auth_client.post(
        invitations_url(org),
        {"email": "  Anna@Example.COM ", "role": "agent"},
        format="json",
    )

    assert response.status_code == 201
    assert Invitation.objects.get().email == "anna@example.com"


def test_active_member_cannot_be_invited(auth_client, user, org, make_user):
    join(user, org, Role.OWNER)
    join(make_user("member@example.com"), org, Role.AGENT)

    response = auth_client.post(
        invitations_url(org),
        {"email": "Member@example.com", "role": "agent"},
        format="json",
    )

    assert response.status_code == 400
    assert "email" in response.data
    assert Invitation.objects.count() == 0


def test_removed_member_can_be_invited_again(auth_client, user, org, make_user):
    join(user, org, Role.OWNER)
    join(make_user("gone@example.com"), org, Role.AGENT, is_active=False)

    response = auth_client.post(
        invitations_url(org),
        {"email": "gone@example.com", "role": "agent"},
        format="json",
    )

    assert response.status_code == 201


def test_duplicate_pending_invitation_is_refused_case_insensitively(
    auth_client, user, org
):
    join(user, org, Role.OWNER)
    url = invitations_url(org)
    first = auth_client.post(
        url, {"email": "anna@example.com", "role": "agent"}, format="json"
    )

    second = auth_client.post(
        url, {"email": "ANNA@example.com", "role": "agent"}, format="json"
    )

    assert first.status_code == 201
    assert second.status_code == 400
    assert "email" in second.data
    assert Invitation.objects.count() == 1


def test_a_revoked_invitation_does_not_block_a_new_one(auth_client, user, org):
    join(user, org, Role.OWNER)
    created = auth_client.post(
        invitations_url(org),
        {"email": "anna@example.com", "role": "agent"},
        format="json",
    )
    invitation = Invitation.objects.get(pk=created.data["id"])
    assert auth_client.delete(invitation_url(org, invitation)).status_code == 204

    again = auth_client.post(
        invitations_url(org),
        {"email": "anna@example.com", "role": "agent"},
        format="json",
    )

    assert again.status_code == 201


def test_an_expired_pending_invitation_does_not_block_a_new_one(auth_client, user, org):
    join(user, org, Role.OWNER)
    old, _ = make_invitation(
        org, "anna@example.com", expires_at=timezone.now() - timedelta(days=1)
    )

    response = auth_client.post(
        invitations_url(org),
        {"email": "anna@example.com", "role": "agent"},
        format="json",
    )

    assert response.status_code == 201
    old.refresh_from_db()
    assert old.status == InvitationStatus.EXPIRED  # flagged lazily
    pending = Invitation.objects.filter(status=InvitationStatus.PENDING)
    assert pending.count() == 1


def test_invitation_creation_is_throttled(auth_client, user, org):
    join(user, org, Role.OWNER)
    url = invitations_url(org)

    for i in range(20):
        response = auth_client.post(
            url, {"email": f"person{i}@example.com", "role": "agent"}, format="json"
        )
        assert response.status_code == 201

    response = auth_client.post(
        url, {"email": "one-too-many@example.com", "role": "agent"}, format="json"
    )

    assert response.status_code == 429


# ================================== LIST =====================================


@pytest.mark.parametrize(
    "role, expected_status",
    [(Role.OWNER, 200), (Role.ADMIN, 200), (Role.AGENT, 403), (Role.CUSTOMER, 403)],
)
def test_who_may_list_invitations(auth_client, user, org, role, expected_status):
    join(user, org, role)

    assert auth_client.get(invitations_url(org)).status_code == expected_status


def test_list_shows_only_open_invitations_of_this_organization_and_no_secrets(
    auth_client, user, org
):
    join(user, org, Role.OWNER)
    visible, _ = make_invitation(org, "open@example.com")
    make_invitation(
        org, "stale@example.com", expires_at=timezone.now() - timedelta(days=1)
    )
    make_invitation(
        org,
        "done@example.com",
        status=InvitationStatus.ACCEPTED,
        accepted_at=timezone.now(),
    )
    make_invitation(org, "revoked@example.com", status=InvitationStatus.REVOKED)
    make_invitation(make_org("other"), "elsewhere@example.com")

    response = auth_client.get(invitations_url(org))

    assert response.status_code == 200
    assert [item["email"] for item in response.data["results"]] == ["open@example.com"]
    item = response.data["results"][0]
    assert set(item) == {"id", "email", "role", "status", "created_at", "expires_at"}
    assert visible.token_hash not in response.content.decode()


def test_listing_does_not_consume_the_creation_budget(auth_client, user, org):
    join(user, org, Role.OWNER)
    for _ in range(25):
        assert auth_client.get(invitations_url(org)).status_code == 200

    response = auth_client.post(
        invitations_url(org),
        {"email": "anna@example.com", "role": "agent"},
        format="json",
    )

    assert response.status_code == 201


# ================================= REVOKE ====================================


@pytest.mark.parametrize("actor_role", [Role.OWNER, Role.ADMIN])
def test_staff_can_revoke_a_pending_invitation(auth_client, user, org, actor_role):
    join(user, org, actor_role)
    invitation, _ = make_invitation(org, role=Role.AGENT)

    response = auth_client.delete(invitation_url(org, invitation))

    assert response.status_code == 204
    invitation.refresh_from_db()
    assert invitation.status == InvitationStatus.REVOKED


def test_admin_cannot_revoke_an_admin_invitation(auth_client, user, org):
    join(user, org, Role.ADMIN)
    invitation, _ = make_invitation(org, role=Role.ADMIN)

    response = auth_client.delete(invitation_url(org, invitation))

    assert response.status_code == 403
    invitation.refresh_from_db()
    assert invitation.status == InvitationStatus.PENDING


@pytest.mark.parametrize("role", [Role.AGENT, Role.CUSTOMER])
def test_agent_and_customer_cannot_revoke(auth_client, user, org, role):
    join(user, org, role)
    invitation, _ = make_invitation(org)

    response = auth_client.delete(invitation_url(org, invitation))

    assert response.status_code == 403
    invitation.refresh_from_db()
    assert invitation.status == InvitationStatus.PENDING


def test_invitation_of_another_organization_cannot_be_revoked(auth_client, user, org):
    """Cross-tenant test: the other tenant's invitation must stay pending."""
    mine = make_org("mine")
    join(user, mine, Role.OWNER)
    victim, _ = make_invitation(org)  # belongs to `org`, not to `mine`

    through_my_org = auth_client.delete(invitation_url(mine, victim))
    through_their_org = auth_client.delete(invitation_url(org, victim))

    assert through_my_org.status_code == 404
    assert through_their_org.status_code == 404
    victim.refresh_from_db()
    assert victim.status == InvitationStatus.PENDING


def test_unknown_or_finished_invitations_cannot_be_revoked(auth_client, user, org):
    join(user, org, Role.OWNER)
    accepted, _ = make_invitation(
        org,
        "a@example.com",
        status=InvitationStatus.ACCEPTED,
        accepted_at=timezone.now(),
    )
    revoked, _ = make_invitation(org, "b@example.com", status=InvitationStatus.REVOKED)
    unknown = f"{invitations_url(org)}00000000-0000-4000-8000-000000000000/"

    assert auth_client.delete(invitation_url(org, accepted)).status_code == 404
    assert auth_client.delete(invitation_url(org, revoked)).status_code == 404
    assert auth_client.delete(unknown).status_code == 404


def test_revoked_invitation_can_no_longer_be_accepted(
    auth_client, user, org, make_user
):
    join(user, org, Role.OWNER)
    invitee = make_user("invitee@example.com")
    invitation, raw_token = make_invitation(org, "invitee@example.com")
    assert auth_client.delete(invitation_url(org, invitation)).status_code == 204

    response = accept(client_for(invitee), raw_token)

    assert response.status_code == 400
    assert not Membership.objects.filter(user=invitee, organization=org).exists()


# ================================= ACCEPT ====================================


def test_accept_requires_authentication(api_client, org):
    _, raw_token = make_invitation(org)

    assert accept(api_client, raw_token).status_code == 401


def test_accepting_creates_the_membership(auth_client, user, org):
    invitation, raw_token = make_invitation(org, user.email, role=Role.CUSTOMER)

    response = accept(auth_client, raw_token)

    assert response.status_code == 200
    assert response.data["role"] == Role.CUSTOMER
    assert response.data["organization"]["slug"] == "acme"
    membership = Membership.objects.get(user=user, organization=org)
    assert membership.role == Role.CUSTOMER
    assert membership.is_active is True
    assert membership.invited_by_id == invitation.invited_by_id
    invitation.refresh_from_db()
    assert invitation.status == InvitationStatus.ACCEPTED
    assert invitation.accepted_at is not None


def test_end_to_end_invite_by_email_then_accept(
    auth_client, user, org, make_user, django_capture_on_commit_callbacks
):
    join(user, org, Role.OWNER)
    invitee = make_user("invitee@example.com")

    with django_capture_on_commit_callbacks(execute=True):
        created = auth_client.post(
            invitations_url(org),
            {"email": "invitee@example.com", "role": "agent"},
            format="json",
        )
    assert created.status_code == 201
    raw_token = re.search(r"#token=([A-Za-z0-9_-]+)", mail.outbox[0].body).group(1)

    response = accept(client_for(invitee), raw_token)

    assert response.status_code == 200
    membership = Membership.objects.get(user=invitee, organization=org)
    assert membership.role == Role.AGENT
    assert membership.invited_by == user


def test_every_kind_of_unusable_invitation_gets_the_same_400(
    auth_client, user, make_user
):
    """Nothing may reveal WHY a token failed (no probing)."""
    other = make_user("someone.else@example.com")
    tokens = {}

    tokens["unknown"] = "a" * 43

    org1 = make_org("wrong-user")
    tokens["wrong user"] = make_invitation(org1, other.email)[1]

    org2 = make_org("used")
    tokens["used"] = make_invitation(org2, user.email)[1]
    assert accept(auth_client, tokens["used"]).status_code == 200  # first use

    org3 = make_org("expired")
    tokens["expired"] = make_invitation(
        org3, user.email, expires_at=timezone.now() - timedelta(seconds=1)
    )[1]

    org4 = make_org("revoked")
    tokens["revoked"] = make_invitation(
        org4, user.email, status=InvitationStatus.REVOKED
    )[1]

    org5 = make_org("inactive-org", is_active=False)
    tokens["inactive organization"] = make_invitation(org5, user.email)[1]

    org6 = make_org("already-member")
    join(user, org6, Role.AGENT)
    tokens["already an active member"] = make_invitation(org6, user.email)[1]

    responses = {name: accept(auth_client, token) for name, token in tokens.items()}

    for name, response in responses.items():
        assert response.status_code == 400, name
        assert response.data == responses["unknown"].data, name
    # and nothing was granted
    assert not Membership.objects.filter(user=user, organization=org1).exists()
    assert not Membership.objects.filter(user=user, organization=org3).exists()
    assert not Membership.objects.filter(user=user, organization=org4).exists()
    assert not Membership.objects.filter(user=user, organization=org5).exists()


def test_a_removed_member_comes_back_with_the_new_role(auth_client, user, org):
    old = join(user, org, Role.ADMIN, is_active=False)
    old_joined_at = old.joined_at
    _, raw_token = make_invitation(org, user.email, role=Role.CUSTOMER)

    response = accept(auth_client, raw_token)

    assert response.status_code == 200
    assert Membership.objects.filter(user=user, organization=org).count() == 1
    old.refresh_from_db()  # the SAME row was reactivated
    assert old.is_active is True
    assert old.role == Role.CUSTOMER  # reset, not the old admin role
    assert old.joined_at > old_joined_at


def test_accepted_organization_shows_up_in_my_organizations(auth_client, user, org):
    _, raw_token = make_invitation(org, user.email)
    assert accept(auth_client, raw_token).status_code == 200

    response = auth_client.get("/api/organizations/")

    assert [item["slug"] for item in response.data["results"]] == ["acme"]


@pytest.mark.parametrize("payload", [{}, {"token": ""}], ids=["missing", "blank"])
def test_missing_or_blank_token_is_rejected(auth_client, payload):
    response = auth_client.post(ACCEPT_URL, payload, format="json")

    assert response.status_code == 400
    assert "token" in response.data


def test_accept_is_not_available_with_get(auth_client):
    # POST only: a link prefetcher must not be able to consume an invitation.
    assert auth_client.get(ACCEPT_URL).status_code == 405


def test_accept_is_throttled(auth_client):
    for _ in range(10):
        assert accept(auth_client, "a" * 43).status_code == 400

    assert accept(auth_client, "a" * 43).status_code == 429
