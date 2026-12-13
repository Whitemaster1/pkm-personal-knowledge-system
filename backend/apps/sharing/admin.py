"""分享模型 Django Admin 配置。"""

from django.contrib import admin, messages
from django.utils import timezone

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
        "has_password_display",
        "effective_status",
        "view_count",
        "expires_at",
        "created_at",
    )
    list_select_related = ("owner", "note")
    list_filter = ("is_active", "expires_at", "created_at")
    search_fields = ("token", "note__title", "owner__username")
    raw_id_fields = ("owner", "note")
    readonly_fields = ("token", "password_hash", "view_count", "created_at", "updated_at")
    ordering = ("-created_at", "-id")
    actions = ("deactivate_shares", "activate_shares")

    @admin.display(description="密码保护", boolean=True)
    def has_password_display(self, obj: NoteShare) -> bool:
        return obj.has_password

    @admin.display(description="有效状态")
    def effective_status(self, obj: NoteShare) -> str:
        if not obj.is_active:
            return "已停用"
        if obj.is_expired:
            return "已过期"
        return "有效"

    @admin.action(description="批量停用公开分享")
    def deactivate_shares(self, request, queryset) -> None:
        total = queryset.count()
        updated = queryset.filter(is_active=True).update(
            is_active=False,
            updated_at=timezone.now(),
        )
        self.message_user(
            request,
            f"已停用 {updated} 条公开分享链接（共选中 {total} 条）。",
            messages.SUCCESS,
        )

    @admin.action(description="批量启用公开分享")
    def activate_shares(self, request, queryset) -> None:
        total = queryset.count()
        updated = queryset.filter(is_active=False).update(
            is_active=True,
            updated_at=timezone.now(),
        )
        self.message_user(
            request,
            f"已重新启用 {updated} 条公开分享链接（共选中 {total} 条）。",
            messages.SUCCESS,
        )
