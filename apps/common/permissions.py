from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission
from uuid import UUID

from apps.organizations.models import Membership
from apps.organizations.rbac import role_has_permission


class OrganizationPermission(BasePermission):
    """
    Resolves the tenant from the URL and checks the role's permission.

    A view declares what it needs, per HTTP method:
        required_permissions = {"GET": ORGANIZATION_VIEW, ...}
    """

    def has_permission(self, request, view):
        org_id = view.kwargs.get("org_id")
        try:
            org_id = UUID(str(org_id))
        except (ValueError, TypeError, AttributeError):
            raise NotFound

        # TODO 2: load request.user's membership in that organization.
        #         Must be: active membership AND active organization.
        #         Use select_related("organization").
        #         Missing -> raise NotFound.
        user = request.user
        membership = Membership.objects.select_related("organization").filter(
            user=user, organization=org_id, is_active=True, organization__is_active=True
        ).first()

        if not membership:
            raise NotFound
        # TODO 3: attach it: request.membership = membership

        request.membership = membership

        # TODO 4: find the permission code for request.method in
        #         view.required_permissions.
        #         Method not listed -> deny (return False).

        required = view.required_permissions.get(request.method)
        if not required:
            return False

        # TODO 5: return role_has_permission(membership.role, required)
        #         False means 403: the member knows the organization exists.

        return role_has_permission(membership.role, required)
