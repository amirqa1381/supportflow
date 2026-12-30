import pytest
from django.core import mail
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken

from apps.accounts.models import User
from apps.accounts.tokens import account_activation_token, password_reset_token

pytestmark = pytest.mark.django_db

OLD_PASSWORD = "Old-Str0ng-Passw0rd!"
NEW_PASSWORD = "New-Str0ng-Passw0rd!"


@pytest.fixture
def user():
    return User.objects.create_user(
        email="reset@example.com",
        password=OLD_PASSWORD,
        first_name="Sara",
        last_name="Ahmadi",
        is_active=True,
    )


def link_data(user, generator=password_reset_token):
    return {
        "uid": urlsafe_base64_encode(force_bytes(user.pk)),
        "token": generator.make_token(user),
    }


def request_reset(client, email):
    return client.post(reverse("password-reset"), {"email": email}, format="json")


def confirm(client, data, password=NEW_PASSWORD):
    payload = {**data, "new_password": password}
    return client.post(reverse("password-reset-confirm"), payload, format="json")


def login(client, user, password):
    payload = {"email": user.email, "password": password}
    return client.post(reverse("login"), payload, format="json")


def refresh(client, token):
    return client.post(reverse("token_refresh"), {"refresh": token}, format="json")


def assert_password_unchanged(user):
    user.refresh_from_db()
    assert user.check_password(OLD_PASSWORD)


# Request endpoint

def test_active_user_gets_one_email(api_client, user):
    response = request_reset(api_client, "  RESET@Example.com ")

    assert response.status_code == 200
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == [user.email]


def test_response_does_not_reveal_accounts(api_client, user):
    User.objects.create_user(
        email="inactive@example.com",
        password=OLD_PASSWORD,
        first_name="Ali",
        last_name="Karimi",
        is_active=False,
    )

    unknown = request_reset(api_client, "nobody@example.com")
    inactive = request_reset(api_client, "inactive@example.com")
    assert len(mail.outbox) == 0
    active = request_reset(api_client, user.email)

    assert unknown.status_code == inactive.status_code == active.status_code == 200
    assert unknown.data == inactive.data == active.data


def test_mail_failure_gives_the_same_response(api_client, user, monkeypatch):
    def fail(_user):
        raise OSError("SMTP is down")
 
    monkeypatch.setattr("apps.accounts.views.send_password_reset_email", fail)

    failed = request_reset(api_client, user.email)
    unknown = request_reset(api_client, "nobody@example.com")

    assert failed.status_code == unknown.status_code == 200
    assert failed.data == unknown.data


def test_request_is_throttled(api_client):
    for _ in range(3):
        assert request_reset(api_client, "nobody@example.com").status_code == 200

    assert request_reset(api_client, "nobody@example.com").status_code == 429


# Confirm endpoint

def test_confirm_changes_password(api_client, user):
    response = confirm(api_client, link_data(user))

    assert response.status_code == 200
    assert login(api_client, user, OLD_PASSWORD).status_code == 401
    assert login(api_client, user, NEW_PASSWORD).status_code == 200


def test_token_works_only_once(api_client, user):
    data = link_data(user)

    assert confirm(api_client, data).status_code == 200
    assert confirm(api_client, data, "Another-Str0ng-Pass!").status_code == 400
    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)


def test_expired_token_is_rejected(api_client, user, settings):
    data = link_data(user)
    settings.PASSWORD_RESET_TIMEOUT = -1

    assert confirm(api_client, data).status_code == 400
    assert_password_unchanged(user)


@pytest.mark.parametrize(
    "bad_field",
    [{"uid": "garbage"}, {"token": "garbage"}],
    ids=["bad-uid", "bad-token"],
)
def test_bad_link_is_rejected(api_client, user, bad_field):
    response = confirm(api_client, {**link_data(user), **bad_field})

    assert response.status_code == 400
    assert_password_unchanged(user)


def test_weak_password_does_not_use_up_the_token(api_client, user):
    data = link_data(user)

    weak = confirm(api_client, data, "123")
    assert weak.status_code == 400
    assert "new_password" in weak.data
    assert_password_unchanged(user)

    assert confirm(api_client, data).status_code == 200


def test_inactive_user_cannot_confirm(api_client, user):
    user.is_active = False
    user.save(update_fields=["is_active"])

    response = confirm(api_client, link_data(user))

    assert response.status_code == 400
    assert_password_unchanged(user)
    assert user.is_active is False


def test_confirm_is_throttled(api_client):
    data = {"uid": "garbage", "token": "garbage"}
    for _ in range(10):
        assert confirm(api_client, data).status_code == 400

    assert confirm(api_client, data).status_code == 429


# Sessions and token separation

def test_reset_revokes_refresh_tokens(api_client, user):
    first = login(api_client, user, OLD_PASSWORD).data["refresh"]
    other_device = login(api_client, user, OLD_PASSWORD).data["refresh"]
    rotated = refresh(api_client, first).data["refresh"]

    assert confirm(api_client, link_data(user)).status_code == 200

    assert refresh(api_client, rotated).status_code == 401
    assert refresh(api_client, other_device).status_code == 401


def test_failed_revocation_keeps_old_password(api_client, user, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("database error")

    monkeypatch.setattr(BlacklistedToken.objects, "bulk_create", fail)

    with pytest.raises(RuntimeError):
        confirm(api_client, link_data(user))

    assert_password_unchanged(user)


def test_reset_token_cannot_activate(api_client, user):
    response = api_client.post(reverse("activate"), link_data(user), format="json")

    assert response.status_code == 400


def test_activation_token_cannot_reset_password(api_client, user):
    response = confirm(api_client, link_data(user, account_activation_token))

    assert response.status_code == 400
    assert_password_unchanged(user)