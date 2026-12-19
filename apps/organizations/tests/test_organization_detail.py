import uuid

import pytest

from apps.organizations.models import Membership, Organization, Role

pytestmark = pytest.mark.django_db

STAFF_FIELDS = {"id", "name", "slug", "created_at", "role", "settings"}
MEMBER_FIELDS = {"id", "name", "slug", "created_at", "role"}
SECRET = "internal-secret-value"


def detail_url(org_id):
    return f"/api/organizations/{org_id}/"


def make_org(slug="acme", **extra):
    extra.setdefault("settings", {"token": SECRET})
    return Organization.objects.create(name=slug.title(), slug=slug, **extra)


def join(user, org, role=Role.AGENT, is_active=True):
    return Membership.objects.create(
        user=user, organization=org, role=role, is_active=is_active
    )


# --- authentication ----------------------------------------------------------


def test_get_requires_authentication(api_client):
    org = make_org()

    assert api_client.get(detail_url(org.id)).status_code == 401


def test_patch_requires_authentication(api_client):
    org = make_org()

    response = api_client.patch(detail_url(org.id), {"name": "Hacked"}, format="json")

    assert response.status_code == 401
    org.refresh_from_db()
    assert org.name == "Acme"


# --- GET: the output depends on the role ------------------------------------


@pytest.mark.parametrize(
    "role, expected_fields",
    [
        (Role.OWNER, STAFF_FIELDS),
        (Role.ADMIN, STAFF_FIELDS),
        (Role.AGENT, MEMBER_FIELDS),
        (Role.CUSTOMER, MEMBER_FIELDS),
    ],
)
def test_get_fields_depend_on_the_role(auth_client, user, role, expected_fields):
    org = make_org()
    join(user, org, role)

    response = auth_client.get(detail_url(org.id))

    assert response.status_code == 200
    assert set(response.data) == expected_fields
    # "role" is the REQUESTER's role, not something stored on the organization.
    assert response.data["role"] == role
    assert response.data["id"] == str(org.id)
    assert response.data["slug"] == "acme"


@pytest.mark.parametrize("role", [Role.OWNER, Role.ADMIN])
def test_staff_sees_the_settings_value(auth_client, user, role):
    org = make_org()
    join(user, org, role)

    response = auth_client.get(detail_url(org.id))

    assert response.data["settings"] == {"token": SECRET}


@pytest.mark.parametrize("role", [Role.AGENT, Role.CUSTOMER])
def test_non_staff_never_receive_the_settings_value(auth_client, user, role):
    org = make_org()
    join(user, org, role)

    response = auth_client.get(detail_url(org.id))

    assert response.status_code == 200
    # Check the raw body, not only the keys: the value must not leak anywhere.
    assert SECRET not in response.content.decode()


# --- tenant isolation: 404 -----------------------------------------------------


def test_non_member_gets_404(auth_client):
    org = make_org()

    assert auth_client.get(detail_url(org.id)).status_code == 404


def test_member_of_another_organization_gets_404(auth_client, user):
    mine = make_org("mine")
    theirs = make_org("theirs")
    join(user, mine, Role.OWNER)

    assert auth_client.get(detail_url(mine.id)).status_code == 200
    assert auth_client.get(detail_url(theirs.id)).status_code == 404


def test_inactive_membership_gets_404(auth_client, user):
    org = make_org()
    join(user, org, Role.OWNER, is_active=False)

    assert auth_client.get(detail_url(org.id)).status_code == 404


def test_inactive_organization_gets_404(auth_client, user):
    org = make_org(is_active=False)
    join(user, org, Role.OWNER)

    assert auth_client.get(detail_url(org.id)).status_code == 404


def test_malformed_id_in_the_url_gets_404(auth_client):
    # The <uuid:org_id> converter rejects it before any view code runs.
    assert auth_client.get("/api/organizations/not-a-uuid/").status_code == 404


def test_owner_of_one_organization_cannot_patch_another(
    auth_client, user, make_user
):
    """Cross-tenant WRITE test: the other tenant must be unchanged in the DB."""
    mine = make_org("mine")
    theirs = make_org("theirs", settings={"keep": "me"})
    join(user, mine, Role.OWNER)
    join(make_user("boss@example.com"), theirs, Role.OWNER)

    response = auth_client.patch(
        detail_url(theirs.id),
        {"name": "Hacked", "settings": {"x": 1}},
        format="json",
    )

    assert response.status_code == 404
    theirs.refresh_from_db()
    assert theirs.name == "Theirs"
    assert theirs.settings == {"keep": "me"}


# --- PATCH: who may write -------------------------------------------------------


@pytest.mark.parametrize(
    "role, expected_status, expected_name",
    [
        (Role.OWNER, 200, "Renamed"),
        (Role.ADMIN, 200, "Renamed"),
        (Role.AGENT, 403, "Acme"),
        (Role.CUSTOMER, 403, "Acme"),
    ],
)
def test_update_permission_depends_on_the_role(
    auth_client, user, role, expected_status, expected_name
):
    org = make_org()
    join(user, org, role)

    response = auth_client.patch(detail_url(org.id), {"name": "Renamed"}, format="json")

    assert response.status_code == expected_status
    # Prove it from the database, not from the response.
    org.refresh_from_db()
    assert org.name == expected_name


def test_read_only_fields_in_body_are_ignored(auth_client, user):
    org = make_org()
    join(user, org, Role.OWNER)
    original_created_at = org.created_at

    response = auth_client.patch(
        detail_url(org.id),
        {
            "name": "Renamed",
            "slug": "hijacked",
            "is_active": False,
            "id": str(uuid.uuid4()),
            "created_at": "2000-01-01T00:00:00Z",
        },
        format="json",
    )

    assert response.status_code == 200
    reloaded = Organization.objects.get(pk=org.pk)  # the id did not change
    assert reloaded.name == "Renamed"
    assert reloaded.slug == "acme"
    assert reloaded.is_active is True
    assert reloaded.created_at == original_created_at


# --- PATCH: validation ------------------------------------------------------------


@pytest.mark.parametrize("bad_name", ["", "   ", "x" * 256])
def test_invalid_name_is_rejected(auth_client, user, bad_name):
    org = make_org()
    join(user, org, Role.OWNER)

    response = auth_client.patch(detail_url(org.id), {"name": bad_name}, format="json")

    assert response.status_code == 400
    assert "name" in response.data
    org.refresh_from_db()
    assert org.name == "Acme"


def test_name_is_trimmed(auth_client, user):
    org = make_org()
    join(user, org, Role.OWNER)

    response = auth_client.patch(
        detail_url(org.id), {"name": "  New Name  "}, format="json"
    )

    assert response.status_code == 200
    org.refresh_from_db()
    assert org.name == "New Name"


@pytest.mark.parametrize(
    "bad_settings",
    [["a", "list"], "a string", 42, {"big": "x" * 10_001}],
    ids=["list", "string", "number", "too-large"],
)
def test_invalid_settings_are_rejected(auth_client, user, bad_settings):
    org = make_org()
    join(user, org, Role.OWNER)

    response = auth_client.patch(
        detail_url(org.id), {"settings": bad_settings}, format="json"
    )

    assert response.status_code == 400
    assert "settings" in response.data
    org.refresh_from_db()
    assert org.settings == {"token": SECRET}


def test_settings_are_replaced_not_merged(auth_client, user):
    org = make_org(settings={"a": 1, "b": 2})
    join(user, org, Role.OWNER)

    response = auth_client.patch(
        detail_url(org.id), {"settings": {"c": 3}}, format="json"
    )

    assert response.status_code == 200
    org.refresh_from_db()
    assert org.settings == {"c": 3}
    assert response.data["settings"] == {"c": 3}


def test_patching_the_name_leaves_settings_untouched(auth_client, user):
    org = make_org(settings={"a": 1})
    join(user, org, Role.OWNER)

    auth_client.patch(detail_url(org.id), {"name": "Renamed"}, format="json")

    org.refresh_from_db()
    assert org.settings == {"a": 1}


# --- methods that must not exist --------------------------------------------------


@pytest.mark.parametrize("method", ["put", "delete"])
def test_put_and_delete_are_not_available(auth_client, user, method):
    org = make_org()
    join(user, org, Role.OWNER)  # even the most powerful role

    response = getattr(auth_client, method)(detail_url(org.id), {}, format="json")

    # DRF runs the permission check BEFORE it looks at http_method_names, and
    # our permission class denies unlisted methods, so this is 403 (not 405).
    assert response.status_code == 403
    org.refresh_from_db()  # still exists and unchanged
    assert org.name == "Acme"


# --- response shape and cost --------------------------------------------------------


@pytest.mark.parametrize("role", [Role.OWNER, Role.ADMIN])
def test_patch_response_has_the_same_shape_as_get(auth_client, user, role):
    org = make_org()
    join(user, org, role)
    url = detail_url(org.id)

    get_response = auth_client.get(url)
    patch_response = auth_client.patch(url, {"name": "Renamed"}, format="json")

    assert set(patch_response.data) == set(get_response.data) == STAFF_FIELDS
    assert patch_response.data["name"] == "Renamed"
    assert patch_response.data["role"] == role


def test_get_costs_one_query(auth_client, user, django_assert_num_queries):
    org = make_org()
    join(user, org, Role.OWNER)

    # Only the membership + organization lookup in the permission class.
    with django_assert_num_queries(1):
        response = auth_client.get(detail_url(org.id))

    assert response.status_code == 200


def test_patch_costs_at_most_two_queries(
    auth_client, user, django_assert_max_num_queries
):
    org = make_org()
    join(user, org, Role.OWNER)

    # The membership lookup plus the UPDATE. No extra lookup for the role.
    with django_assert_max_num_queries(2):
        response = auth_client.patch(
            detail_url(org.id), {"name": "Renamed"}, format="json"
        )

    assert response.status_code == 200