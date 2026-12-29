import pytest
from django.urls import reverse
from rest_framework import status

from apps.accounts.models import User

STRONG_PASSWORD = "Str0ng-pass-93"


def make_payload(**overrides):
    data = {
        "email": "test@example.com",
        "password": STRONG_PASSWORD,
        "first_name": "Test",
        "last_name": "User",
    }
    data.update(overrides)
    return data


@pytest.fixture
def url():
    return reverse("register")


@pytest.mark.django_db
def test_register_creates_inactive_user_with_hashed_password(api_client, url):
    response = api_client.post(url, make_payload(), format="json")

    assert response.status_code == status.HTTP_201_CREATED
    user = User.objects.get(email="test@example.com")
    assert user.is_active is False
    assert user.password != STRONG_PASSWORD
    assert user.password.startswith("pbkdf2_sha256$")
    assert user.check_password(STRONG_PASSWORD)


@pytest.mark.django_db
def test_register_response_does_not_leak_password(api_client, url):
    response = api_client.post(url, make_payload(), format="json")

    assert "password" not in response.data


@pytest.mark.django_db
def test_register_lowercases_email(api_client, url):
    api_client.post(url, make_payload(email="Test@Example.COM"), format="json")

    assert User.objects.filter(email="test@example.com").exists()


@pytest.mark.django_db
def test_register_ignores_privileged_fields(api_client, url):
    payload = make_payload(is_staff=True, is_superuser=True, is_active=True)
    response = api_client.post(url, payload, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    user = User.objects.get(email="test@example.com")
    assert user.is_staff is False
    assert user.is_superuser is False
    assert user.is_active is False


@pytest.mark.django_db
def test_register_duplicate_email_is_case_insensitive(api_client, url):
    User.objects.create_user(
        email="test@example.com",
        password=STRONG_PASSWORD,
        first_name="Test",
        last_name="User",
    )

    response = api_client.post(
        url, make_payload(email="TEST@EXAMPLE.COM"), format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "email" in response.data
    assert User.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("password", ["short1", "12345678901", "password"])
def test_register_rejects_weak_passwords(api_client, url, password):
    response = api_client.post(url, make_payload(password=password), format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "password" in response.data
    assert not User.objects.exists()


@pytest.mark.django_db
def test_register_rejects_password_similar_to_name(api_client, url):
    payload = make_payload(password="annabelle1", first_name="Annabelle")
    response = api_client.post(url, payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "password" in response.data


@pytest.mark.django_db
@pytest.mark.parametrize("missing", ["email", "password", "first_name", "last_name"])
def test_register_requires_all_fields(api_client, url, missing):
    payload = make_payload()
    del payload[missing]

    response = api_client.post(url, payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert missing in response.data


@pytest.mark.django_db
def test_register_ignores_invalid_token(api_client, url):
    response = api_client.post(
        url, make_payload(), format="json", HTTP_AUTHORIZATION="Bearer garbage"
    )

    assert response.status_code == status.HTTP_201_CREATED


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["first_name", "last_name"])
def test_register_rejects_blank_names(api_client, url, field):
    response = api_client.post(url, make_payload(**{field: ""}), format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert field in response.data


@pytest.mark.django_db
def test_register_integrity_error_returns_400(api_client, url, monkeypatch):
    from django.db import IntegrityError
    from apps.accounts.serializers import RegisterSerializer

    def boom(self, **kwargs):
        raise IntegrityError

    monkeypatch.setattr(RegisterSerializer, "save", boom)
    response = api_client.post(url, make_payload(), format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "email" in response.data


@pytest.mark.django_db
def test_register_is_throttled(api_client, url):
    for i in range(5):
        api_client.post(url, make_payload(email=f"u{i}@example.com"), format="json")

    response = api_client.post(url, make_payload(email="u9@example.com"), format="json")

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
