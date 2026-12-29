from django.contrib import admin

from .models import Invitation, Membership, Organization


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "slug")
    ordering = ("name",)
    readonly_fields = ("id", "created_at")
    # Suggests a slug while typing the name (slugified, so already lowercase).
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "organization", "role", "is_active", "joined_at")
    # __str__ and list_display read user and organization on every row;
    # without this the list page runs extra queries per row (N+1).
    list_select_related = ("user", "organization")
    list_filter = ("role", "is_active")
    search_fields = ("user__email", "organization__name", "organization__slug")
    ordering = ("-joined_at",)
    # Fields set automatically cannot be edited, so they must be read-only
    # to be displayed at all.
    readonly_fields = ("id", "joined_at")
    # Avoids rendering a dropdown with every user and organization.
    raw_id_fields = ("user", "organization", "invited_by")


@admin.register(Invitation)
class InvitationAdmin(admin.ModelAdmin):
    list_display = (
        "email",
        "organization",
        "role",
        "status",
        "expires_at",
        "created_at",
    )
    list_select_related = ("organization",)
    list_filter = ("status", "role")
    search_fields = ("email", "organization__name", "organization__slug")
    ordering = ("-created_at",)
    # The hash is shown for debugging only and can never be edited.
    readonly_fields = ("id", "token_hash", "created_at", "accepted_at")
    raw_id_fields = ("organization", "invited_by")

    def has_add_permission(self, request):
        # Invitations are created through the API only: the secure token (and
        # its hash) must be generated and emailed by the application, and
        # a hand-made row would have no valid token.
        return False
