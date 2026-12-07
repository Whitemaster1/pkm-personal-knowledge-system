"""AI 引擎模块 Django Admin 配置。"""

from django.contrib import admin

from apps.ai.models import AIQueryLog


@admin.register(AIQueryLog)
class AIQueryLogAdmin(admin.ModelAdmin):
    """AI 问答日志后台管理视图。"""

    list_display = (
        "id",
        "owner",
        "question_preview",
        "model_name",
        "feedback",
        "retrieval_ms",
        "latency_ms",
        "created_at",
    )
    list_select_related = ("owner",)
    list_filter = ("feedback", "model_name", "created_at")
    search_fields = ("question", "answer", "model_name", "owner__username")
    raw_id_fields = ("owner",)
    readonly_fields = ("created_at",)
    ordering = ("-created_at", "-id")

    @admin.display(description="问题摘要")
    def question_preview(self, obj: AIQueryLog) -> str:
        text = (obj.question or "").strip()
        return text if len(text) <= 40 else f"{text[:40]}..."
