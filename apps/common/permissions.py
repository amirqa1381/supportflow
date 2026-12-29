from uuid import UUID

from django.core.exceptions import ImproperlyConfigured
from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission

from apps.organizations.models import Membership
from apps.organizations.rbac import role_has_permission


class OrganizationPermission(BasePermission):
    """
    Resolves the tenant from the URL and checks the role's permission.

    A view declares what it needs, per HTTP method:
        required_permissions = {"GET": ORGANIZATION_VIEW, ...}

    Outcomes:
        anonymous caller                  -> 401
        not a member / inactive member /
        inactive organization / bad id    -> 404 (same body: no enumeration)
        member without the permission     -> 403
        method not listed by the view     -> 403
    On success the active membership is attached as request.membership.
    """

    def has_permission(self, request, view):
        # Programmer errors first, so they show up on EVERY request and are
        # not hidden behind a 404 for non-members. Both still fail closed.
        required_map = getattr(view, "required_permissions", None)
        if required_map is None:
            raise ImproperlyConfigured(
                f"{type(view).__name__} must define required_permissions"
            )
        raw_org_id = view.kwargs.get("org_id")
        if raw_org_id is None:
            raise ImproperlyConfigured(
                f"The route of {type(view).__name__} must contain <org_id>"
            )

        # This class guards the tenant boundary, so it must not depend on
        # the view having listed IsAuthenticated. Returning False for an
        # anonymous caller makes DRF answer 401.
        user = request.user
        if not user or not user.is_authenticated:
            return False

        try:
            org_id = UUID(str(raw_org_id))
        except (ValueError, TypeError, AttributeError):
            raise NotFound from None

        # One query, one filter() call. The unique (user, organization)
        # constraint guarantees at most one row, so get() is stricter than
        # first(): a duplicate would be an error, not silently ignored.
        try:
            membership = Membership.objects.select_related("organization").get(
                user=user,
                organization_id=org_id,
                is_active=True,
                organization__is_active=True,
            )
        except Membership.DoesNotExist:
            raise NotFound from None

        request.membership = membership

        # HEAD is handled by the view's get(), so it needs GET's permission.
        # OPTIONS stays denied unless a view lists it on purpose.
        method = "GET" if request.method == "HEAD" else request.method
        required = required_map.get(method)
        if required is None:
            return False

        return role_has_permission(membership.role, required)
