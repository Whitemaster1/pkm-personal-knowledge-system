"""AI 引擎模块序列化器（含 OpenAPI Schema 类型注解与严格输入校验）。"""

from __future__ import annotations

from typing import ClassVar

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.ai.models import AIQueryLog

_MAX_SQLITE_INT64 = 9_223_372_036_854_775_807


class StrictIntField(serializers.IntegerField):
    """严格整数字段，拒绝 bool / float / 非数字类型。"""

    def to_internal_value(self, data):
        if isinstance(data, (bool, float)):
            self.fail("invalid")
        if isinstance(data, str):
            text = data.strip()
            if not text or not text.isascii():
                self.fail("invalid")
            digits = text[1:] if text[0] in "+-" else text
            if not digits or not digits.isdigit():
                self.fail("invalid")
        elif not isinstance(data, int):
            self.fail("invalid")
        return super().to_internal_value(data)


@extend_schema_field(OpenApiTypes.STR)
class FlexibleCategoryField(serializers.Field):
    """兼容分类正整数 ID 与 unclassified/null/0 字符串的灵活字段。"""

    default_error_messages: ClassVar[dict[str, str]] = {
        "invalid": "category 参数必须为正整数或 unclassified/null/0",
    }

    def to_internal_value(self, data):
        if data is None:
            return None
        if isinstance(data, bool):
            self.fail("invalid")
        if isinstance(data, int):
            if data < 0 or data > _MAX_SQLITE_INT64:
                self.fail("invalid")
            return data
        if isinstance(data, str):
            return data.strip()
        self.fail("invalid")

    def to_representation(self, value):
        return value


class AIErrorSerializer(serializers.Serializer):
    """AI 接口统一错误响应结构。"""

    detail = serializers.CharField()
    code = serializers.CharField()


class AIStatusIndexStatsSerializer(serializers.Serializer):
    """当前用户活跃笔记索引状态统计。"""

    total = serializers.IntegerField()
    completed = serializers.IntegerField()
    pending = serializers.IntegerField()
    processing = serializers.IntegerField()
    failed = serializers.IntegerField()


class AIStatusResponseSerializer(serializers.Serializer):
    """GET /api/ai/status/ 响应结构。"""

    configured = serializers.BooleanField()
    llm_model = serializers.CharField(allow_blank=True)
    embedding_model = serializers.CharField(allow_blank=True)
    base_url_configured = serializers.BooleanField()
    message = serializers.CharField()
    index_stats = AIStatusIndexStatsSerializer()


class NoteReindexResponseSerializer(serializers.Serializer):
    """POST /api/notes/{id}/reindex/ 响应结构。"""

    note_id = serializers.IntegerField()
    index_status = serializers.CharField()
    index_error = serializers.CharField(allow_blank=True)


class AIAskHistoryItemSerializer(serializers.Serializer):
    """多轮问答单条历史消息。"""

    role = serializers.ChoiceField(choices=("user", "assistant"))
    content = serializers.CharField(allow_blank=False, trim_whitespace=True)

    def validate_content(self, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise serializers.ValidationError("历史消息内容不能为空")
        return text


class AIAskRequestSerializer(serializers.Serializer):
    """POST /api/ai/ask/ 请求体校验。"""

    question = serializers.CharField(
        allow_blank=False,
        trim_whitespace=True,
        max_length=2000,
    )
    history = serializers.ListField(
        child=AIAskHistoryItemSerializer(),
        required=False,
        default=list,
    )
    category = FlexibleCategoryField(required=False, allow_null=True, default=None)
    include_children = serializers.BooleanField(required=False, default=False)
    tags = serializers.ListField(
        child=StrictIntField(min_value=1, max_value=_MAX_SQLITE_INT64),
        required=False,
        default=list,
    )
    top_k = StrictIntField(min_value=1, max_value=20, required=False, default=5)
    stream = serializers.BooleanField(required=False, default=True)

    def validate_question(self, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise serializers.ValidationError("question 不能为空")
        return text


class AITraceChunkSerializer(serializers.Serializer):
    """检索过程命中分块明细。"""

    citation_index = serializers.IntegerField()
    note_id = serializers.IntegerField()
    note_title = serializers.CharField()
    section_path = serializers.CharField(allow_blank=True)
    snippet = serializers.CharField()
    vector_rank = serializers.IntegerField(allow_null=True)
    bm25_rank = serializers.IntegerField(allow_null=True)
    rrf_score = serializers.FloatField()


class AITraceScopeSerializer(serializers.Serializer):
    """检索范围回显结构。"""

    category = FlexibleCategoryField(allow_null=True)
    include_children = serializers.BooleanField()
    tags = serializers.ListField(child=serializers.IntegerField())
    top_k = serializers.IntegerField()


class AITraceSerializer(serializers.Serializer):
    """RAG 检索过程面板数据。"""

    retrieval_ms = serializers.IntegerField()
    scope = AITraceScopeSerializer()
    chunks = AITraceChunkSerializer(many=True)


class AICitationSerializer(serializers.Serializer):
    """RAG 答案引用条目。"""

    index = serializers.IntegerField()
    note_id = serializers.IntegerField()
    note_title = serializers.CharField()
    section_path = serializers.CharField(allow_blank=True)


class AIAskResponseSerializer(serializers.Serializer):
    """POST /api/ai/ask/ 非流式响应结构。"""

    log_id = serializers.IntegerField()
    answer = serializers.CharField(allow_blank=True)
    citations = AICitationSerializer(many=True)
    trace = AITraceSerializer()
    latency_ms = serializers.IntegerField()
    model_name = serializers.CharField(allow_blank=True)


class AIQueryLogSerializer(serializers.ModelSerializer):
    """GET /api/ai/logs/ 列表项序列化器。"""

    class Meta:
        model = AIQueryLog
        fields = (
            "id",
            "question",
            "answer",
            "scope_json",
            "retrieved_chunks",
            "citations",
            "model_name",
            "latency_ms",
            "retrieval_ms",
            "feedback",
            "created_at",
        )
        read_only_fields = fields


class AILogFeedbackRequestSerializer(serializers.Serializer):
    """POST /api/ai/logs/{id}/feedback/ 请求体校验（严格拒绝 bool）。"""

    feedback = StrictIntField()

    def validate_feedback(self, value: int) -> int:
        if value not in (-1, 0, 1):
            raise serializers.ValidationError("feedback 必须为 -1、0 或 1")
        return value


class AILogFeedbackResponseSerializer(serializers.Serializer):
    """POST /api/ai/logs/{id}/feedback/ 响应结构。"""

    id = serializers.IntegerField()
    feedback = serializers.IntegerField()
