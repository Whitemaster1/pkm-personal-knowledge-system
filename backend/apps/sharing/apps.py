from django.apps import AppConfig


class SharingConfig(AppConfig):
    """公开分享、导出与批量导入模块配置。"""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.sharing"
    verbose_name = "分享与导出"
