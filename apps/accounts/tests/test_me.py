import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

User = get_user_model()

ME_URL = "/api/auth/me/"
LOGIN_URL = "/api/auth/login/"
PASSWORD = "Str0ng-Pass-9271!"

# Keep this in sync with UserSerializer.fields. If you add or drop a field
# on purpose (phone, is_active, ...), change it here too: the test exists so
# that a field never appears in the API by accident.
EXPECTED_FIELDS = {
    "id",
    "email",
    "first_name",
    "last_name",
    "date_joined",
}
FORBIDDEN_FIELDS = {"password", "is_staff", "is_superuser", "last_login", "groups"}

pytestmark = pytest.mark.django_db


@pytest.fixture
def create_active_user():
    def _create(email):
        return User.objects.create_user(
            email=email,
            password=PASSWORD,
            first_name="Test",
            last_name="User",
            is_active=True,
        )

    return _create


def login(client, email):
    """Real login through the API. Returns the dict with access and refresh."""
    response = client.post(
        LOGIN_URL, {"email": email, "password": PASSWORD}, format="json"
    )
    assert response.status_code == 200
    return response.data


def bearer(client, token):
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")


def test_me_returns_current_user_with_real_access_token(
    api_client, create_active_user
):
    user = create_active_user("anna@example.com")
    tokens = login(api_client, "anna@example.com")
    bearer(api_client, tokens["access"])

    response = api_client.get(ME_URL)

    assert response.status_code == 200
    assert response.data["email"] == "anna@example.com"
    assert response.data["id"] == str(user.id)


def test_me_without_token_is_401(api_client):
    response = api_client.get(ME_URL)

    assert response.status_code == 401


def test_me_with_garbage_token_is_401(api_client):
    bearer(api_client, "this.is.not-a-jwt")

    response = api_client.get(ME_URL)

    assert response.status_code == 401


def test_me_exposes_only_whitelisted_fields(api_client, create_active_user):
    create_active_user("anna@example.com")
    tokens = login(api_client, "anna@example.com")
    bearer(api_client, tokens["access"])

    response = api_client.get(ME_URL)

    assert response.status_code == 200
    assert set(response.data) == EXPECTED_FIELDS
    assert FORBIDDEN_FIELDS.isdisjoint(response.data)


def test_each_user_only_sees_their_own_data(api_client, create_active_user):
    create_active_user("anna@example.com")
    create_active_user("bob@example.com")

    anna_client = api_client
    bob_client = APIClient()
    bearer(anna_client, login(anna_client, "anna@example.com")["access"])
    bearer(bob_client, login(bob_client, "bob@example.com")["access"])

    assert anna_client.get(ME_URL).data["email"] == "anna@example.com"
    assert bob_client.get(ME_URL).data["email"] == "bob@example.com"


def test_deactivated_user_with_valid_access_token_is_rejected(
    api_client, create_active_user
):
    user = create_active_user("anna@example.com")
    tokens = login(api_client, "anna@example.com")
    bearer(api_client, tokens["access"])
    # Sanity check: the token works before the deactivation.
    assert api_client.get(ME_URL).status_code == 200

    # The token is still valid (10 minutes), but the account is now disabled.
    user.is_active = False
    user.save(update_fields=["is_active"])

    response = api_client.get(ME_URL)

    assert response.status_code == 401


def test_refresh_token_is_not_accepted_as_access_token(
    api_client, create_active_user
):
    create_active_user("anna@example.com")
    tokens = login(api_client, "anna@example.com")
    bearer(api_client, tokens["refresh"])

    response = api_client.get(ME_URL)

    assert response.status_code == 401