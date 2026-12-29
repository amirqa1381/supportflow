import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from rest_framework.test import APIClient

User = get_user_model()

ME_URL = "/api/auth/me/"
LOGIN_URL = "/api/auth/login/"
PASSWORD = "Str0ng-Pass-9271!"

pytestmark = pytest.mark.django_db


@pytest.fixture
def create_active_user():
    def _create(email, **extra):
        return User.objects.create_user(
            email=email,
            password=PASSWORD,
            first_name="Test",
            last_name="User",
            is_active=True,
            **extra,
        )

    return _create


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def patch(client, payload):
    return client.patch(ME_URL, payload, format="json")


def test_patch_updates_names_and_phone(create_active_user):
    user = create_active_user("anna@example.com")

    response = patch(
        client_for(user),
        {"first_name": "Anna", "last_name": "Meier", "phone": "+4915112345678"},
    )

    assert response.status_code == 200
    stored = User.objects.get(pk=user.pk)  # the database, not the response
    assert stored.first_name == "Anna"
    assert stored.last_name == "Meier"
    assert stored.phone == "+4915112345678"


def test_patch_works_with_a_real_access_token(create_active_user):
    create_active_user("anna@example.com")
    client = APIClient()
    login = client.post(
        LOGIN_URL, {"email": "anna@example.com", "password": PASSWORD}, format="json"
    )
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    response = patch(client, {"first_name": "Annie"})

    assert response.status_code == 200
    assert User.objects.get(email="anna@example.com").first_name == "Annie"


def test_patch_requires_authentication(api_client):
    assert patch(api_client, {"first_name": "Hacker"}).status_code == 401


def test_only_names_and_phone_can_be_changed(create_active_user):
    """Mass assignment: privileged and identity fields in the body are ignored."""
    user = create_active_user("anna@example.com")
    original_id = user.id
    original_joined = user.date_joined

    response = patch(
        client_for(user),
        {
            "first_name": "Anna",
            "email": "attacker@example.com",
            "is_staff": True,
            "is_superuser": True,
            "is_active": False,
            "password": "Hijacked-123!",
            "id": "00000000-0000-4000-8000-000000000000",
            "date_joined": "2000-01-01T00:00:00Z",
        },
    )

    assert response.status_code == 200
    stored = User.objects.get(pk=original_id)  # same id: it did not change
    assert stored.first_name == "Anna"
    assert stored.email == "anna@example.com"
    assert stored.is_staff is False
    assert stored.is_superuser is False
    assert stored.is_active is True
    assert stored.check_password(PASSWORD)  # the password was NOT replaced
    assert stored.date_joined == original_joined


@pytest.mark.parametrize("field", ["first_name", "last_name"])
def test_blank_names_are_rejected(create_active_user, field):
    user = create_active_user("anna@example.com")
    original = getattr(user, field)

    response = patch(client_for(user), {field: "   "})

    assert response.status_code == 400
    assert field in response.data
    assert getattr(User.objects.get(pk=user.pk), field) == original


def test_names_are_trimmed(create_active_user):
    user = create_active_user("anna@example.com")

    patch(client_for(user), {"first_name": "  Anna  "})

    assert User.objects.get(pk=user.pk).first_name == "Anna"


def test_put_is_not_available(create_active_user):
    user = create_active_user("anna@example.com")

    response = client_for(user).put(
        ME_URL, {"first_name": "A", "last_name": "B"}, format="json"
    )

    assert response.status_code == 405


def test_patch_response_has_the_same_shape_as_get(create_active_user):
    client = client_for(create_active_user("anna@example.com"))

    get_response = client.get(ME_URL)
    patch_response = patch(client, {"first_name": "Anna"})

    assert set(patch_response.data) == set(get_response.data)
    assert patch_response.data["first_name"] == "Anna"


def test_a_user_can_only_change_their_own_profile(create_active_user):
    anna = create_active_user("anna@example.com")
    bob = create_active_user("bob@example.com")

    patch(client_for(anna), {"first_name": "Annie"})

    assert User.objects.get(pk=anna.pk).first_name == "Annie"
    assert User.objects.get(pk=bob.pk).first_name == "Test"


def test_profile_update_does_not_overwrite_a_concurrent_password_change(
    create_active_user,
):
    """
    Lost-update protection. request.user was loaded BEFORE the password was
    changed elsewhere; saving the whole object would write the OLD hash back.
    The serializer must save only the fields it changed (update_fields).
    """
    user = create_active_user("anna@example.com")
    client = client_for(user)  # force_authenticate keeps THIS stale object
    new_hash = make_password("N3w-Password-4417!")
    User.objects.filter(pk=user.pk).update(password=new_hash)

    response = patch(client, {"first_name": "Annie"})

    assert response.status_code == 200
    stored = User.objects.get(pk=user.pk)
    assert stored.first_name == "Annie"
    assert stored.check_password("N3w-Password-4417!")  # the new password survived
    assert not stored.check_password(PASSWORD)