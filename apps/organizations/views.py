from rest_framework.generics import ListCreateAPIView

from .models import Organization
from .serializers import OrganizationCreateSerializer, OrganizationListSerializer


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