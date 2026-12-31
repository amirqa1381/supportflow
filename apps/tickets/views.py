from rest_framework import status
from rest_framework.generics import ListCreateAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.common.permissions import OrganizationPermission
from apps.organizations.rbac import (
    TICKET_CREATE,
    TICKET_VIEW_ALL,
    TICKET_VIEW_OWN,
    role_has_permission,
)

from .models import Ticket
from .serializers import TicketCreateSerializer, TicketSerializer


class TicketCreateGetView(ListCreateAPIView):
    """List and create the tickets of one organization."""

    permission_classes = [IsAuthenticated, OrganizationPermission]
    required_permissions = {"GET": TICKET_VIEW_OWN, "POST": TICKET_CREATE}

    def get_serializer_class(self):
        if self.request.method == "POST":
            return TicketCreateSerializer
        return TicketSerializer

    def get_queryset(self):
        # Schema generation has no membership on the request.
        if getattr(self, "swagger_fake_view", False):
            return Ticket.objects.none()

        membership = self.request.membership
        tickets = Ticket.objects.filter(organization=membership.organization)

        if not role_has_permission(membership.role, TICKET_VIEW_ALL):
            tickets = tickets.filter(creator=self.request.user)

        return tickets

    def perform_create(self, serializer):
        serializer.save(
            organization=self.request.membership.organization,
            creator=self.request.user,
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        output = TicketSerializer(
            serializer.instance, context=self.get_serializer_context()
        )
        return Response(output.data, status=status.HTTP_201_CREATED)