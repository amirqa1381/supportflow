import uuid

from django.conf import settings as django_settings
from django.db import models

from apps.organizations.models import Organization


class TicketStatus(models.TextChoices):
    OPEN = "open", "Open"
    IN_PROGRESS = "in_progress", "In Progress"
    WAITING_FOR_CUSTOMER = "waiting_for_customer", "Waiting for Customer"
    RESOLVED = "resolved", "Resolved"
    CLOSED = "closed", "Closed"


class TicketPriority(models.TextChoices):
    LOW = "low", "Low"
    MEDIUM = "medium", "Medium"
    HIGH = "high", "High"
    URGENT = "urgent", "Urgent"


# Statuses that mean the ticket is still being worked on. A ticket in one of
# these states must NOT carry a resolved_at timestamp (see the check
# constraints below). "closed" is deliberately absent: it is a terminal state
# whose resolved_at is left unconstrained.
UNRESOLVED_STATUSES = (
    TicketStatus.OPEN,
    TicketStatus.IN_PROGRESS,
    TicketStatus.WAITING_FOR_CUSTOMER,
)


class Ticket(models.Model):
    """
    A unit of work inside an Organization. Every ticket belongs to exactly one
    tenant (organization) and is owned by a creator; it may be assigned to an
    agent or left unassigned.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # PROTECT: a tenant with tickets must not be deletable out from under them.
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="tickets",
        db_index=False,
    )
    # PROTECT: the creator is part of the ticket's history, so keep the row.
    creator = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="tickets_created",
    )
    # SET_NULL: an unassigned ticket is a normal state, so losing the assignee
    # must not delete the ticket.
    assignee = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tickets_assigned",
    )
    title = models.CharField(max_length=200)
    # No max_length here: the length limit is enforced in the serializer.
    description = models.TextField()
    status = models.CharField(
        max_length=30,
        choices=TicketStatus.choices,
        default=TicketStatus.OPEN,
    )
    priority = models.CharField(
        max_length=10,
        choices=TicketPriority.choices,
        default=TicketPriority.MEDIUM,
    )
    due_date = models.DateTimeField(null=True, blank=True)
    # Server-managed: set when the ticket becomes resolved, cleared otherwise.
    # The check constraints below keep it consistent with status.
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Ticket"
        verbose_name_plural = "Tickets"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=TicketStatus.values),
                name="tickets_ticket_status_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(priority__in=TicketPriority.values),
                name="tickets_ticket_priority_valid",
            ),
            # resolved -> resolved_at must be set.
            models.CheckConstraint(
                condition=~models.Q(status=TicketStatus.RESOLVED)
                | models.Q(resolved_at__isnull=False),
                name="tickets_ticket_resolved_has_timestamp",
            ),
            # still being worked on -> resolved_at must be empty.
            models.CheckConstraint(
                condition=~models.Q(status__in=UNRESOLVED_STATUSES)
                | models.Q(resolved_at__isnull=True),
                name="tickets_ticket_unresolved_has_no_timestamp",
            ),
        ]
        indexes = [
            # Index names are limited to 30 characters by Django.
            models.Index(fields=["organization", "status"], name="tkt_org_status_idx"),
            models.Index(
                fields=["organization", "assignee"], name="tkt_org_assignee_idx"
            ),
            models.Index(
                fields=["organization", "creator"], name="tkt_org_creator_idx"
            ),
            models.Index(
                fields=["organization", "created_at"], name="tkt_org_created_idx"
            ),
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.title
