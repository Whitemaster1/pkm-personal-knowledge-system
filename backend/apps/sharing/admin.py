"""分享模型 Django Admin 配置。"""

from django.contrib import admin

from apps.sharing.models import NoteShare


@admin.register(NoteShare)
class NoteShareAdmin(admin.ModelAdmin):
    """笔记公开分享后台管理视图。"""

    list_display = (
        "id",
        "note",
        "owner",
        "token",
        "is_active",
        "view_count",
        "expires_at",
        "created_at",
    )
    list_select_related = ("owner", "note")
    list_filter = ("is_active", "created_at")
    search_fields = ("token", "note__title", "owner__username")
    raw_id_fields = ("owner", "note")
    readonly_fields = ("token", "password_hash", "view_count", "created_at", "updated_at")
    ordering = ("-created_at", "-id")
