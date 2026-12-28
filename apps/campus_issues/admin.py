from django.contrib import admin

from apps.accounts.admin import SuperuserOnlyAdminMixin

from .models import (
    Category,
    Feedback,
    Issue,
    IssueComment,
    IssueHistory,
    IssueSupport,
    Location,
)


class ReadOnlySuperuserAdminMixin(SuperuserOnlyAdminMixin):
    """Superuser-only read-only admin preventing workflow bypass."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Category)
class CategoryAdmin(SuperuserOnlyAdminMixin, admin.ModelAdmin):
    list_display = ("name",)
    search_fields = ("name",)


@admin.register(Location)
class LocationAdmin(SuperuserOnlyAdminMixin, admin.ModelAdmin):
    list_display = ("building", "room_or_zone")
    list_filter = ("building",)
    search_fields = ("building", "room_or_zone")


@admin.register(Issue)
class IssueAdmin(SuperuserOnlyAdminMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "title",
        "status",
        "gravity",
        "gravity_confirmed",
        "category",
        "location",
        "author",
        "created_at",
    )
    list_filter = ("status", "gravity", "gravity_confirmed", "category", "location")
    search_fields = ("title", "description", "author__email")
    readonly_fields = (
        "status",
        "author",
        "gravity_confirmed",
        "duplicate_of",
        "created_at",
        "updated_at",
        "resolved_at",
    )

    def has_add_permission(self, request):
        return False


@admin.register(IssueHistory)
class IssueHistoryAdmin(ReadOnlySuperuserAdminMixin, admin.ModelAdmin):
    list_display = ("issue", "old_status", "new_status", "actor", "created_at")
    list_filter = ("new_status", "created_at")
    search_fields = ("issue__title", "comment")


@admin.register(IssueSupport)
class IssueSupportAdmin(ReadOnlySuperuserAdminMixin, admin.ModelAdmin):
    list_display = ("issue", "student", "created_at")


@admin.register(IssueComment)
class IssueCommentAdmin(ReadOnlySuperuserAdminMixin, admin.ModelAdmin):
    list_display = ("issue", "author", "created_at")


@admin.register(Feedback)
class FeedbackAdmin(ReadOnlySuperuserAdminMixin, admin.ModelAdmin):
    list_display = ("issue", "author", "rating", "updated_at")
