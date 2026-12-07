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
