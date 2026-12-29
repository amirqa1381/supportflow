"""
URL config used ONLY by the permission tests (see pytest.mark.urls).

It lets us test OrganizationPermission through a real request without
building real endpoints yet. `str` (not `uuid`) is used for org_id on purpose:
a malformed id must reach the permission class, so its own defense is tested.
"""

from django.urls import path
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import OrganizationPermission
from apps.organizations.rbac import ORGANIZATION_UPDATE, ORGANIZATION_VIEW


class DemoView(APIView):
    # IsAuthenticated first: anonymous users must get 401 before our class runs.
    permission_classes = [IsAuthenticated, OrganizationPermission]
    # DELETE is deliberately NOT listed: an unlisted method must be denied.
    required_permissions = {
        "GET": ORGANIZATION_VIEW,
        "PATCH": ORGANIZATION_UPDATE,
    }

    def get(self, request, org_id):
        return Response(
            {
                "role": request.membership.role,
                "organization": str(request.membership.organization_id),
            }
        )

    def patch(self, request, org_id):
        return Response({"updated": True})

    def delete(self, request, org_id):
        return Response(status=204)


class OnlyOrgPermissionView(APIView):
    # Deliberately WITHOUT IsAuthenticated: the class must protect itself.
    permission_classes = [OrganizationPermission]
    required_permissions = {"GET": ORGANIZATION_VIEW}

    def get(self, request, org_id):
        return Response({"ok": True})


class MisconfiguredView(APIView):
    permission_classes = [IsAuthenticated, OrganizationPermission]
    # required_permissions is missing on purpose.

    def get(self, request, org_id):
        return Response({"ok": True})


urlpatterns = [
    path("orgs/<str:org_id>/demo/", DemoView.as_view()),
    path("orgs/<str:org_id>/only-org-permission/", OnlyOrgPermissionView.as_view()),
    path("orgs/<str:org_id>/misconfigured/", MisconfiguredView.as_view()),
    # No <org_id> in this route: a wiring mistake the class must report.
    path("no-org/", DemoView.as_view()),
]
