from django.apps import AppConfig


class NotesConfig(AppConfig):
    """笔记、分类、标签与知识图谱模块配置。"""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.notes"
    verbose_name = "笔记管理"
