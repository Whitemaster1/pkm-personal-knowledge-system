from django.apps import AppConfig


class AttachmentsConfig(AppConfig):
    """附件与图片存储模块配置。"""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.attachments"
    verbose_name = "附件管理"
