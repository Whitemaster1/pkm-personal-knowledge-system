from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """用户认证与个人设置模块配置。"""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    verbose_name = "用户账户"
