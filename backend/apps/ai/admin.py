"""AI 引擎模块 Django Admin 配置。"""

from django.contrib import admin

from apps.ai.models import AIQueryLog, NoteOCRRecord


@admin.register(AIQueryLog)
class AIQueryLogAdmin(admin.ModelAdmin):
    """AI 问答日志后台管理视图。"""

    list_display = (
        "id",
        "owner",
        "question_preview",
        "model_name",
        "feedback",
        "citation_count",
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

    @admin.display(description="引用数")
    def citation_count(self, obj: AIQueryLog) -> int:
        return len(obj.citations or [])


@admin.register(NoteOCRRecord)
class NoteOCRRecordAdmin(admin.ModelAdmin):
    """笔记 OCR 识别记录后台管理视图。"""

    list_display = (
        "id",
        "owner",
        "note",
        "attachment",
        "engine",
        "confidence_percent",
        "upgraded_to_vision",
        "upgrade_reason",
        "created_at",
    )
    list_select_related = ("owner", "note", "attachment")
    list_filter = ("engine", "upgraded_to_vision", "created_at")
    search_fields = ("note__title", "owner__username", "upgrade_reason", "raw_text")
    raw_id_fields = ("owner", "note", "attachment")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("-created_at", "-id")

    @admin.display(description="置信度", ordering="confidence")
    def confidence_percent(self, obj: NoteOCRRecord) -> str:
        val = float(obj.confidence or 0.0)
        pct = val * 100.0 if val <= 1.0 else val
        return f"{pct:.1f}%"
