from django.apps import AppConfig


class CommonConfig(AppConfig):
    """公共基础模块配置。"""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.common"
    verbose_name = "公共基础"
