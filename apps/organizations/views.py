from rest_framework.generics import ListCreateAPIView, RetrieveUpdateAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.common.permissions import OrganizationPermission
from .rbac import ORGANIZATION_VIEW, ORGANIZATION_UPDATE, role_has_permission
from .models import Organization
from .serializers import (
    OrganizationCreateSerializer,
    OrganizationListSerializer,
    OrganizationDetailSerializer,
    OrganizationUpdateSerializer,
    OrganizationStaffDetailSerializer,
)


class OrganizationListCreateView(ListCreateAPIView):
    """
    GET  /api/organizations/  organizations where the requester has an active
                              membership (paginated, newest rules in settings)
    POST /api/organizations/  create an organization; the requester becomes
                              its owner

    Authentication comes from the global default (JWT + IsAuthenticated).
    """

    @property
    def throttle_scope(self):
        # ScopedRateThrottle applies to every HTTP method of the view, so only
        # POST gets a scope. With None the throttle skips the check, which
        # keeps GET requests from consuming the creation budget.
        method = getattr(getattr(self, "request", None), "method", None)
        return "org_create" if method == "POST" else None

    def get_serializer_class(self):
        if self.request.method == "POST":
            return OrganizationCreateSerializer
        return OrganizationListSerializer

    def get_queryset(self):
        # ONE filter() call on purpose: on a multi-valued relation, conditions
        # in the same call must match the SAME membership row. Two chained
        # filter() calls could match different rows and leak an organization
        # where the user's membership is inactive.
        #
        # The user always comes from request.user, never from the request.
        # The unique (user, organization) constraint gives at most one joined
        # row per organization, so no distinct() is needed.
        return Organization.objects.filter(
            memberships__user=self.request.user,
            memberships__is_active=True,
            is_active=True,
        ).order_by("name", "id")



class OrganizationDetailView(RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated, OrganizationPermission]
    required_permissions = {"GET": ORGANIZATION_VIEW, "PATCH": ORGANIZATION_UPDATE}
    http_method_names = ["get", "head", "patch", "options"]

    def get_object(self):
        # Already loaded and authorized by OrganizationPermission.
        return self.request.membership.organization

    def _read_serializer_class(self):
        # Decide by permission, not by role name: the matrix stays the
        # single source of truth.
        if role_has_permission(self.request.membership.role, ORGANIZATION_UPDATE):
            return OrganizationStaffDetailSerializer
        return OrganizationDetailSerializer

    def get_serializer_class(self):
        if getattr(self, "swagger_fake_view", False):
            return OrganizationDetailSerializer
        if self.request.method == "PATCH":
            return OrganizationUpdateSerializer
        return self._read_serializer_class()

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        # Respond with the READ shape for this role, same as GET.
        read_serializer = self._read_serializer_class()(
            instance, context=self.get_serializer_context()
        )
        return Response(read_serializer.data)