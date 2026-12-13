"""AI 引擎模块序列化器（含 OpenAPI Schema 类型注解与严格输入校验）。"""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from typing import ClassVar
from urllib.parse import urlparse

import httpx
import idna
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.ai.models import AIQueryLog
from apps.ai.services.ocr import ValidatedOCRImage, validate_and_read_ocr_image
from apps.notes.models import Category
from apps.notes.serializers import NoteDetailSerializer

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
    """兼容分类正整数 ID 与 unclassified/null/0 字符串的灵活字段（用于 M7 ask 接口；from-image 由 validate_category 进一步收紧）。"""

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
    source = serializers.ChoiceField(choices=("user", "server", "none"))
    has_user_api_key = serializers.BooleanField()
    index_stats = AIStatusIndexStatsSerializer()


def _contains_forbidden_control_or_format_char(text: str) -> bool:
    """检测 ASCII 控制字符及 Unicode Cc/Cf/Zl/Zp 格式与分隔控制字符。"""
    return any(
        ord(ch) < 0x20
        or ord(ch) == 0x7F
        or unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"}
        for ch in text
    )


_IPV6_ZONE_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def validate_ai_base_url(value: str | None) -> str:
    """校验个人 AI Base URL：留空允许，非空时严格对齐 httpx.URL、idna 与 authority 规范。"""
    if value is None:
        return ""
    raw = str(value)
    if _contains_forbidden_control_or_format_char(raw):
        raise serializers.ValidationError("Base URL 不能包含空白、控制字符或不可见格式字符")
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if any(ch.isspace() for ch in cleaned):
        raise serializers.ValidationError("Base URL 不能包含空白、控制字符或不可见格式字符")

    try:
        parsed = urlparse(cleaned)
    except ValueError as exc:
        raise serializers.ValidationError(
            "Base URL 格式或端口不合法，请输入有效的 http:// 或 https:// 地址"
        ) from exc

    scheme = parsed.scheme.lower()
    netloc = parsed.netloc
    if scheme not in {"http", "https"} or not netloc:
        raise serializers.ValidationError("Base URL 必须是合法的 http:// 或 https:// 地址")

    if parsed.username is not None or parsed.password is not None or "@" in netloc:
        raise serializers.ValidationError("Base URL 不能包含用户名或密码凭证")
    if "\\" in netloc:
        raise serializers.ValidationError("Base URL 主机名包含非法字符")

    is_ipv6_literal = False
    if netloc.startswith("["):
        close_idx = netloc.find("]")
        if close_idx <= 1:
            raise serializers.ValidationError("Base URL IPv6 主机名格式不合法")
        host_token = netloc[1:close_idx]
        rest = netloc[close_idx + 1 :]
        if rest:
            if not rest.startswith(":"):
                raise serializers.ValidationError("Base URL 主机名格式不合法")
            port_str = rest[1:]
            if not (port_str.isascii() and port_str.isdigit()) or not (
                1 <= int(port_str) <= 65535
            ):
                raise serializers.ValidationError(
                    "Base URL 格式或端口不合法，请输入有效的 http:// 或 https:// 地址"
                )
        if "%" in host_token:
            _, _, zone = host_token.partition("%")
            if not zone or not _IPV6_ZONE_RE.fullmatch(zone):
                raise serializers.ValidationError("Base URL IPv6 区域标识不合法")
        try:
            ipaddress.IPv6Address(host_token)
        except ipaddress.AddressValueError as exc:
            raise serializers.ValidationError("Base URL IPv6 主机名不合法") from exc
        is_ipv6_literal = True
    else:
        if "[" in netloc or "]" in netloc or "%" in netloc:
            raise serializers.ValidationError("Base URL 主机名包含非法字符")
        if ":" in netloc:
            host_token, _, port_str = netloc.partition(":")
            if (
                ":" in port_str
                or not (port_str.isascii() and port_str.isdigit())
                or not (1 <= int(port_str) <= 65535)
            ):
                raise serializers.ValidationError(
                    "Base URL 格式或端口不合法，请输入有效的 http:// 或 https:// 地址"
                )
        else:
            host_token = netloc

    if not host_token:
        raise serializers.ValidationError("Base URL 必须是合法的 http:// 或 https:// 地址")

    if not is_ipv6_literal:
        is_ipv4 = False
        try:
            ipaddress.IPv4Address(host_token)
            is_ipv4 = True
        except ipaddress.AddressValueError:
            pass

        if not is_ipv4:
            labels = host_token.split(".")
            if any(
                not label or label.startswith("-") or label.endswith("-") for label in labels
            ):
                raise serializers.ValidationError("Base URL 主机名格式不合法")
            try:
                idna.encode(host_token.lower(), uts46=False)
            except (idna.IDNAError, UnicodeError) as exc:
                raise serializers.ValidationError("Base URL 主机名不符合域名或 IDNA 规范") from exc

    try:
        hx_url = httpx.URL(cleaned)
        hx_scheme = hx_url.scheme.lower()
        hx_host = hx_url.host
        hx_userinfo = hx_url.userinfo
        hx_port = hx_url.port
    except (httpx.InvalidURL, idna.IDNAError, ValueError) as exc:
        raise serializers.ValidationError(
            "Base URL 格式或端口不合法，请输入有效的 http:// 或 https:// 地址"
        ) from exc

    if hx_scheme not in {"http", "https"} or hx_scheme != scheme or not hx_host or hx_userinfo:
        raise serializers.ValidationError("Base URL 必须是合法且无凭证的 http:// 或 https:// 地址")
    if hx_port is not None and not (1 <= hx_port <= 65535):
        raise serializers.ValidationError(
            "Base URL 格式或端口不合法，请输入有效的 http:// 或 https:// 地址"
        )
    return cleaned


def validate_ai_api_key(value: str | None) -> str:
    """校验 API Key：仅去除首尾空白（纯空白保留原密钥），非空时禁止换行与控制/不可见格式字符。"""
    cleaned = "" if value is None else str(value).strip()
    if not cleaned:
        return ""
    if _contains_forbidden_control_or_format_char(cleaned):
        raise serializers.ValidationError("API Key 不能包含换行、控制字符或不可见格式字符")
    return cleaned


def validate_ai_model_name(value: str | None) -> str:
    """校验模型名称：禁止控制字符与不可见格式字符，兼容空串/None 与前后普通空格。"""
    if value is None:
        return ""
    raw = str(value)
    if _contains_forbidden_control_or_format_char(raw):
        raise serializers.ValidationError("模型名称不能包含控制字符或不可见格式字符")
    return raw.strip()


class AIConfigResponseSerializer(serializers.Serializer):
    """GET / PUT /api/ai/config/ 脱敏响应结构（永不返回明文或密文 API Key）。"""

    has_user_api_key = serializers.BooleanField()
    api_key_masked = serializers.CharField(allow_blank=True)
    base_url = serializers.CharField(allow_blank=True)
    llm_model = serializers.CharField(allow_blank=True)
    embedding_model = serializers.CharField(allow_blank=True)
    vision_model = serializers.CharField(allow_blank=True)
    server_configured = serializers.BooleanField()
    effective_configured = serializers.BooleanField()
    source = serializers.ChoiceField(choices=("user", "server", "none"))
    effective_llm_model = serializers.CharField(allow_blank=True)
    effective_embedding_model = serializers.CharField(allow_blank=True)
    effective_vision_model = serializers.CharField(allow_blank=True)


class AIConfigUpdateSerializer(serializers.Serializer):
    """PUT /api/ai/config/ 请求体校验。"""

    api_key = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=500,
        trim_whitespace=False,
        write_only=True,
    )
    clear_api_key = serializers.BooleanField(required=False, default=False)
    base_url = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=300,
        trim_whitespace=False,
    )
    llm_model = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=128,
        trim_whitespace=False,
    )
    embedding_model = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=128,
        trim_whitespace=False,
    )
    vision_model = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=128,
        trim_whitespace=False,
    )

    def validate_api_key(self, value: str | None) -> str:
        return validate_ai_api_key(value)

    def validate_base_url(self, value: str | None) -> str:
        return validate_ai_base_url(value)

    def validate_llm_model(self, value: str | None) -> str:
        return validate_ai_model_name(value)

    def validate_embedding_model(self, value: str | None) -> str:
        return validate_ai_model_name(value)

    def validate_vision_model(self, value: str | None) -> str:
        return validate_ai_model_name(value)


class AIConfigTestRequestSerializer(serializers.Serializer):
    """POST /api/ai/config/test/ 请求体校验（不设 default 以便区分未传与显式空串）。"""

    api_key = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=500,
        trim_whitespace=False,
        write_only=True,
    )
    clear_api_key = serializers.BooleanField(required=False, default=False)
    base_url = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=300,
        trim_whitespace=False,
    )
    llm_model = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=128,
        trim_whitespace=False,
    )

    def validate_api_key(self, value: str | None) -> str:
        return validate_ai_api_key(value)

    def validate_base_url(self, value: str | None) -> str:
        return validate_ai_base_url(value)

    def validate_llm_model(self, value: str | None) -> str:
        return validate_ai_model_name(value)


class AIConfigTestResponseSerializer(serializers.Serializer):
    """POST /api/ai/config/test/ 响应结构。"""

    ok = serializers.BooleanField()
    model = serializers.CharField(allow_blank=True)
    latency_ms = serializers.IntegerField()
    detail = serializers.CharField()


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


@extend_schema_field(OpenApiTypes.BOOL)
class FlexibleBooleanField(serializers.Field):
    """兼容 multipart/form-data 中空串或 null（视为 False）及常见布尔文本的字段。"""

    default_error_messages: ClassVar[dict[str, str]] = {
        "invalid": "必须是有效的布尔值",
    }
    _TRUE_VALUES: ClassVar[frozenset[str]] = frozenset({"true", "1", "yes", "on"})
    _FALSE_VALUES: ClassVar[frozenset[str]] = frozenset({"false", "0", "no", "off", ""})

    def to_internal_value(self, data):
        if data is None:
            return False
        if isinstance(data, bool):
            return data
        if isinstance(data, str):
            normalized = data.strip().lower()
            if normalized in self._TRUE_VALUES:
                return True
            if normalized in self._FALSE_VALUES:
                return False
            self.fail("invalid")
        self.fail("invalid")

    def to_representation(self, value):
        return bool(value)


class NoteTagSuggestionItemSerializer(serializers.Serializer):
    """单条标签建议结构。"""

    name = serializers.CharField()
    is_existing = serializers.BooleanField()
    tag_id = serializers.IntegerField(allow_null=True)
    color = serializers.CharField()


class NoteSuggestTagsRequestSerializer(serializers.Serializer):
    """POST /api/notes/{id}/suggest-tags/ 请求体。"""

    apply = serializers.BooleanField(required=False, default=False)
    selected_names = serializers.ListField(
        child=serializers.CharField(max_length=50, trim_whitespace=True, allow_blank=False),
        required=False,
        allow_null=True,
        default=None,
    )


class NoteSuggestTagsResponseSerializer(serializers.Serializer):
    """POST /api/notes/{id}/suggest-tags/ 响应体。"""

    note_id = serializers.IntegerField()
    applied = serializers.BooleanField()
    suggestions = NoteTagSuggestionItemSerializer(many=True)


class RelatedNotesQuerySerializer(serializers.Serializer):
    """GET /api/notes/{id}/related/ 查询参数。"""

    limit = StrictIntField(min_value=1, max_value=20, required=False, default=5)


class RelatedNoteItemSerializer(serializers.Serializer):
    """单条语义关联推荐笔记结构。"""

    note_id = serializers.IntegerField()
    title = serializers.CharField(allow_blank=True)
    score = serializers.FloatField()
    snippet = serializers.CharField(allow_blank=True)
    already_linked = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class RelatedNotesResponseSerializer(serializers.Serializer):
    """GET /api/notes/{id}/related/ 响应体。"""

    note_id = serializers.IntegerField()
    strategy = serializers.ChoiceField(choices=("hybrid", "bm25_fallback"))
    items = RelatedNoteItemSerializer(many=True)


class NoteFromImageRequestSerializer(serializers.Serializer):
    """POST /api/notes/from-image/ 多部分表单请求体。"""

    image = serializers.FileField(write_only=True)
    title = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=200,
    )
    category = FlexibleCategoryField(required=False, allow_null=True, default=None)
    prefer_vision = FlexibleBooleanField(required=False, default=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._validated_image: ValidatedOCRImage | None = None

    def get_validated_image(self) -> ValidatedOCRImage:
        if self._validated_image is None:
            raise AssertionError("需先完成序列化器校验后再获取图片元数据")
        return self._validated_image

    def validate_image(self, value):
        self._validated_image = validate_and_read_ocr_image(value)
        return value

    def validate_category(self, value):
        """from-image 仅接受有效本人正整数分类 ID 或空/null/none/unclassified；0 与非本人分类返 400。"""
        if value is None:
            return None
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("", "null", "none", "unclassified"):
                return None
            if not lowered.isascii() or not lowered.isdigit():
                raise serializers.ValidationError("无效的分类 ID")
            cat_id = int(lowered)
        elif isinstance(value, int):
            cat_id = value
        else:
            raise serializers.ValidationError("无效的分类 ID")

        if cat_id < 1 or cat_id > _MAX_SQLITE_INT64:
            raise serializers.ValidationError("无效的分类 ID")

        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            raise serializers.ValidationError("分类不存在或无权访问")

        cat = Category.objects.filter(pk=cat_id, owner=user).first()
        if cat is None:
            raise serializers.ValidationError("分类不存在或无权访问")
        return cat


class NoteFromImageOCRSerializer(serializers.Serializer):
    """POST /api/notes/from-image/ 响应中的 OCR 结果摘要。"""

    engine = serializers.ChoiceField(choices=("rapidocr", "vision_llm"))
    confidence = serializers.FloatField()
    upgraded_to_vision = serializers.BooleanField()
    upgrade_reason = serializers.CharField(allow_blank=True)
    attachment_id = serializers.IntegerField(allow_null=True)
    image_url = serializers.CharField(allow_blank=True)
    warning = serializers.CharField(allow_blank=True)


class NoteFromImageResponseSerializer(serializers.Serializer):
    """POST /api/notes/from-image/ 响应体。"""

    note = NoteDetailSerializer()
    ocr = NoteFromImageOCRSerializer()


class NoteOCRInfoDetailSerializer(serializers.Serializer):
    """ocr-info 与 reocr-vision 共用的 OCR 详情结构。"""

    engine = serializers.ChoiceField(choices=("rapidocr", "vision_llm"))
    confidence = serializers.FloatField()
    upgraded_to_vision = serializers.BooleanField()
    upgrade_reason = serializers.CharField(allow_blank=True)
    attachment_id = serializers.IntegerField(allow_null=True)
    image_url = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class NoteOCRInfoResponseSerializer(serializers.Serializer):
    """GET /api/notes/{id}/ocr-info/ 响应体。"""

    has_source_image = serializers.BooleanField()
    ocr = NoteOCRInfoDetailSerializer(allow_null=True)


class NoteReOCRResponseSerializer(serializers.Serializer):
    """POST /api/notes/{id}/reocr-vision/ 响应体。"""

    note = NoteDetailSerializer()
    ocr = NoteOCRInfoDetailSerializer()
