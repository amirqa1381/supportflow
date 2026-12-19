from django.db import transaction
from django.db.models import Q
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

from .models import Membership, Organization, Role
from .rbac import (
    MEMBER_CHANGE_ROLE,
    MEMBER_REMOVE,
    MEMBER_VIEW,
    ORGANIZATION_UPDATE,
    ORGANIZATION_VIEW,
    can_manage_role,
    role_has_permission,
)
from .serializers import (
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