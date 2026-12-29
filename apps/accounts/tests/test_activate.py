import uuid

import pytest
from django.core import mail
from django.urls import reverse
from django.utils.http import urlsafe_base64_encode
from rest_framework import status

from apps.accounts.models import User
from apps.accounts.tokens import account_activation_token

STRONG_PASSWORD = "Str0ng-pass-93"


@pytest.fixture
def url():
    return reverse("activate")


@pytest.fixture
def inactive_user():
    return User.objects.create_user(
        email="a@example.com",
        password=STRONG_PASSWORD,
        first_name="A",
        last_name="B",
        is_active=False,
    )


def credentials(user):
    return {
        "uid": urlsafe_base64_encode(str(user.pk).encode()),
        "token": account_activation_token.make_token(user),
    }


@pytest.mark.django_db
def test_activation_success(api_client, url, inactive_user):
    response = api_client.post(url, credentials(inactive_user), format="json")

    assert response.status_code == status.HTTP_200_OK
    inactive_user.refresh_from_db()
    assert inactive_user.is_active is True


@pytest.mark.django_db
def test_activation_token_is_single_use(api_client, url, inactive_user):
    creds = credentials(inactive_user)
    api_client.post(url, creds, format="json")

    response = api_client.post(url, creds, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_activation_failures_return_identical_response(api_client, url, inactive_user):
    good = credentials(inactive_user)
    ghost_uid = urlsafe_base64_encode(str(uuid.uuid4()).encode())
    cases = [
        {"uid": "!!!not-base64", "token": good["token"]},
        {"uid": ghost_uid, "token": good["token"]},
        {"uid": good["uid"], "token": "wrong-token"},
    ]

    responses = [api_client.post(url, c, format="json") for c in cases]

    assert all(r.status_code == status.HTTP_400_BAD_REQUEST for r in responses)
    assert responses[0].data == responses[1].data == responses[2].data


@pytest.mark.django_db
def test_activation_rejects_get(api_client, url, inactive_user):
    response = api_client.get(url, credentials(inactive_user))

    assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
    inactive_user.refresh_from_db()
    assert inactive_user.is_active is False


@pytest.mark.django_db
def test_activation_ignores_invalid_auth_header(api_client, url, inactive_user):
    response = api_client.post(
        url,
        credentials(inactive_user),
        format="json",
        HTTP_AUTHORIZATION="Bearer garbage",
    )

    assert response.status_code == status.HTTP_200_OK


@pytest.mark.django_db
def test_register_sends_activation_email(
    api_client, django_capture_on_commit_callbacks
):
    payload = {
        "email": "new@example.com",
        "password": STRONG_PASSWORD,
        "first_name": "N",
        "last_name": "U",
    }
    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.post(reverse("register"), payload, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["new@example.com"]
