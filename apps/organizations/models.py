import uuid

from django.conf import settings as django_settings
from django.db import models
from django.db.models.functions import Lower


class Organization(models.Model):
    """
    A tenant: a company workspace. All tenant data (tickets, comments, ...)
    will point to an Organization.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Not unique on purpose: two companies can both be called "Acme", and a
    # unique name would let anyone probe which companies use the platform.
    # The slug is the unique identifier.
    name = models.CharField(max_length=255)
    # No unique=True here: the Lower("slug") constraint below is the real
    # guarantee, and a second case-sensitive index would be redundant.
    # Lowercasing happens in save() so lookups are consistent.
    slug = models.SlugField(max_length=255, db_index=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    settings = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "Organization"
        verbose_name_plural = "Organizations"
        constraints = [
            models.UniqueConstraint(
                Lower("slug"), name="organizations_organization_slug_ci_unique"
            ),
        ]

    def save(self, *args, **kwargs):
        # Normalize in one place. Note: bulk_create() and queryset.update()
        # skip save(), so only the DB constraint protects those paths.
        self.slug = self.slug.lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Role(models.TextChoices):
    OWNER = "owner", "Owner"
    ADMIN = "admin", "Admin"
    AGENT = "agent", "Agent"
    CUSTOMER = "customer", "Customer"


class Membership(models.Model):
    """
    Links a User to an Organization and carries the role.
    A row exists only after the person has actually joined (pending
    invitations will be a separate Invitation model).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    # Lowest privilege as default, so a forgotten value fails safe.
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CUSTOMER)
    # Part of the security model: an inactive membership must give no access.
    is_active = models.BooleanField(default=True)
    invited_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="organization_invitations_sent",
    )
    # Never null: a Membership row only exists once the person has joined.
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "organization"],
                name="organizations_membership_user_org_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=Role.values),
                name="organizations_membership_role_valid",
            ),
        ]

    def __str__(self):
        return f"{self.user} in {self.organization} ({self.role})"