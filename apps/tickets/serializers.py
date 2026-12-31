from rest_framework import serializers

from .models import Ticket


class TicketCreateSerializer(serializers.ModelSerializer):
    """Input for creating a ticket: title and description only."""

    class Meta:
        model = Ticket
        fields = ["title", "description"]
        extra_kwargs = {
            "description": {"max_length": 10_000},
        }


class TicketSerializer(serializers.ModelSerializer):
    """Output shape of a ticket. Never used for input."""

    class Meta:
        model = Ticket
        fields = [
            "id",
            "title",
            "description",
            "status",
            "priority",
            "creator",
            "assignee",
            "due_date",
            "resolved_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields