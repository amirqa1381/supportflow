import uuid

from django.conf import settings as django_settings
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone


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
    # db_index=False: SlugField indexes itself by default, which would add a
    # plain index plus a LIKE index on top of the Lower("slug") constraint.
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


# Roles an invitation may grant. Never OWNER: a link that hands out full
# control is the riskiest object in the system, so ownership only ever comes
# from promoting an existing member.
INVITABLE_ROLES = (Role.ADMIN, Role.AGENT, Role.CUSTOMER)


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


class InvitationStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    ACCEPTED = "accepted", "Accepted"
    REVOKED = "revoked", "Revoked"
    # Set lazily (when a new invitation for the same email is created), so no
    # background job is needed. Whether an invitation is usable is decided by
    # expires_at, never by this value alone.
    EXPIRED = "expired", "Expired"


class Invitation(models.Model):
    """
    An invitation to join an Organization with a given role.
    The invitee may not have an account yet, so it is tied to an EMAIL, not
    to a user. The raw token is emailed once and never stored: only its hash.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="invitations",
    )
    # Lowercased and trimmed in save(); Lower() in the constraint below is the
    # real guarantee (bulk_create skips save()).
    email = models.EmailField(max_length=255)
    role = models.CharField(
        max_length=20,
        choices=[(r.value, r.label) for r in INVITABLE_ROLES],
        default=Role.CUSTOMER,  # lowest privilege, so a forgotten value fails safe
    )
    # SHA-256 hex digest = 64 characters. Uniqueness is a UniqueConstraint
    # below (unique=True would add a second, useless LIKE index).
    token_hash = models.CharField(max_length=64, editable=False)
    # The inviter may be deleted later; the invitation must survive it.
    invited_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invitations_sent",
    )
    status = models.CharField(
        max_length=20,
        choices=InvitationStatus.choices,
        default=InvitationStatus.PENDING,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # At most ONE open invitation per person per organization
            # (case-insensitive). Finished ones (accepted, revoked, expired)
            # do not count, so the same person can be invited again later.
            models.UniqueConstraint(
                Lower("email"),
                "organization",
                condition=models.Q(status="pending"),
                name="organizations_invitation_one_pending_per_email",
            ),
            models.UniqueConstraint(
                fields=["token_hash"],
                name="organizations_invitation_token_hash_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=[r.value for r in INVITABLE_ROLES]),
                name="organizations_invitation_role_invitable",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=InvitationStatus.values),
                name="organizations_invitation_status_valid",
            ),
            # "accepted" must come with a timestamp.
            models.CheckConstraint(
                condition=~models.Q(status="accepted")
                | models.Q(accepted_at__isnull=False),
                name="organizations_invitation_accepted_has_timestamp",
            ),
        ]
        indexes = [
            # For "pending invitations of this organization". Index names are
            # limited to 30 characters by Django.
            models.Index(fields=["organization", "status"], name="inv_org_status_idx"),
        ]

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    def __str__(self):
        return f"{self.email} -> {self.organization} ({self.status})"
