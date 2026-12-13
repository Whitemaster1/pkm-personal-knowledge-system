"""AI 查询日志与评估数据模型（M7~M9 实现）。"""

from typing import ClassVar

from django.conf import settings
from django.db import models


class AIQueryLog(models.Model):
    """AI 混合检索 RAG 问答日志与用户反馈记录。"""

    FEEDBACK_DISLIKE = -1
    FEEDBACK_NONE = 0
    FEEDBACK_LIKE = 1
    FEEDBACK_CHOICES = (
        (FEEDBACK_DISLIKE, "踩"),
        (FEEDBACK_NONE, "未评价"),
        (FEEDBACK_LIKE, "赞"),
    )

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ai_query_logs",
        verbose_name="所属用户",
    )
    question = models.TextField(verbose_name="用户问题")
    answer = models.TextField(blank=True, default="", verbose_name="模型回答")
    scope_json = models.JSONField(default=dict, verbose_name="检索范围参数")
    retrieved_chunks = models.JSONField(default=list, verbose_name="检索命中分块")
    citations = models.JSONField(default=list, verbose_name="引用列表")
    model_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        verbose_name="模型名称",
    )
    latency_ms = models.PositiveIntegerField(default=0, verbose_name="端到端耗时(ms)")
    retrieval_ms = models.PositiveIntegerField(default=0, verbose_name="检索耗时(ms)")
    feedback = models.SmallIntegerField(
        default=FEEDBACK_NONE,
        choices=FEEDBACK_CHOICES,
        verbose_name="用户反馈",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        db_table = "ai_query_log"
        verbose_name = "AI 问答日志"
        verbose_name_plural = "AI 问答日志"
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["owner", "-created_at"],
                name="idx_ailog_owner_created",
            ),
        ]

    def __str__(self) -> str:
        preview = (self.question or "").strip()[:32]
        return f"AIQueryLog#{self.pk}({self.owner_id}: {preview})"


class OCREngine(models.TextChoices):
    """拍照识图 OCR 引擎枚举。"""

    RAPIDOCR = "rapidocr", "RapidOCR"
    VISION_LLM = "vision_llm", "Vision LLM"


class NoteOCRRecord(models.Model):
    """拍照识图笔记与原图附件的 OCR 识别元数据记录。"""

    OCREngine = OCREngine

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ocr_records",
        verbose_name="所属用户",
    )
    note = models.OneToOneField(
        "notes.Note",
        on_delete=models.CASCADE,
        related_name="ocr_record",
        verbose_name="关联笔记",
    )
    attachment = models.ForeignKey(
        "attachments.Attachment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ocr_records",
        verbose_name="关联原图附件",
    )
    engine = models.CharField(
        max_length=20,
        choices=OCREngine.choices,
        default=OCREngine.RAPIDOCR,
        verbose_name="识别引擎",
    )
    confidence = models.FloatField(default=0.0, verbose_name="平均置信度")
    upgraded_to_vision = models.BooleanField(
        default=False,
        verbose_name="是否升级至视觉模型",
    )
    upgrade_reason = models.CharField(
        max_length=120,
        blank=True,
        default="",
        verbose_name="升级原因",
    )
    raw_text = models.TextField(blank=True, default="", verbose_name="原始识别文本")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "ai_note_ocr_record"
        verbose_name = "笔记 OCR 识别记录"
        verbose_name_plural = "笔记 OCR 识别记录"
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["owner", "-created_at"],
                name="idx_ocr_owner_created",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"NoteOCRRecord#{self.pk}"
            f"(note={self.note_id}, engine={self.engine}, upgraded={self.upgraded_to_vision})"
        )
