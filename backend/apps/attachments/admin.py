"""附件 Admin 后台配置。"""

from django.contrib import admin

from apps.attachments.models import Attachment


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    """附件后台管理视图。"""

    list_display = (
        "id",
        "original_name",
        "owner",
        "note",
        "is_image",
        "mime_type",
        "human_size",
        "created_at",
    )
    list_select_related = ("owner", "note")
    list_filter = ("is_image", "created_at")
    search_fields = ("original_name", "mime_type", "owner__username", "note__title")
    raw_id_fields = ("owner", "note")
    readonly_fields = ("size", "created_at")
    ordering = ("-created_at", "-id")

    @admin.display(description="文件大小", ordering="size")
    def human_size(self, obj: Attachment) -> str:
        size = int(obj.size or 0)
        if size < 1024:
            return f"{size} B"
        if size < 1024 * 1024:
            return f"{size / 1024:.1f} KB"
        return f"{size / (1024 * 1024):.2f} MB"
