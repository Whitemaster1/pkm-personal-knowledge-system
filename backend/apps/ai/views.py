"""AI 引擎模块 API 视图：配置状态、单篇重建索引、混合检索 RAG 与日志反馈。"""

from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.http import Http404, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, renderers, status
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import APIView

from apps.ai.models import AIQueryLog
from apps.ai.serializers import (
    AIAskRequestSerializer,
    AIAskResponseSerializer,
    AIErrorSerializer,
    AILogFeedbackRequestSerializer,
    AILogFeedbackResponseSerializer,
    AIQueryLogSerializer,
    AIStatusResponseSerializer,
    NoteReindexResponseSerializer,
)
from apps.ai.services.client import AIUpstreamError, get_ai_settings, is_ai_configured
from apps.ai.services.indexer import index_note
from apps.ai.services.rag import (
    RagScope,
    resolve_scoped_notes,
    run_rag_answer,
    stream_rag_answer,
)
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


class AIStatusView(APIView):
    """获取当前用户 AI 配置可用性与活跃笔记向量索引统计（无 Key 永返 200）。"""

    serializer_class = AIStatusResponseSerializer

    @extend_schema(
        summary="获取 AI 服务配置与索引统计",
        responses={200: AIStatusResponseSerializer},
        tags=["AI 引擎"],
    )
    def get(self, request):
        cfg = get_ai_settings()
        configured = is_ai_configured()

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

        if not is_ai_configured():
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
        if not is_ai_configured():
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
