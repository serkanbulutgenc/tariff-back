from django.contrib import admin

from .models import SyncRun


@admin.register(SyncRun)
class SyncRunAdmin(admin.ModelAdmin):
    """To look at only: was there a complete walk, and what did it do."""

    list_display = [
        "started_at",
        "finished_at",
        "outcome",
        "complete",
        "pages_read",
        "rows_seen",
        "new",
        "changed",
        "hidden",
        "failed_details",
    ]
    list_filter = ["outcome", "complete"]
    ordering = ["-started_at"]

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False
