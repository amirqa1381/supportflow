from django.db import IntegrityError, transaction
from rest_framework import serializers
import json

from .models import Membership, Organization, Role


class OrganizationListSerializer(serializers.ModelSerializer):
    """
    Output for "my organizations". Minimum exposure on purpose: every member,
    including customers, can call it, so `settings` and `is_active` are not
    included. Staff-only configuration belongs on a separate, role-checked
    endpoint (Day 3).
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
    role = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = ["id", "name", "slug", "created_at", "role"]
        read_only_fields = fields

    def get_role(self, obj):
        # TODO: the REQUESTER's role, from self.context["request"].membership
        role = self.context["request"].membership.role
        return role


class OrganizationStaffDetailSerializer(OrganizationDetailSerializer):
    class Meta(OrganizationDetailSerializer.Meta):
        fields = OrganizationDetailSerializer.Meta.fields + ["settings"]
        read_only_fields = fields


class OrganizationUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ["name", "settings"]

    def validate_settings(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Settings must be a dictionary.")
        if len(json.dumps(value, separators=(",", ":")).encode("utf-8")) > 10_000:
            raise serializers.ValidationError("Settings must not exceed 10 KB.")
        return value

    
