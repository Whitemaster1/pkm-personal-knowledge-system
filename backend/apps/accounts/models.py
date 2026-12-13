"""用户账户扩展资料模型。"""

from django.conf import settings
from django.db import models


class UserProfile(models.Model):
    """用户扩展资料与系统偏好设置。"""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
        verbose_name="用户",
    )
    nickname = models.CharField("昵称", max_length=50, blank=True, default="")
    bio = models.CharField("个人简介", max_length=200, blank=True, default="")
    auto_tag_on_save = models.BooleanField(
        "无标签保存时自动补全标签",
        default=False,
    )
    llm_api_key_encrypted = models.TextField(
        "个人 AI API 密钥（密文）",
        blank=True,
        default="",
    )
    llm_base_url = models.CharField(
        "个人 AI Base URL",
        max_length=300,
        blank=True,
        default="",
    )
    llm_model = models.CharField(
        "个人对话模型",
        max_length=128,
        blank=True,
        default="",
    )
    embedding_model = models.CharField(
        "个人向量模型",
        max_length=128,
        blank=True,
        default="",
    )
    vision_model = models.CharField(
        "个人视觉模型",
        max_length=128,
        blank=True,
        default="",
    )
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "用户资料"
        verbose_name_plural = "用户资料"

    def __str__(self) -> str:
        return self.nickname or self.user.username


def get_or_create_profile(user) -> UserProfile:
    """安全获取或补建用户的扩展资料，防止历史账号或超级管理员缺少 profile。"""
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return profile
