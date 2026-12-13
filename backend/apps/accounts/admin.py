"""用户账户 Admin 配置。"""

from django.contrib import admin
from django.db.models import Count, Q

from apps.accounts.crypto import decrypt_secret, mask_secret
from apps.accounts.models import UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    """用户资料后台管理视图。"""

    list_display = (
        "id",
        "user",
        "nickname",
        "auto_tag_on_save",
        "ai_config_source_display",
        "note_count_display",
        "created_at",
        "updated_at",
    )
    list_select_related = ("user",)
    list_filter = ("auto_tag_on_save", "created_at")
    search_fields = ("user__username", "nickname", "user__email")
    raw_id_fields = ("user",)
    exclude = ("llm_api_key_encrypted",)
    readonly_fields = (
        "ai_config_source_display",
        "api_key_masked_display",
        "created_at",
        "updated_at",
    )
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

    @staticmethod
    def _safe_decrypt_key(obj: UserProfile | None) -> tuple[str, bool]:
        """安全尝试解密个人 API Key，密文异常时不崩溃。"""
        if obj is None:
            return "", False
        raw = getattr(obj, "llm_api_key_encrypted", "") or ""
        if not raw:
            return "", False
        try:
            return decrypt_secret(raw).strip(), False
        except ValueError:
            return "", True

    @admin.display(description="AI 配置来源")
    def ai_config_source_display(self, obj: UserProfile) -> str:
        key, corrupted = self._safe_decrypt_key(obj)
        if corrupted:
            return "个人密钥异常"
        return "个人密钥" if key else "跟随系统"

    @admin.display(description="个人 API 密钥（脱敏）")
    def api_key_masked_display(self, obj: UserProfile) -> str:
        key, corrupted = self._safe_decrypt_key(obj)
        if corrupted:
            return "密文损坏（需重设）"
        return mask_secret(key) if key else "未配置"
