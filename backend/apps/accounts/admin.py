"""用户账户 Admin 配置。"""

from django.contrib import admin
from django.db.models import Count, Q

from apps.accounts.models import UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    """用户资料后台管理视图。"""

    list_display = (
        "id",
        "user",
        "nickname",
        "auto_tag_on_save",
        "note_count_display",
        "created_at",
        "updated_at",
    )
    list_select_related = ("user",)
    list_filter = ("auto_tag_on_save", "created_at")
    search_fields = ("user__username", "nickname", "user__email")
    raw_id_fields = ("user",)
    readonly_fields = ("created_at", "updated_at")
    ordering = ("-created_at", "-id")

    def get_queryset(self, request):
        """预加载关联用户并聚合统计有效笔记数，避免列表页 N+1 查询。"""
        qs = super().get_queryset(request).select_related("user")
        return qs.annotate(
            _note_count=Count(
                "user__notes",
                filter=Q(user__notes__is_deleted=False),
                distinct=True,
            )
        )

    @admin.display(description="有效笔记数", ordering="_note_count")
    def note_count_display(self, obj: UserProfile) -> int:
        annotated = getattr(obj, "_note_count", None)
        if annotated is not None:
            return annotated
        return obj.user.notes.filter(is_deleted=False).count()
