"""公开分享管理、匿名访问、MD/ZIP 导出与批量导入视图。"""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.views import OwnerScopedViewSet
from apps.sharing.models import NoteShare
from apps.sharing.serializers import (
    NoteImportRequestSerializer,
    NoteImportResponseSerializer,
    NoteShareSerializer,
    NoteShareUpsertSerializer,
    PublicShareContentSerializer,
    PublicShareErrorSerializer,
    PublicShareGateSerializer,
    PublicSharePasswordSerializer,
)
from apps.sharing.services.export import (
    build_content_disposition,
    export_notes_zip,
    export_single_note_markdown,
)
from apps.sharing.services.importer import import_notes_batch
from apps.sharing.services.share import (
    UNSET,
    access_public_share,
    parse_int64_pk,
    update_note_share,
    upsert_note_share,
)


class NoteShareUpsertView(GenericAPIView):
    """为指定活跃笔记创建或更新公开分享配置。"""

    serializer_class = NoteShareUpsertSerializer
    pagination_class = None
    filter_backends = ()

    def get_queryset(self):
        return NoteShare.objects.none()

    @extend_schema(
        summary="创建或更新笔记公开分享",
        request=NoteShareUpsertSerializer,
        responses={200: NoteShareSerializer, 201: NoteShareSerializer},
        tags=["分享与导出"],
    )
    def post(self, request, id: int):
        """创建或复用更新指定笔记的公开分享配置（仅限本人未软删除笔记）。"""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        share, created = upsert_note_share(
            request.user,
            id,
            is_active=data.get("is_active", UNSET),
            expires_at=data.get("expires_at", UNSET),
            password=data.get("password", UNSET),
        )
        out = NoteShareSerializer(share, context=self.get_serializer_context())
        return Response(
            out.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


@extend_schema_view(
    list=extend_schema(summary="获取公开分享列表", tags=["分享与导出"]),
    retrieve=extend_schema(summary="获取单条公开分享详情", tags=["分享与导出"]),
    partial_update=extend_schema(
        summary="更新公开分享配置",
        request=NoteShareUpsertSerializer,
        responses={200: NoteShareSerializer},
        tags=["分享与导出"],
    ),
    destroy=extend_schema(summary="撤销并删除公开分享", tags=["分享与导出"]),
)
class NoteShareViewSet(OwnerScopedViewSet):
    """公开分享管理视图集（不分页，禁止 POST，仅允许列表/详情/局部更新/删除）。"""

    queryset = NoteShare.objects.all()
    serializer_class = NoteShareSerializer
    pagination_class = None
    filter_backends = ()
    http_method_names = ("get", "patch", "delete", "head", "options")

    def get_queryset(self):
        """防御匿名与 Schema 生成请求，过滤本人未软删除笔记并按创建时间倒序。"""
        if (
            getattr(self, "swagger_fake_view", False)
            or not self.request.user.is_authenticated
        ):
            return self.queryset.none()
        return (
            super()
            .get_queryset()
            .filter(note__is_deleted=False)
            .select_related("note")
            .order_by("-created_at", "-id")
        )

    def get_object(self):
        """校验 64 位正整数 pk 后按属主与活跃笔记范围获取分享记录。"""
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        parse_int64_pk(self.kwargs.get(lookup_url_kwarg))
        return super().get_object()

    def partial_update(self, request, *args, **kwargs):
        """局部更新单条分享的启停、过期时间或密码（保留三态密码语义）。"""
        instance = self.get_object()
        in_serializer = NoteShareUpsertSerializer(data=request.data, partial=True)
        in_serializer.is_valid(raise_exception=True)
        data = in_serializer.validated_data

        updated = update_note_share(
            instance,
            is_active=data.get("is_active", UNSET),
            expires_at=data.get("expires_at", UNSET),
            password=data.get("password", UNSET),
        )
        out_serializer = NoteShareSerializer(
            updated,
            context=self.get_serializer_context(),
        )
        return Response(out_serializer.data, status=status.HTTP_200_OK)


class PublicShareAccessView(APIView):
    """匿名公开分享访问接口（免疫失效 JWT 头）。"""

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def finalize_response(self, request, response, *args, **kwargs):
        """统一为公开分享响应（含 200/400/403/404/410 及 OPTIONS）附加禁止缓存头。"""
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    @extend_schema(
        summary="匿名获取公开分享内容",
        responses={
            200: PublicShareContentSerializer,
            410: PublicShareErrorSerializer,
        },
        tags=["分享与导出"],
    )
    def get(self, request, token: str):
        """匿名获取分享元信息或正文；设有密码时不泄露正文且不增加浏览数。"""
        status_code, payload = access_public_share(token, is_post=False)
        if status_code == 200:
            serializer_cls = (
                PublicShareGateSerializer
                if payload.get("requires_password")
                else PublicShareContentSerializer
            )
            serializer = serializer_cls(payload)
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(payload, status=status_code)

    @extend_schema(
        summary="校验密码并获取公开分享内容",
        request=PublicSharePasswordSerializer,
        responses={
            200: PublicShareContentSerializer,
            403: PublicShareErrorSerializer,
            410: PublicShareErrorSerializer,
        },
        tags=["分享与导出"],
    )
    def post(self, request, token: str):
        """提交访问密码校验并获取安全渲染后的公开分享内容。"""
        in_serializer = PublicSharePasswordSerializer(data=request.data)
        in_serializer.is_valid(raise_exception=True)
        raw_password = in_serializer.validated_data.get("password")

        status_code, payload = access_public_share(
            token,
            is_post=True,
            password=raw_password,
        )
        if status_code == 200:
            serializer = PublicShareContentSerializer(payload)
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(payload, status=status_code)


class NoteExportMarkdownView(APIView):
    """导出单篇笔记为带 YAML Frontmatter 的 UTF-8 Markdown 文件。"""

    @extend_schema(
        summary="导出单篇 Markdown 笔记",
        responses={200: OpenApiTypes.BINARY},
        tags=["分享与导出"],
    )
    def get(self, request, id: int):
        """导出当前用户指定未软删除笔记为 .md 附件。"""
        content_bytes, filename = export_single_note_markdown(request.user, id)
        response = HttpResponse(
            content_bytes,
            content_type="text/markdown; charset=utf-8",
        )
        response["Content-Disposition"] = build_content_disposition(
            filename,
            fallback_stem="note",
        )
        return response


class NoteExportZipView(APIView):
    """按分类树目录结构导出全部或指定范围笔记为 ZIP 压缩包。"""

    @extend_schema(
        summary="按分类树导出 ZIP 压缩包",
        parameters=[
            OpenApiParameter(
                name="category",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="可选分类 ID 或 unclassified/null/0",
            ),
            OpenApiParameter(
                name="include_children",
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                required=False,
                description="指定分类时是否包含子孙分类（默认 false）",
            ),
        ],
        responses={200: OpenApiTypes.BINARY},
        tags=["分享与导出"],
    )
    def get(self, request):
        """打包当前用户活跃笔记为按分类目录组织的 ZIP 文件。"""
        zip_bytes, filename = export_notes_zip(
            request.user,
            category_raw=request.query_params.get("category"),
            include_children_raw=request.query_params.get("include_children"),
        )
        response = HttpResponse(zip_bytes, content_type="application/zip")
        response["Content-Disposition"] = build_content_disposition(
            filename,
            fallback_stem="pkm-export",
        )
        return response


class NoteImportView(APIView):
    """批量导入 .md / .zip / .pdf 笔记并自动建立双链与图谱。"""

    parser_classes = (MultiPartParser, FormParser)

    @extend_schema(
        summary="批量导入 Markdown / ZIP / PDF 笔记",
        request={"multipart/form-data": NoteImportRequestSerializer},
        responses={
            200: NoteImportResponseSerializer,
            201: NoteImportResponseSerializer,
        },
        tags=["分享与导出"],
    )
    def post(self, request):
        """接收 files/file 多文件上传及可选目标分类，事务内完成安全导入与双链联动。"""
        uploaded_files = list(request.FILES.getlist("files")) + list(
            request.FILES.getlist("file")
        )
        status_code, payload = import_notes_batch(
            request.user,
            uploaded_files=uploaded_files,
            raw_category=request.data.get("category"),
        )
        out_serializer = NoteImportResponseSerializer(payload)
        return Response(out_serializer.data, status=status_code)
