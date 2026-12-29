from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.generics import (
    GenericAPIView,
    ListAPIView,
    ListCreateAPIView,
    RetrieveUpdateAPIView,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.common.permissions import OrganizationPermission

from .emails import send_invitation_email
from .invitations import generate_token, hash_token, new_expiry
from .models import Invitation, InvitationStatus, Membership, Organization, Role
from .rbac import (
    INVITATION_MANAGE,
    MEMBER_CHANGE_ROLE,
    MEMBER_INVITE,
    MEMBER_REMOVE,
    MEMBER_VIEW,
    ORGANIZATION_UPDATE,
    ORGANIZATION_VIEW,
    can_manage_role,
    role_has_permission,
)
from .serializers import (
    InvitationAcceptSerializer,
    InvitationCreateSerializer,
    InvitationSerializer,
    MemberRoleUpdateSerializer,
    MemberSerializer,
    OrganizationCreateSerializer,
    OrganizationDetailSerializer,
    OrganizationListSerializer,
    OrganizationStaffDetailSerializer,
    OrganizationUpdateSerializer,
)


class OrganizationListCreateView(ListCreateAPIView):
    """
    GET  /api/organizations/  organizations where the requester has an active
                              membership (paginated)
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
    """
    GET   /api/organizations/{org_id}/  any member (settings only for staff)
    PATCH /api/organizations/{org_id}/  owner and admin (name, settings)
    """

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


class MemberListView(ListAPIView):
    """
    GET /api/organizations/{org_id}/members/
    Active members of the requester's organization (owner, admin, agent).
    """

    serializer_class = MemberSerializer
    permission_classes = [IsAuthenticated, OrganizationPermission]
    required_permissions = {"GET": MEMBER_VIEW}

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Membership.objects.none()
        # Scoped to the organization the permission class resolved: rows of
        # other tenants are simply not in the queryset.
        # select_related("user") avoids one query per member (N+1).
        return (
            Membership.objects.filter(
                organization=self.request.membership.organization,
                is_active=True,
            )
            .select_related("user")
            .order_by("user__email", "id")
        )


class MemberDetailView(GenericAPIView):
    """
    PATCH  /api/organizations/{org_id}/members/{member_id}/  change a role
    DELETE /api/organizations/{org_id}/members/{member_id}/  remove (soft delete)

    `member_id` is the MEMBERSHIP id. Rules, in the order they are checked:
      1. the actor's role must still hold the permission (re-read under lock)
      2. nobody changes or removes themselves
      3. the actor must be able to manage the target's current role AND,
         for a role change, the new role (see rbac.can_manage_role)
      4. the last active owner can never be demoted or removed
    """

    permission_classes = [IsAuthenticated, OrganizationPermission]
    required_permissions = {"PATCH": MEMBER_CHANGE_ROLE, "DELETE": MEMBER_REMOVE}
    http_method_names = ["patch", "delete"]
    serializer_class = MemberRoleUpdateSerializer
    # Never used for lookups (see _lock_rows). It only lets drf-spectacular
    # work out the type of member_id, and .none() makes any accidental use
    # fail safe (everything would be a 404).
    queryset = Membership.objects.none()

    def _lock_rows(self, target_pk):
        """
        Lock and re-read the rows this decision depends on, inside the
        caller's transaction: the actor, the target and every active owner.

        Why: the role and the owner count can change while this request is
        running. Without the lock, two owners demoting each other at the same
        moment would each see "2 owners", both succeed, and leave the
        organization with none (and nobody would get an error).

        Ordering by pk gives every request the same lock order, which avoids
        deadlocks. of=("self",) locks only membership rows, not users.
        The tenant scoping lives here: every row must belong to the
        requester's organization, so another tenant's member_id is a 404.
        """
        actor_pk = self.request.membership.pk
        org = self.request.membership.organization
        rows = {
            m.pk: m
            for m in Membership.objects.select_related("user")
            .select_for_update(of=("self",))
            .filter(
                Q(pk__in=[actor_pk, target_pk], organization=org)
                | Q(organization=org, role=Role.OWNER, is_active=True)
            )
            .order_by("pk")
        }
        actor = rows.get(actor_pk)
        target = rows.get(target_pk)
        if actor is None or not actor.is_active:
            raise NotFound  # the actor was removed while this ran
        if target is None or not target.is_active:
            raise NotFound  # other tenant, unknown id, or already removed
        active_owners = [
            m for m in rows.values() if m.role == Role.OWNER and m.is_active
        ]
        return actor, target, active_owners

    @staticmethod
    def _require_permission(actor, permission):
        # The permission class checked the role from the start of the request;
        # this checks the FRESH role read under the lock.
        if not role_has_permission(actor.role, permission):
            raise PermissionDenied()

    def patch(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new_role = serializer.validated_data["role"]

        with transaction.atomic():
            actor, target, active_owners = self._lock_rows(kwargs["member_id"])
            self._require_permission(actor, MEMBER_CHANGE_ROLE)
            if target.pk == actor.pk:
                raise PermissionDenied("You cannot change your own role.")
            if not (
                can_manage_role(actor.role, target.role)
                and can_manage_role(actor.role, new_role)
            ):
                raise PermissionDenied("Your role may not make this change.")
            if (
                target.role == Role.OWNER
                and new_role != Role.OWNER
                and len(active_owners) <= 1
            ):
                raise ValidationError(
                    {"detail": "The last active owner cannot be demoted."}
                )
            target.role = new_role
            target.save(update_fields=["role"])

        return Response(
            MemberSerializer(target, context=self.get_serializer_context()).data
        )

    def delete(self, request, *args, **kwargs):
        with transaction.atomic():
            actor, target, active_owners = self._lock_rows(kwargs["member_id"])
            self._require_permission(actor, MEMBER_REMOVE)
            if target.pk == actor.pk:
                raise PermissionDenied("You cannot remove yourself.")
            if not can_manage_role(actor.role, target.role):
                raise PermissionDenied("Your role may not remove this member.")
            if target.role == Role.OWNER and len(active_owners) <= 1:
                raise ValidationError(
                    {"detail": "The last active owner cannot be removed."}
                )
            # Soft delete: the row stays (history, and the unique
            # (user, organization) constraint means re-inviting must
            # reactivate this row instead of inserting a new one).
            target.is_active = False
            target.save(update_fields=["is_active"])

        return Response(status=status.HTTP_204_NO_CONTENT)


# One message for every way an invitation can be unusable (unknown, used,
# expired, revoked, wrong person, inactive organization), so nobody can probe
# which of them it was.
INVALID_INVITATION = "Invitation is invalid or has expired."


class InvitationListCreateView(ListCreateAPIView):
    """
    GET  /api/organizations/{org_id}/invitations/  open invitations (staff)
    POST /api/organizations/{org_id}/invitations/  invite someone by email

    The response never contains the token or its hash.
    """

    permission_classes = [IsAuthenticated, OrganizationPermission]
    required_permissions = {"GET": INVITATION_MANAGE, "POST": MEMBER_INVITE}

    @property
    def throttle_scope(self):
        # POST only, so listing does not use up the invitation budget.
        method = getattr(getattr(self, "request", None), "method", None)
        return "invite_create" if method == "POST" else None

    def get_serializer_class(self):
        if self.request.method == "POST":
            return InvitationCreateSerializer
        return InvitationSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Invitation.objects.none()
        return Invitation.objects.filter(
            organization=self.request.membership.organization,
            status=InvitationStatus.PENDING,
            expires_at__gt=timezone.now(),
        ).order_by("-created_at", "id")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        role = serializer.validated_data["role"]
        actor = request.membership
        organization = actor.organization

        # Same two-sided idea as role changes: an admin may invite agents and
        # customers, only an owner may invite admins.
        if not can_manage_role(actor.role, role):
            raise PermissionDenied("Your role may not invite this role.")

        raw_token, token_hash = generate_token()
        try:
            with transaction.atomic():
                # The actor is staff, so a clear message leaks nothing.
                if Membership.objects.filter(
                    organization=organization,
                    is_active=True,
                    user__email__iexact=email,
                ).exists():
                    raise ValidationError(
                        {"email": ["This person is already a member."]}
                    )
                # Stale pending invitations must not block a new one through
                # the partial unique index. Expiry is lazy: no background job.
                Invitation.objects.filter(
                    organization=organization,
                    email__iexact=email,
                    status=InvitationStatus.PENDING,
                    expires_at__lte=timezone.now(),
                ).update(status=InvitationStatus.EXPIRED)
                invitation = Invitation.objects.create(
                    organization=organization,
                    email=email,
                    role=role,
                    token_hash=token_hash,
                    invited_by=request.user,
                    expires_at=new_expiry(),
                )
        except IntegrityError:
            # A live pending invitation already exists (the partial unique
            # index is the real guarantee, also when two requests race).
            raise ValidationError(
                {"email": ["An invitation for this email is already pending."]}
            ) from None

        # Send only after the data is committed, so we never email a link
        # for an invitation that was rolled back.
        transaction.on_commit(lambda: send_invitation_email(invitation, raw_token))

        return Response(
            InvitationSerializer(invitation).data, status=status.HTTP_201_CREATED
        )


class InvitationRevokeView(GenericAPIView):
    """DELETE /api/organizations/{org_id}/invitations/{invitation_id}/"""

    permission_classes = [IsAuthenticated, OrganizationPermission]
    required_permissions = {"DELETE": INVITATION_MANAGE}
    http_method_names = ["delete"]
    serializer_class = InvitationSerializer
    # Never used for lookups; lets drf-spectacular type invitation_id.
    queryset = Invitation.objects.none()

    def delete(self, request, *args, **kwargs):
        actor = request.membership
        with transaction.atomic():
            # Tenant-scoped lookup: another organization's invitation is
            # simply not found. Locked, so a concurrent accept waits.
            invitation = (
                Invitation.objects.select_for_update()
                .filter(
                    pk=kwargs["invitation_id"],
                    organization=actor.organization,
                    status=InvitationStatus.PENDING,
                )
                .first()
            )
            if invitation is None:
                raise NotFound
            if not can_manage_role(actor.role, invitation.role):
                raise PermissionDenied("Your role may not revoke this invitation.")
            invitation.status = InvitationStatus.REVOKED
            invitation.save(update_fields=["status"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class InvitationAcceptView(GenericAPIView):
    """
    POST /api/invitations/accept/   {"token": "..."}

    POST, not GET: link prefetchers and mail scanners must not be able to
    consume an invitation. The caller must be logged in AS the invited email.
    Every failure returns the same generic 400.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = InvitationAcceptSerializer
    throttle_scope = "invite_accept"
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token_hash = hash_token(serializer.validated_data["token"])
        user_email = (request.user.email or "").strip().lower()
        now = timezone.now()

        try:
            with transaction.atomic():
                # Row lock: two simultaneous accepts of one token cannot both
                # succeed. of=("self",) locks the invitation, not the org.
                invitation = (
                    Invitation.objects.select_for_update(of=("self",))
                    .select_related("organization")
                    .filter(token_hash=token_hash)
                    .first()
                )
                if (
                    invitation is None
                    or invitation.status != InvitationStatus.PENDING
                    or invitation.expires_at <= now
                    or not invitation.organization.is_active
                    or invitation.email != user_email
                ):
                    raise ValidationError({"detail": INVALID_INVITATION})

                membership = (
                    Membership.objects.select_for_update()
                    .filter(
                        user=request.user, organization_id=invitation.organization_id
                    )
                    .first()
                )
                if membership is not None and membership.is_active:
                    raise ValidationError({"detail": INVALID_INVITATION})

                if membership is None:
                    Membership.objects.create(
                        user=request.user,
                        organization_id=invitation.organization_id,
                        role=invitation.role,
                        invited_by_id=invitation.invited_by_id,
                    )
                else:
                    # A removed member comes back: reactivate the SAME row
                    # (the unique constraint allows only one per person) and
                    # RESET everything from the invitation, so a former owner
                    # invited back as a customer is not an owner again.
                    membership.is_active = True
                    membership.role = invitation.role
                    membership.invited_by_id = invitation.invited_by_id
                    membership.joined_at = now
                    membership.save(
                        update_fields=["is_active", "role", "invited_by", "joined_at"]
                    )

                invitation.status = InvitationStatus.ACCEPTED
                invitation.accepted_at = now
                invitation.save(update_fields=["status", "accepted_at"])
        except IntegrityError:
            # Lost a race on the unique (user, organization) constraint.
            raise ValidationError({"detail": INVALID_INVITATION}) from None

        return Response(
            {
                "organization": OrganizationListSerializer(
                    invitation.organization
                ).data,
                "role": invitation.role,
            }
        )
