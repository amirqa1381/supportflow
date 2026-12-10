from rest_framework.generics import CreateAPIView

from .serializers import OrganizationCreateSerializer


class OrganizationCreateView(CreateAPIView):
    """
    POST /api/organizations/
    Creates an organization and makes the requester its owner.
    Authentication comes from the global default (JWT + IsAuthenticated).
    """

    serializer_class = OrganizationCreateSerializer
    throttle_scope = "org_create"