import pytest
from django.urls import reverse
from rest_framework import status

from apps.accounts.models import User

PASSWORD = "Str0ng-pass-93"


@pytest.fixture
def user():
    return User.objects.create_user(
        email="user@example.com",
        password=PASSWORD,
        first_name="U",
        last_name="Ser",
    )


def login(client, email="user@example.com", password=PASSWORD):
    return client.post(
        reverse("login"), {"email": email, "password": password}, format="json"
    )


@pytest.mark.django_db
def test_login_success(api_client, user):
    response = login(api_client)

    assert response.status_code == status.HTTP_200_OK
    assert "access" in response.data
    assert "refresh" in response.data


@pytest.mark.django_db
def test_login_is_case_insensitive_and_trims(api_client, user):
    response = login(api_client, email="  USER@Example.COM ")

    assert response.status_code == status.HTTP_200_OK


@pytest.mark.django_db
def test_login_failures_return_identical_401(api_client, user):
    User.objects.create_user(
        email="off@example.com",
        password=PASSWORD,
        first_name="O",
        last_name="Ff",
        is_active=False,
    )
    responses = [
        login(api_client, password="wrong-password"),
        login(api_client, email="nobody@example.com"),
        login(api_client, email="off@example.com"),
    ]

    assert all(r.status_code == status.HTTP_401_UNAUTHORIZED for r in responses)
    assert responses[0].data == responses[1].data == responses[2].data


@pytest.mark.django_db
def test_refresh_rotates_and_old_token_is_rejected(api_client, user):
    old_refresh = login(api_client).data["refresh"]
    url = reverse("token_refresh")

    first = api_client.post(url, {"refresh": old_refresh}, format="json")
    assert first.status_code == status.HTTP_200_OK
    assert first.data["refresh"] != old_refresh

    reuse = api_client.post(url, {"refresh": old_refresh}, format="json")
    assert reuse.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_logout_blacklists_refresh_token(api_client, user):
    refresh = login(api_client).data["refresh"]

    response = api_client.post(reverse("logout"), {"refresh": refresh}, format="json")
    assert response.status_code == status.HTTP_204_NO_CONTENT

    after = api_client.post(
        reverse("token_refresh"), {"refresh": refresh}, format="json"
    )
    assert after.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_logout_twice_returns_400(api_client, user):
    refresh = login(api_client).data["refresh"]
    api_client.post(reverse("logout"), {"refresh": refresh}, format="json")

    response = api_client.post(reverse("logout"), {"refresh": refresh}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_logout_rejects_garbage_and_access_tokens(api_client, user):
    access = login(api_client).data["access"]
    url = reverse("logout")

    for bad in ["garbage", access]:
        response = api_client.post(url, {"refresh": bad}, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_login_is_throttled(api_client, user):
    for _ in range(5):
        login(api_client, password="wrong-password")

    response = login(api_client, password="wrong-password")

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS


@pytest.mark.django_db
def test_refresh_fails_after_user_is_deactivated(api_client, user):
    refresh = login(api_client).data["refresh"]
    user.is_active = False
    user.save(update_fields=["is_active"])

    response = api_client.post(
        reverse("token_refresh"), {"refresh": refresh}, format="json"
    )

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
