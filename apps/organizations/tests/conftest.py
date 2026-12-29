import pytest
from django.contrib.auth import get_user_model

User = get_user_model()


@pytest.fixture
def make_user(db):
    def _make(email, **extra):
        return User.objects.create_user(
            email=email,
            password="Str0ng-Pass-9271!",
            first_name="Test",
            last_name="User",
            is_active=True,
            **extra,
        )

    return _make


@pytest.fixture
def user(make_user):
    return make_user("owner@example.com")


@pytest.fixture
def auth_client(api_client, user):
    # force_authenticate skips JWT on purpose: these tests are about
    # organizations, not about login (that is covered in accounts).
    api_client.force_authenticate(user=user)
    return api_client
