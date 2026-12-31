import pytest
from django.urls import reverse
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken

from apps.accounts.models import User

pytestmark = pytest.mark.django_db

OLD_PASSWORD = "Old-Str0ng-Passw0rd!"
NEW_PASSWORD = "New-Str0ng-Passw0rd!"


@pytest.fixture
def user():
    return User.objects.create_user(
        email="change@example.com",
        password=OLD_PASSWORD,
        first_name="Sara",
        last_name="Ahmadi",
        is_active=True,
    )


@pytest.fixture
def auth_client(api_client, user):
    api_client.force_authenticate(user=user)
    return api_client


def change(client, old=OLD_PASSWORD, new=NEW_PASSWORD, confirm=None):
    payload = {
        "old_password": old,
        "new_password": new,
        "confirm_password": new if confirm is None else confirm,
    }
    return client.post(reverse("password-change"), payload, format="json")


def assert_password_unchanged(user):
    user.refresh_from_db()
    assert user.check_password(OLD_PASSWORD)


def test_anonymous_user_gets_401(api_client, user):
    assert change(api_client).status_code == 401
    assert_password_unchanged(user)


def test_password_is_changed(auth_client, user):
    response = change(auth_client)

    assert response.status_code == 204
    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)
    assert not user.check_password(OLD_PASSWORD)


@pytest.mark.parametrize(
    "kwargs, error_field",
    [
        ({"old": "wrong-password"}, "old_password"),
        ({"confirm": "Different-Passw0rd!"}, "confirm_password"),
        ({"new": "123"}, "new_password"),
    ],
    ids=["wrong-old", "mismatch", "weak"],
)
def test_invalid_input_is_rejected(auth_client, user, kwargs, error_field):
    response = change(auth_client, **kwargs)

    assert response.status_code == 400
    assert error_field in response.data
    assert_password_unchanged(user)


def test_change_revokes_refresh_tokens(api_client, user):
    credentials = {"email": user.email, "password": OLD_PASSWORD}
    token = api_client.post(reverse("login"), credentials, format="json").data["refresh"]
    api_client.force_authenticate(user=user)

    assert change(api_client).status_code == 204

    response = api_client.post(
        reverse("token_refresh"), {"refresh": token}, format="json"
    )
    assert response.status_code == 401


def test_failed_revocation_keeps_old_password(auth_client, user, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("database error")

    monkeypatch.setattr(BlacklistedToken.objects, "bulk_create", fail)

    with pytest.raises(RuntimeError):
        change(auth_client)

    assert_password_unchanged(user)


def test_change_is_throttled(auth_client):
    for _ in range(5):
        assert change(auth_client, old="wrong-password").status_code == 400

    assert change(auth_client, old="wrong-password").status_code == 429