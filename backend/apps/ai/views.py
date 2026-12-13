"""AI 引擎模块 API 视图：配置状态、单篇重建索引、混合检索 RAG 与日志反馈。"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.http import Http404, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, renderers, status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import APIView

from apps.accounts.crypto import decrypt_secret, encrypt_secret, mask_secret
from apps.accounts.models import get_or_create_profile
from apps.ai.models import AIQueryLog
from apps.ai.serializers import (
    AIAskRequestSerializer,
    AIAskResponseSerializer,
    AIConfigResponseSerializer,
    AIConfigTestRequestSerializer,
    AIConfigTestResponseSerializer,
    AIConfigUpdateSerializer,
    AIErrorSerializer,
    AILogFeedbackRequestSerializer,
    AILogFeedbackResponseSerializer,
    AIQueryLogSerializer,
    AIStatusResponseSerializer,
    NoteFromImageRequestSerializer,
    NoteFromImageResponseSerializer,
    NoteOCRInfoResponseSerializer,
    NoteReindexResponseSerializer,
    NoteReOCRResponseSerializer,
    NoteSuggestTagsRequestSerializer,
    NoteSuggestTagsResponseSerializer,
    RelatedNotesQuerySerializer,
    RelatedNotesResponseSerializer,
)
from apps.ai.services.client import (
    AIConfigurationError,
    AIUpstreamError,
    get_ai_settings,
    is_ai_configured,
    test_ai_connection,
)
from apps.ai.services.indexer import index_note
from apps.ai.services.ocr import (
    OCRServiceUnavailableError,
    SourceImageMissingError,
    create_note_from_image,
    get_note_ocr_info,
    reocr_note_with_vision,
)
from apps.ai.services.rag import (
    RagScope,
    resolve_scoped_notes,
    run_rag_answer,
    stream_rag_answer,
)
from apps.ai.services.related import get_related_notes
from apps.ai.services.tagging import suggest_tags_for_note
from apps.ai.signals import dispatch_note_index
from apps.common.pagination import StandardPagination
from apps.notes.models import IndexStatus, Note

_MAX_SQLITE_INT64 = 9_223_372_036_854_775_807


def parse_int64_pk(raw_value: int | str | None) -> int:
    """校验并解析 64 位有符号正整数路径参数，非法或越界统一抛 Http404。"""
    if isinstance(raw_value, bool) or raw_value is None:
        raise Http404
    if isinstance(raw_value, str):
        text = raw_value.strip()
        if not text.isascii() or not text.isdigit() or len(text) > 20:
            raise Http404
        val = int(text)
    elif isinstance(raw_value, int):
        val = raw_value
    else:
        raise Http404

    if val < 1 or val > _MAX_SQLITE_INT64:
        raise Http404
    return val


def _not_configured_response() -> Response:
    return Response(
        {
            "detail": "AI 服务未配置，请先配置 LLM_API_KEY",
            "code": "ai_not_configured",
        },
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _build_ai_config_payload(user) -> dict[str, Any]:
    """构建当前登录用户的个人 AI 配置脱敏快照与有效配置（永不返回明文或密文密钥）。"""
    profile = get_or_create_profile(user)
    encrypted = str(profile.llm_api_key_encrypted or "").strip()
    raw_user_key = ""
    if encrypted:
        try:
            raw_user_key = decrypt_secret(encrypted).strip()
        except ValueError:
            raw_user_key = ""

    has_user_api_key = bool(raw_user_key)
    api_key_masked = mask_secret(raw_user_key) if has_user_api_key else ""
    cfg = get_ai_settings(user=user)
    server_configured = is_ai_configured(user=None)

    return {
        "has_user_api_key": has_user_api_key,
        "api_key_masked": api_key_masked,
        "base_url": str(profile.llm_base_url or "").strip(),
        "llm_model": str(profile.llm_model or "").strip(),
        "embedding_model": str(profile.embedding_model or "").strip(),
        "vision_model": str(profile.vision_model or "").strip(),
        "server_configured": server_configured,
        "effective_configured": bool(cfg.api_key),
        "source": cfg.source,
        "effective_llm_model": cfg.effective_llm_model,
        "effective_embedding_model": cfg.effective_embedding_model,
        "effective_vision_model": cfg.effective_vision_model,
    }


class AIConfigView(APIView):
    """读取与更新当前登录用户的个人 AI 密钥（加密存储）与模型偏好。"""

    serializer_class = AIConfigResponseSerializer

    @extend_schema(
        summary="获取当前用户 AI 配置",
        responses={200: AIConfigResponseSerializer},
        tags=["AI 引擎"],
    )
    def get(self, request):
        out = AIConfigResponseSerializer(_build_ai_config_payload(request.user))
        return Response(out.data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="更新当前用户 AI 配置",
        request=AIConfigUpdateSerializer,
        responses={200: AIConfigResponseSerializer},
        tags=["AI 引擎"],
    )
    def put(self, request):
        req_serializer = AIConfigUpdateSerializer(data=request.data)
        req_serializer.is_valid(raise_exception=True)
        data = req_serializer.validated_data

        profile = get_or_create_profile(request.user)
        update_fields: list[str] = []

        if data.get("clear_api_key"):
            if profile.llm_api_key_encrypted != "":
                profile.llm_api_key_encrypted = ""
                update_fields.append("llm_api_key_encrypted")
        elif data.get("api_key"):
            profile.llm_api_key_encrypted = encrypt_secret(data["api_key"])
            update_fields.append("llm_api_key_encrypted")

        for req_key, model_field in (
            ("base_url", "llm_base_url"),
            ("llm_model", "llm_model"),
            ("embedding_model", "embedding_model"),
            ("vision_model", "vision_model"),
        ):
            if req_key in data:
                new_val = data[req_key]
                if getattr(profile, model_field) != new_val:
                    setattr(profile, model_field, new_val)
                    update_fields.append(model_field)

        if update_fields:
            update_fields.append("updated_at")
            profile.save(update_fields=update_fields)

        out = AIConfigResponseSerializer(_build_ai_config_payload(request.user))
        return Response(out.data, status=status.HTTP_200_OK)


class AIConfigTestView(APIView):
    """不落库探测临时或已存 AI 对话模型连通性。"""

    serializer_class = AIConfigTestRequestSerializer

    @extend_schema(
        summary="测试 AI 对话模型连通性",
        request=AIConfigTestRequestSerializer,
        responses={200: AIConfigTestResponseSerializer},
        tags=["AI 引擎"],
    )
    def post(self, request):
        req_serializer = AIConfigTestRequestSerializer(data=request.data)
        req_serializer.is_valid(raise_exception=True)
        data = req_serializer.validated_data

        result = test_ai_connection(
            user=request.user,
            api_key=data.get("api_key"),
            base_url=data.get("base_url"),
            llm_model=data.get("llm_model"),
            clear_api_key=bool(data.get("clear_api_key", False)),
        )
        out = AIConfigTestResponseSerializer(result)
        return Response(out.data, status=status.HTTP_200_OK)


class AIStatusView(APIView):
    """获取当前用户 AI 配置可用性与活跃笔记向量索引统计（无 Key 永返 200）。"""

    serializer_class = AIStatusResponseSerializer

    @extend_schema(
        summary="获取 AI 服务配置与索引统计",
        responses={200: AIStatusResponseSerializer},
        tags=["AI 引擎"],
    )
    def get(self, request):
        cfg = get_ai_settings(user=request.user)
        configured = is_ai_configured(user=request.user)

        rows = (
            Note.objects.filter(owner=request.user, is_deleted=False)
            .values("index_status")
            .annotate(cnt=Count("id"))
        )
        counts = {
            IndexStatus.COMPLETED: 0,
            IndexStatus.PENDING: 0,
            IndexStatus.PROCESSING: 0,
            IndexStatus.FAILED: 0,
        }
        total = 0
        for row in rows:
            st = str(row["index_status"])
            cnt = int(row["cnt"])
            total += cnt
            if st in counts:
                counts[st] = cnt

        payload = {
            "configured": configured,
            "llm_model": cfg.effective_llm_model if configured else cfg.llm_model,
            "embedding_model": (
                cfg.effective_embedding_model if configured else cfg.embedding_model
            ),
            "base_url_configured": bool(cfg.base_url),
            "message": (
                "AI 服务已就绪"
                if configured
                else "未配置 LLM_API_KEY，当前处于无 AI 降级模式"
            ),
            "source": cfg.source,
            "has_user_api_key": cfg.has_user_api_key,
            "index_stats": {
                "total": total,
                "completed": counts[IndexStatus.COMPLETED],
                "pending": counts[IndexStatus.PENDING],
                "processing": counts[IndexStatus.PROCESSING],
                "failed": counts[IndexStatus.FAILED],
            },
        }
        out = AIStatusResponseSerializer(payload)
        return Response(out.data, status=status.HTTP_200_OK)


class AINoteReindexView(APIView):
    """手动触发单篇活跃笔记分块与 ChromaDB 向量重建。"""

    serializer_class = NoteReindexResponseSerializer

    @extend_schema(
        summary="手动重建单篇笔记向量索引",
        request=None,
        responses={
            200: NoteReindexResponseSerializer,
            202: NoteReindexResponseSerializer,
            503: AIErrorSerializer,
        },
        tags=["AI 引擎"],
    )
    def post(self, request, id: int):
        note_pk = parse_int64_pk(id)
        note = get_object_or_404(
            Note,
            pk=note_pk,
            owner=request.user,
            is_deleted=False,
        )

        if not is_ai_configured(user=request.user):
            return _not_configured_response()

        if getattr(settings, "AI_INDEX_SYNC", False):
            index_status, index_error = index_note(note.id)
            out = NoteReindexResponseSerializer(
                {
                    "note_id": note.id,
                    "index_status": index_status,
                    "index_error": index_error,
                }
            )
            return Response(out.data, status=status.HTTP_200_OK)

        Note.objects.filter(pk=note.id, is_deleted=False).update(
            index_status=IndexStatus.PENDING,
            index_error="",
        )
        transaction.on_commit(lambda nid=note.id: dispatch_note_index(nid))
        out = NoteReindexResponseSerializer(
            {
                "note_id": note.id,
                "index_status": IndexStatus.PENDING,
                "index_error": "",
            }
        )
        return Response(out.data, status=status.HTTP_202_ACCEPTED)


class ServerSentEventRenderer(renderers.JSONRenderer):
    """允许 DRF 内容协商接受 `Accept: text/event-stream`，并在错误响应时回退 JSON 渲染。"""

    media_type = "text/event-stream"
    format = "event-stream"


class AIAskView(APIView):
    """混合检索 RAG 智能问答接口（支持 SSE 流式与非流式 JSON）。"""

    serializer_class = AIAskRequestSerializer
    renderer_classes = (*api_settings.DEFAULT_RENDERER_CLASSES, ServerSentEventRenderer)

    @extend_schema(
        summary="混合检索 RAG 智能问答（支持 SSE 流式与非流式）",
        request=AIAskRequestSerializer,
        responses={
            200: AIAskResponseSerializer,
            502: AIErrorSerializer,
            503: AIErrorSerializer,
        },
        tags=["AI 引擎"],
    )
    def post(self, request):
        if not is_ai_configured(user=request.user):
            return _not_configured_response()

        req_serializer = AIAskRequestSerializer(data=request.data)
        req_serializer.is_valid(raise_exception=True)
        data = req_serializer.validated_data

        scoped_notes, scope_category = resolve_scoped_notes(
            request.user,
            category_raw=data.get("category"),
            include_children=data.get("include_children", False),
            tag_ids=data.get("tags", []),
        )
        scope = RagScope(
            category=scope_category,
            include_children=bool(data.get("include_children", False)),
            tags=list(dict.fromkeys(data.get("tags", []))),
            top_k=int(data.get("top_k", 5)),
        )

        question = data["question"]
        history = data.get("history", [])
        use_stream = bool(data.get("stream", True))

        if use_stream:
            response = StreamingHttpResponse(
                stream_rag_answer(
                    user=request.user,
                    question=question,
                    history=history,
                    scope=scope,
                    scoped_notes=scoped_notes,
                ),
                content_type="text/event-stream; charset=utf-8",
            )
            response["Cache-Control"] = "no-store"
            response["X-Accel-Buffering"] = "no"
            return response

        try:
            payload = run_rag_answer(
                user=request.user,
                question=question,
                history=history,
                scope=scope,
                scoped_notes=scoped_notes,
            )
        except AIUpstreamError as exc:
            return Response(
                {
                    "detail": str(exc) or "AI 模型服务调用失败，请稍后重试",
                    "code": "ai_upstream_error",
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        out = AIAskResponseSerializer(payload)
        return Response(out.data, status=status.HTTP_200_OK)


class AILogListView(generics.ListAPIView):
    """分页查询当前用户的 AI 问答历史日志（按 -created_at, -id 倒序）。"""

    serializer_class = AIQueryLogSerializer
    pagination_class = StandardPagination
    filter_backends = ()

    @extend_schema(
        summary="分页查询 AI 问答历史日志",
        responses={200: AIQueryLogSerializer(many=True)},
        tags=["AI 引擎"],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        if (
            getattr(self, "swagger_fake_view", False)
            or not self.request.user.is_authenticated
        ):
            return AIQueryLog.objects.none()
        return AIQueryLog.objects.filter(owner=self.request.user).order_by(
            "-created_at", "-id"
        )


class AILogFeedbackView(APIView):
    """提交单条 AI 问答日志赞/踩反馈（仅限本人日志）。"""

    serializer_class = AILogFeedbackRequestSerializer

    @extend_schema(
        summary="提交 AI 问答反馈（赞/踩/取消）",
        request=AILogFeedbackRequestSerializer,
        responses={200: AILogFeedbackResponseSerializer},
        tags=["AI 引擎"],
    )
    def post(self, request, id: int):
        log_pk = parse_int64_pk(id)
        log = get_object_or_404(AIQueryLog, pk=log_pk, owner=request.user)

        req_serializer = AILogFeedbackRequestSerializer(data=request.data)
        req_serializer.is_valid(raise_exception=True)

        log.feedback = req_serializer.validated_data["feedback"]
        log.save(update_fields=["feedback"])

        out = AILogFeedbackResponseSerializer(
            {"id": log.id, "feedback": log.feedback}
        )
        return Response(out.data, status=status.HTTP_200_OK)


class AINoteSuggestTagsView(APIView):
    """已有标签优先的笔记 AI 智能打标建议与应用接口。"""

    serializer_class = NoteSuggestTagsRequestSerializer

    @extend_schema(
        summary="AI 建议笔记标签（已有标签优先）",
        request=NoteSuggestTagsRequestSerializer,
        responses={
            200: NoteSuggestTagsResponseSerializer,
            502: AIErrorSerializer,
            503: AIErrorSerializer,
        },
        tags=["AI 引擎"],
    )
    def post(self, request, id: int):
        note_pk = parse_int64_pk(id)
        note = get_object_or_404(
            Note,
            pk=note_pk,
            owner=request.user,
            is_deleted=False,
        )

        if not is_ai_configured(user=request.user):
            return _not_configured_response()

        req_serializer = NoteSuggestTagsRequestSerializer(data=request.data)
        req_serializer.is_valid(raise_exception=True)
        data = req_serializer.validated_data

        try:
            payload = suggest_tags_for_note(
                note,
                user=request.user,
                apply=bool(data.get("apply", False)),
                selected_names=data.get("selected_names"),
            )
        except AIConfigurationError:
            return _not_configured_response()
        except AIUpstreamError as exc:
            return Response(
                {
                    "detail": str(exc) or "AI 标签推荐服务调用失败，请稍后重试",
                    "code": "ai_upstream_error",
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        out = NoteSuggestTagsResponseSerializer(payload)
        return Response(out.data, status=status.HTTP_200_OK)


class AINoteRelatedView(APIView):
    """语义关联推荐接口（向量 + BM25 混合排序，无 Key/未索引自动降级 BM25）。"""

    serializer_class = RelatedNotesResponseSerializer

    @extend_schema(
        summary="获取语义关联推荐笔记",
        parameters=[RelatedNotesQuerySerializer],
        responses={200: RelatedNotesResponseSerializer},
        tags=["AI 引擎"],
    )
    def get(self, request, id: int):
        note_pk = parse_int64_pk(id)
        note = get_object_or_404(
            Note,
            pk=note_pk,
            owner=request.user,
            is_deleted=False,
        )

        if (
            "limit" in request.query_params
            and not str(request.query_params.get("limit") or "").strip()
        ):
            raise ValidationError({"limit": ["limit 必须为 1 到 20 之间的整数"]})

        query_serializer = RelatedNotesQuerySerializer(data=request.query_params)
        query_serializer.is_valid(raise_exception=True)
        limit = int(query_serializer.validated_data["limit"])

        payload = get_related_notes(note, user=request.user, limit=limit)
        out = RelatedNotesResponseSerializer(payload)
        return Response(out.data, status=status.HTTP_200_OK)


class NoteFromImageView(APIView):
    """混合拍照识图创建笔记（RapidOCR 优先 + 自动/手动升级 Vision LLM）。"""

    parser_classes = (MultiPartParser, FormParser)
    serializer_class = NoteFromImageRequestSerializer

    @extend_schema(
        summary="拍照识图创建笔记",
        request={"multipart/form-data": NoteFromImageRequestSerializer},
        responses={
            201: NoteFromImageResponseSerializer,
            400: AIErrorSerializer,
            502: AIErrorSerializer,
            503: AIErrorSerializer,
        },
        tags=["AI 引擎"],
    )
    def post(self, request):
        req_serializer = NoteFromImageRequestSerializer(
            data=request.data,
            context={"request": request},
        )
        req_serializer.is_valid(raise_exception=True)
        data = req_serializer.validated_data

        try:
            note, ocr_payload = create_note_from_image(
                user=request.user,
                uploaded_file=data["image"],
                validated_image=req_serializer.get_validated_image(),
                title=data.get("title", ""),
                category=data.get("category"),
                prefer_vision=bool(data.get("prefer_vision", False)),
            )
        except (AIConfigurationError, OCRServiceUnavailableError) as exc:
            return Response(
                {
                    "detail": str(exc) or "AI 服务未配置，请先配置 LLM_API_KEY",
                    "code": "ai_not_configured",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except AIUpstreamError as exc:
            return Response(
                {
                    "detail": str(exc) or "视觉模型识图服务调用失败，请稍后重试",
                    "code": "ai_upstream_error",
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        out = NoteFromImageResponseSerializer(
            {"note": note, "ocr": ocr_payload},
            context={"request": request},
        )
        return Response(out.data, status=status.HTTP_201_CREATED)


class NoteOCRInfoView(APIView):
    """获取笔记关联原图与 OCR 识别元数据。"""

    serializer_class = NoteOCRInfoResponseSerializer

    @extend_schema(
        summary="获取笔记关联原图与 OCR 信息",
        responses={200: NoteOCRInfoResponseSerializer},
        tags=["AI 引擎"],
    )
    def get(self, request, id: int):
        note_pk = parse_int64_pk(id)
        note = get_object_or_404(
            Note,
            pk=note_pk,
            owner=request.user,
            is_deleted=False,
        )
        payload = get_note_ocr_info(note, user=request.user)
        out = NoteOCRInfoResponseSerializer(payload)
        return Response(out.data, status=status.HTTP_200_OK)


class NoteReOCRView(APIView):
    """使用 AI 视觉模型高精度重识笔记关联原图（生成版本快照并重建双链）。"""

    serializer_class = NoteReOCRResponseSerializer

    @extend_schema(
        summary="使用 AI 视觉模型高精度重识原图",
        request=None,
        responses={
            200: NoteReOCRResponseSerializer,
            400: AIErrorSerializer,
            502: AIErrorSerializer,
            503: AIErrorSerializer,
        },
        tags=["AI 引擎"],
    )
    def post(self, request, id: int):
        note_pk = parse_int64_pk(id)
        note = get_object_or_404(
            Note,
            pk=note_pk,
            owner=request.user,
            is_deleted=False,
        )

        try:
            fresh_note, ocr_payload = reocr_note_with_vision(note, user=request.user)
        except SourceImageMissingError as exc:
            return Response(
                {
                    "detail": str(exc) or "当前笔记缺少可重识的原图",
                    "code": "source_image_missing",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except AIConfigurationError:
            return _not_configured_response()
        except AIUpstreamError as exc:
            return Response(
                {
                    "detail": str(exc) or "视觉模型重识失败，请稍后重试",
                    "code": "ai_upstream_error",
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        out = NoteReOCRResponseSerializer(
            {"note": fresh_note, "ocr": ocr_payload},
            context={"request": request},
        )
        return Response(out.data, status=status.HTTP_200_OK)
