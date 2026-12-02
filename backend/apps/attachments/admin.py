"""附件 Admin 后台配置。"""

from django.contrib import admin

from apps.attachments.models import Attachment


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    """附件后台管理视图。"""

    list_display = ("id", "original_name", "owner", "note", "is_image", "size", "created_at")
    list_filter = ("is_image", "created_at")
    search_fields = ("original_name", "owner__username", "note__title")
    readonly_fields = ("created_at",)
