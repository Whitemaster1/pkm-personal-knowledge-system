"""公开分享链接模型。"""

import secrets
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone


def generate_share_token() -> str:
    """生成高熵 URL 安全分享令牌（32 字符）。"""
    return secrets.token_urlsafe(24)


class NoteShare(models.Model):
    """笔记公开分享配置模型。"""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="note_shares",
        verbose_name="所属用户",
    )
    note = models.ForeignKey(
        "notes.Note",
        on_delete=models.CASCADE,
        related_name="shares",
        verbose_name="关联笔记",
    )
    token = models.CharField(
        max_length=64,
        unique=True,
        default=generate_share_token,
        verbose_name="分享令牌",
    )
    password_hash = models.CharField(
        max_length=128,
        blank=True,
        default="",
        verbose_name="访问密码哈希",
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        default=None,
        verbose_name="过期时间",
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name="是否启用",
    )
    view_count = models.PositiveIntegerField(
        default=0,
        verbose_name="访问次数",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="创建时间",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="更新时间",
    )

    class Meta:
        db_table = "sharing_noteshare"
        verbose_name = "笔记分享"
        verbose_name_plural = "笔记分享"
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["owner", "-created_at"],
                name="idx_share_owner_created",
            ),
            models.Index(
                fields=["owner", "note"],
                name="idx_share_owner_note",
            ),
        ]
        constraints: ClassVar[list[models.UniqueConstraint]] = [
            models.UniqueConstraint(
                fields=["owner", "note"],
                name="uniq_noteshare_owner_note",
            ),
        ]

    def __str__(self) -> str:
        return f"Share#{self.pk} ({self.token})"

    @property
    def has_password(self) -> bool:
        """当前分享是否启用了访问密码保护。"""
        return bool(self.password_hash)

    @property
    def is_expired(self) -> bool:
        """当前分享链接是否已超过有效期。"""
        return self.expires_at is not None and timezone.now() >= self.expires_at
