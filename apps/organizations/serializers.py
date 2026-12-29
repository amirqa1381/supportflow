import json

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework import serializers

from .models import INVITABLE_ROLES, Invitation, Membership, Organization, Role

User = get_user_model()


class OrganizationListSerializer(serializers.ModelSerializer):
    """
    Output for "my organizations". Minimum exposure on purpose: every member,
    including customers, can call it, so `settings` and `is_active` are not
    included. Staff-only configuration belongs on a separate, role-checked
    endpoint (the detail endpoint).
    """

    class Meta:
        model = Organization
        fields = ["id", "name", "slug"]
        read_only_fields = fields


class OrganizationCreateSerializer(serializers.ModelSerializer):
    """
    Input: name and slug only. Everything else (is_active, settings, the
    owner, the role) is decided by the server, never by the request body.
    """

    class Meta:
        model = Organization
        fields = ["id", "name", "slug"]
        read_only_fields = ["id"]

    def validate_slug(self, value):
        value = value.lower()
        # Friendly message only. Two requests can both pass this check at the
        # same time, so the Lower("slug") DB constraint is the real guarantee.
        if Organization.objects.filter(slug__iexact=value).exists():
            raise serializers.ValidationError("This slug is already taken.")
        return value

    def create(self, validated_data):
        # The owner is always the authenticated user, never a body field.
        user = self.context["request"].user
        try:
            # atomic() is INSIDE the try: the failed statement must leave the
            # atomic block (rolling back) before we handle the exception.
            with transaction.atomic():
                organization = Organization.objects.create(**validated_data)
                Membership.objects.create(
                    user=user,
                    organization=organization,
                    role=Role.OWNER,
                )
        except IntegrityError:
            # Only the slug can collide here (name is not unique, and the
            # membership is brand new), so this is the lost-race case.
            raise serializers.ValidationError(
                {"slug": ["This slug is already taken."]}
            ) from None
        return organization


class OrganizationDetailSerializer(serializers.ModelSerializer):
    """Read shape for every member. `role` is the REQUESTER's role."""

    role = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = ["id", "name", "slug", "created_at", "role"]
        read_only_fields = fields

    def get_role(self, obj) -> str:
        # Set by OrganizationPermission, so no extra query.
        return self.context["request"].membership.role


class OrganizationStaffDetailSerializer(OrganizationDetailSerializer):
    """Read shape for roles that may update the organization (adds settings)."""

    class Meta(OrganizationDetailSerializer.Meta):
        fields = OrganizationDetailSerializer.Meta.fields + ["settings"]
        read_only_fields = fields


class OrganizationUpdateSerializer(serializers.ModelSerializer):
    """
    Input for PATCH. Only name and settings are editable.
    `settings` is REPLACED as a whole, not merged with the stored value.
    """

    class Meta:
        model = Organization
        fields = ["name", "settings"]

    def validate_settings(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Settings must be a dictionary.")
        if len(json.dumps(value, separators=(",", ":")).encode("utf-8")) > 10_000:
            raise serializers.ValidationError("Settings must not exceed 10 KB.")
        return value


class MemberUserSerializer(serializers.ModelSerializer):
    """The few user fields staff may see about a member. Never more."""

    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name"]
        read_only_fields = fields


class MemberSerializer(serializers.ModelSerializer):
    """Output for one membership. `id` is the MEMBERSHIP id, not the user id."""

    user = MemberUserSerializer(read_only=True)

    class Meta:
        model = Membership
        fields = ["id", "role", "joined_at", "user"]
        read_only_fields = fields


class MemberRoleUpdateSerializer(serializers.Serializer):
    """
    Input for changing a role: `role` only, and it is required.
    (A plain Serializer, because a ModelSerializer would make `role` optional
    on a PATCH, so an empty body would "succeed" without changing anything.)
    """

    role = serializers.ChoiceField(choices=Role.choices)


class InvitationCreateSerializer(serializers.Serializer):
    """
    Input for creating an invitation: email and role only.
    `owner` is not among the choices, so it is rejected here (and by the DB).
    """

    email = serializers.EmailField(max_length=255)
    role = serializers.ChoiceField(
        choices=[(r.value, r.label) for r in INVITABLE_ROLES]
    )

    def validate_email(self, value):
        return value.strip().lower()


class InvitationSerializer(serializers.ModelSerializer):
    """
    Output for staff. Deliberately has NO token and NO token_hash: the raw
    token exists only in the email, and the hash is not for clients either.
    """

    class Meta:
        model = Invitation
        fields = ["id", "email", "role", "status", "created_at", "expires_at"]
        read_only_fields = fields


class InvitationAcceptSerializer(serializers.Serializer):
    # token_urlsafe(32) is 43 characters; the cap stops absurd inputs from
    # being hashed.
    token = serializers.CharField(max_length=128)
