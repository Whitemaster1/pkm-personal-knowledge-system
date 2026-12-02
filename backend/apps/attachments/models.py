"""附件与图片存储数据模型。"""

import uuid
from pathlib import Path
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone


def attachment_upload_path(instance: "Attachment", filename: str) -> str:
    """生成隔离且防路径穿越的附件存储路径。"""
    clean_name = Path((filename or "").replace("\\", "/")).name
    ext = Path(clean_name).suffix.lower()[:16]
    now = timezone.localtime()
    owner_part = instance.owner_id or "anon"
    return f"attachments/{owner_part}/{now:%Y/%m}/{uuid.uuid4().hex}{ext}"


class Attachment(models.Model):
    """用户上传的图片或文档附件。"""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="attachments",
        verbose_name="所属用户",
    )
    note = models.ForeignKey(
        "notes.Note",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attachments",
        verbose_name="关联笔记",
    )
    file = models.FileField("文件", upload_to=attachment_upload_path, max_length=255)
    original_name = models.CharField("原始文件名", max_length=255)
    size = models.PositiveBigIntegerField("文件大小（字节）", default=0)
    mime_type = models.CharField("MIME 类型", max_length=120, blank=True, default="")
    is_image = models.BooleanField("是否为图片", default=False)
    created_at = models.DateTimeField("上传时间", auto_now_add=True)

    class Meta:
        db_table = "attachments_attachment"
        verbose_name = "附件"
        verbose_name_plural = "附件"
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["owner", "-created_at"], name="idx_att_owner_created"),
            models.Index(fields=["owner", "note"], name="idx_att_owner_note"),
        ]

    def __str__(self) -> str:
        return f"{self.original_name} ({self.owner_id})"
