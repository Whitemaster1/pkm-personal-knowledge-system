from django.apps import AppConfig


class AiConfig(AppConfig):
    """AI 引擎（RAG / 自动标签 / 混合 OCR）模块配置。"""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.ai"
    verbose_name = "AI 引擎"

    def ready(self) -> None:
        from apps.ai.signals import register_note_signals

        register_note_signals()
