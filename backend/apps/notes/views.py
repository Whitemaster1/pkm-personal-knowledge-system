"""笔记、分类与标签 REST API 视图集。"""

from datetime import UTC

from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView, get_object_or_404
from rest_framework.response import Response

from apps.common.pagination import StandardPagination
from apps.common.views import OwnerScopedViewSet
from apps.notes.filters import CategoryFilter, NoteFilter, TagFilter
from apps.notes.models import Category, Note, NoteVersion, Tag
from apps.notes.serializers import (
    CategorySerializer,
    CategoryTreeNodeSerializer,
    NoteBacklinksResponseSerializer,
    NoteDetailSerializer,
    NoteFavoriteResponseSerializer,
    NoteFavoriteSerializer,
    NoteGraphResponseSerializer,
    NoteListSerializer,
    NoteSearchResultSerializer,
    NoteTitleItemSerializer,
    NoteVersionDetailSerializer,
    NoteVersionListItemSerializer,
    TagSerializer,
    TrashEmptyResponseSerializer,
    TrashNoteSerializer,
)
from apps.notes.services.graph import get_knowledge_graph, get_note_backlinks
from apps.notes.services.links import unbind_target_links
from apps.notes.services.search import build_search_results, search_notes_queryset
from apps.notes.services.trash import (
    empty_user_trash,
    permanently_delete_trashed_note,
    restore_trashed_note,
)
from apps.notes.services.versions import build_version_diff, restore_note_version


class CategoryViewSet(OwnerScopedViewSet):
    """笔记分类视图集：不分页，支持树接口与安全删除策略。"""

    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    pagination_class = None
    filterset_class = CategoryFilter
    ordering_fields = ("order", "id", "name", "created_at", "updated_at")
    ordering = ("order", "id")

    def get_queryset(self):
        """防御匿名/Schema 生成请求，并仅返回当前用户的分类。"""
        if (
            getattr(self, "swagger_fake_view", False)
            or not self.request.user.is_authenticated
        ):
            return self.queryset.none()
        return super().get_queryset()

    def update(self, request, *args, **kwargs):
        """在事务内锁定当前用户分类集合后执行更新，防止并发修改 parent 成环。"""
        partial = kwargs.pop("partial", False)
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        lookup_pk = self.kwargs[lookup_url_kwarg]

        with transaction.atomic():
            # 锁定该用户的分类树关系，消除并发移动父节点导致的 TOCTOU 成环
            list(
                Category.objects.select_for_update()
                .filter(owner=request.user)
                .values_list("id", "parent_id")
            )
            instance = get_object_or_404(
                Category.objects.select_for_update(),
                pk=lookup_pk,
                owner=request.user,
            )
            self.check_object_permissions(request, instance)
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            self.perform_update(serializer)

        return Response(serializer.data)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="strategy",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="删除策略：省略表示包含子分类时阻断；传入 promote 表示将直接子分类上移至当前父级",
            )
        ]
    )
    def destroy(self, request, *args, **kwargs):
        """删除分类；支持默认子分类阻断与 ?strategy=promote 上移（含同级重名碰撞拦截）。"""
        strategy = (request.query_params.get("strategy") or "").strip()
        if strategy not in ("", "promote"):
            raise ValidationError({"detail": "不支持的删除策略，仅支持 promote"})

        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        lookup_pk = self.kwargs[lookup_url_kwarg]

        with transaction.atomic():
            list(
                Category.objects.select_for_update()
                .filter(owner=request.user)
                .values_list("id", flat=True)
            )
            instance = get_object_or_404(
                Category,
                pk=lookup_pk,
                owner=request.user,
            )
            self.check_object_permissions(request, instance)

            children = list(
                Category.objects.filter(owner=request.user, parent=instance)
            )
            if children:
                if strategy != "promote":
                    raise ValidationError(
                        {"detail": "该分类下包含子分类，请先删除或移出子分类"}
                    )

                sibling_names = {
                    name.casefold()
                    for name in Category.objects.filter(
                        owner=request.user,
                        parent=instance.parent,
                    )
                    .exclude(pk=instance.pk)
                    .values_list("name", flat=True)
                }
                child_names = {child.name.casefold() for child in children}
                if sibling_names & child_names:
                    raise ValidationError(
                        {"detail": "上级目录已存在同名分类，无法直接上移子分类"}
                    )

                Category.objects.filter(
                    owner=request.user,
                    parent=instance,
                ).update(parent=instance.parent)

            instance.delete()

        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        summary="获取分类树",
        responses={200: CategoryTreeNodeSerializer(many=True)},
    )
    @action(detail=False, methods=["get"], url_path="tree")
    def tree(self, request):
        """单次 SQL 查询聚合分类与笔记数后，在内存 O(N) 组装树形结构。"""
        rows = list(
            Category.objects.filter(owner=request.user)
            .annotate(
                note_count=Count(
                    "notes",
                    filter=Q(notes__is_deleted=False, notes__owner=request.user),
                )
            )
            .order_by("order", "id")
        )

        dt_field = serializers.DateTimeField()
        nodes: dict[int, dict] = {}
        roots: list[dict] = []

        for cat in rows:
            nodes[cat.id] = {
                "id": cat.id,
                "name": cat.name,
                "parent": cat.parent_id,
                "order": cat.order,
                "note_count": int(cat.note_count or 0),
                "created_at": dt_field.to_representation(cat.created_at),
                "updated_at": dt_field.to_representation(cat.updated_at),
                "children": [],
            }

        for cat in rows:
            node = nodes[cat.id]
            if cat.parent_id is not None and cat.parent_id in nodes:
                nodes[cat.parent_id]["children"].append(node)
            else:
                roots.append(node)

        return Response(roots)


class TagViewSet(OwnerScopedViewSet):
    """笔记标签视图集：不分页，统计未软删除且属主一致的关联笔记数。"""

    queryset = Tag.objects.all()
    serializer_class = TagSerializer
    pagination_class = None
    filterset_class = TagFilter
    ordering_fields = ("name", "id", "created_at", "updated_at")
    ordering = ("name", "id")

    def get_queryset(self):
        """防御匿名/Schema 生成请求，并聚合当前用户的活跃笔记数。"""
        if (
            getattr(self, "swagger_fake_view", False)
            or not self.request.user.is_authenticated
        ):
            return self.queryset.none()
        return super().get_queryset().annotate(
            note_count=Count(
                "notes",
                filter=Q(notes__is_deleted=False, notes__owner=self.request.user),
            )
        )


class NoteViewSet(OwnerScopedViewSet):
    """核心笔记视图集：支持分页列表、乐观并发控制、软删除与收藏切换。"""

    queryset = Note.objects.all()
    pagination_class = StandardPagination
    filterset_class = NoteFilter
    ordering_fields = ("updated_at", "created_at", "title")
    ordering = ("-updated_at", "-id")

    def get_serializer_class(self):
        if self.action == "list":
            return NoteListSerializer
        if self.action == "favorite":
            return NoteFavoriteSerializer
        if self.action == "titles":
            return NoteTitleItemSerializer
        if self.action == "backlinks":
            return NoteBacklinksResponseSerializer
        return NoteDetailSerializer

    def get_queryset(self):
        """防御匿名/Schema 生成请求，仅返回未软删除的当前用户笔记。"""
        if (
            getattr(self, "swagger_fake_view", False)
            or not self.request.user.is_authenticated
        ):
            return self.queryset.none()
        return (
            super()
            .get_queryset()
            .filter(is_deleted=False)
            .select_related("category")
            .prefetch_related("tags")
        )

    def update(self, request, *args, **kwargs):
        """使用无外连接单表行锁与 UTC 微秒级乐观锁校验更新笔记（同时覆盖 PUT/PATCH）。"""
        partial = kwargs.pop("partial", False)
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        lookup_pk = self.kwargs[lookup_url_kwarg]

        with transaction.atomic():
            # 严禁附带 select_related 外连接加行锁，并发软删除时捕获 DoesNotExist 转 404
            locked_note = get_object_or_404(
                Note.objects.select_for_update(),
                pk=lookup_pk,
                owner=request.user,
                is_deleted=False,
            )
            self.check_object_permissions(request, locked_note)

            serializer = self.get_serializer(
                locked_note,
                data=request.data,
                partial=partial,
            )
            serializer.is_valid(raise_exception=True)

            expected_updated_at = serializer.validated_data.get("expected_updated_at")
            if expected_updated_at is not None:
                if timezone.is_naive(expected_updated_at):
                    expected_utc = timezone.make_aware(expected_updated_at, UTC)
                else:
                    expected_utc = expected_updated_at.astimezone(UTC)

                server_dt = locked_note.updated_at
                if timezone.is_naive(server_dt):
                    server_utc = timezone.make_aware(server_dt, UTC)
                else:
                    server_utc = server_dt.astimezone(UTC)

                if expected_utc != server_utc:
                    fresh_note = (
                        Note.objects.select_related("category")
                        .prefetch_related("tags")
                        .get(pk=locked_note.pk)
                    )
                    server_data = self.get_serializer(fresh_note).data
                    return Response(
                        {
                            "detail": "笔记已被其他端修改，请确认后合并保存",
                            "code": "note_version_conflict",
                            "server_updated_at": server_data["updated_at"],
                            "server_note": server_data,
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

            self.perform_update(serializer)

        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        """在事务单表行锁内执行软删除，防止与并发更新或重复删除产生竞态。"""
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        lookup_pk = self.kwargs[lookup_url_kwarg]

        with transaction.atomic():
            locked_note = get_object_or_404(
                Note.objects.select_for_update(),
                pk=lookup_pk,
                owner=request.user,
                is_deleted=False,
            )
            self.check_object_permissions(request, locked_note)
            self.perform_destroy(locked_note)

        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_destroy(self, instance: Note) -> None:
        """执行软删除并解绑指向该笔记的双链，不修改内容哈希与索引状态。"""
        with transaction.atomic():
            instance.is_deleted = True
            instance.deleted_at = timezone.now()
            instance.save(update_fields=["is_deleted", "deleted_at", "updated_at"])
            unbind_target_links(instance)

    @extend_schema(
        summary="切换或设置笔记收藏状态",
        request=NoteFavoriteSerializer,
        responses={200: NoteFavoriteResponseSerializer},
    )
    @action(detail=True, methods=["post"], url_path="favorite")
    def favorite(self, request, pk=None):
        """切换或幂等设置收藏状态，仅更新 is_favorite 与 updated_at。"""
        req_serializer = NoteFavoriteSerializer(data=request.data)
        req_serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            note = get_object_or_404(
                Note.objects.select_for_update(),
                pk=pk,
                owner=request.user,
                is_deleted=False,
            )
            self.check_object_permissions(request, note)

            if "is_favorite" in req_serializer.validated_data:
                note.is_favorite = req_serializer.validated_data["is_favorite"]
            else:
                note.is_favorite = not note.is_favorite
            note.save(update_fields=["is_favorite", "updated_at"])

        return Response(
            {
                "id": note.id,
                "is_favorite": note.is_favorite,
                "updated_at": serializers.DateTimeField().to_representation(
                    note.updated_at
                ),
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        summary="获取笔记标题联想列表",
        parameters=[
            OpenApiParameter(
                name="q",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="按标题模糊过滤关键词（最多返回 50 条）",
            )
        ],
        responses={200: NoteTitleItemSerializer(many=True)},
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="titles",
        pagination_class=None,
        filter_backends=(),
    )
    def titles(self, request):
        """轻量返回当前用户未删除笔记的 {id, title} 列表，供编辑器 [[ 联想使用。"""
        q = (request.query_params.get("q") or "").strip()
        qs = Note.objects.filter(owner=request.user, is_deleted=False)
        if q:
            qs = qs.filter(title__icontains=q)
        rows = list(qs.order_by("-updated_at", "-id").values("id", "title")[:50])
        return Response(rows, status=status.HTTP_200_OK)

    @extend_schema(
        summary="获取笔记反向链接与出链",
        responses={200: NoteBacklinksResponseSerializer},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="backlinks",
        pagination_class=None,
        filter_backends=(),
    )
    def backlinks(self, request, pk=None):
        """返回当前用户活跃笔记的反向链接与出链详情。"""
        data = get_note_backlinks(request.user, pk)
        return Response(data, status=status.HTTP_200_OK)


class NoteSearchView(GenericAPIView):
    """全文搜索接口：标题优先加权、多维筛选、安全高亮与标准分页。"""

    serializer_class = NoteSearchResultSerializer
    pagination_class = StandardPagination
    filter_backends = ()

    def get_queryset(self):
        """防御 Schema 生成期访问，仅返回空基准查询集。"""
        return Note.objects.none()

    @extend_schema(
        summary="全文搜索笔记",
        parameters=[
            OpenApiParameter(
                name="q",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="搜索关键词（支持空格分词）",
            ),
            OpenApiParameter(
                name="category",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="分类 ID 或 unclassified/null/0",
            ),
            OpenApiParameter(
                name="include_children",
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                required=False,
                description="是否包含子分类笔记（true/false）",
            ),
            OpenApiParameter(
                name="tag",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="标签 ID",
            ),
            OpenApiParameter(
                name="is_favorite",
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                required=False,
                description="是否仅筛选收藏笔记（true/false）",
            ),
            OpenApiParameter(
                name="page",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="页码",
            ),
            OpenApiParameter(
                name="page_size",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="每页条数（最大 100）",
            ),
        ],
        responses={200: NoteSearchResultSerializer(many=True)},
    )
    def get(self, request):
        """执行全文搜索并返回标准分页与 XSS 安全高亮结果。"""
        qs, terms = search_notes_queryset(request, request.query_params)
        page = self.paginate_queryset(qs)
        if page is not None:
            results = build_search_results(list(page), terms)
            return self.get_paginated_response(results)
        results = build_search_results(list(qs), terms)
        return Response(results, status=status.HTTP_200_OK)


class NoteGraphView(GenericAPIView):
    """知识图谱聚合接口：返回当前用户活跃笔记节点与去重无自环双链边。"""

    serializer_class = NoteGraphResponseSerializer
    pagination_class = None
    filter_backends = ()

    def get_queryset(self):
        """防御 Schema 生成期访问，仅返回空基准查询集。"""
        return Note.objects.none()

    @extend_schema(
        summary="获取知识图谱数据",
        parameters=[
            OpenApiParameter(
                name="category",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="按分类筛选子图（分类 ID 或 unclassified/null/0）",
            ),
            OpenApiParameter(
                name="include_isolated",
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                required=False,
                description="是否包含孤立节点（默认 true）",
            ),
        ],
        responses={200: NoteGraphResponseSerializer},
    )
    def get(self, request):
        """返回知识图谱节点与边集合。"""
        data = get_knowledge_graph(
            request.user,
            category_raw=request.query_params.get("category"),
            include_isolated_raw=request.query_params.get("include_isolated"),
        )
        return Response(data, status=status.HTTP_200_OK)


_MAX_SQLITE_INT64 = 9_223_372_036_854_775_807


def _parse_int64_pk(*raw_values: int | str | None) -> tuple[int, ...]:
    """解析并拦截非正整数或超出 64 位有符号整数范围的路径参数，避免 500 错误。"""
    parsed: list[int] = []
    for raw in raw_values:
        if isinstance(raw, bool) or raw is None:
            raise Http404
        if isinstance(raw, str):
            text = raw.strip()
            if not text.isascii() or not text.isdigit() or len(text) > 20:
                raise Http404
            val = int(text)
        elif isinstance(raw, int):
            val = raw
        else:
            raise Http404
        if val < 1 or val > _MAX_SQLITE_INT64:
            raise Http404
        parsed.append(val)
    return tuple(parsed)


def _validate_int64_pk(*values: int) -> None:
    """拦截超出 64 位有符号正整数范围的路径参数，避免 SQLite 触发 OverflowError。"""
    _parse_int64_pk(*values)


class TrashViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """回收站视图集：支持分页列表、恢复、单篇彻底删除与一键清空。"""

    queryset = Note.objects.all()
    pagination_class = StandardPagination
    filter_backends = ()

    def get_serializer_class(self):
        if self.action == "restore":
            return NoteDetailSerializer
        if self.action == "empty":
            return TrashEmptyResponseSerializer
        return TrashNoteSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["now"] = timezone.now()
        return context

    def get_queryset(self):
        """防御匿名/Schema 生成请求，仅返回当前用户的已软删除笔记。"""
        if (
            getattr(self, "swagger_fake_view", False)
            or not self.request.user.is_authenticated
        ):
            return self.queryset.none()
        return (
            Note.objects.filter(owner=self.request.user, is_deleted=True)
            .select_related("category")
            .prefetch_related("tags")
            .order_by("-deleted_at", "-id")
        )

    @extend_schema(
        summary="获取回收站列表",
        responses={200: TrashNoteSerializer(many=True)},
    )
    def list(self, request, *args, **kwargs):
        """分页返回当前用户的软删除笔记列表。"""
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="清空回收站",
        request=None,
        responses={200: TrashEmptyResponseSerializer},
    )
    @action(detail=False, methods=["delete"], url_path="empty")
    def empty(self, request):
        """物理删除当前用户回收站中的全部软删除笔记。"""
        deleted_count = empty_user_trash(request.user)
        return Response(
            {"deleted_count": deleted_count},
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        summary="恢复回收站笔记",
        request=None,
        responses={200: NoteDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="restore")
    def restore(self, request, pk=None):
        """恢复单篇软删除笔记并联动重建 M4 双向链接。"""
        (note_pk,) = _parse_int64_pk(pk)
        restored_note = restore_trashed_note(request.user, note_pk)
        serializer = self.get_serializer(restored_note)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="彻底物理删除笔记",
        responses={204: None},
    )
    def destroy(self, request, pk=None):
        """彻底物理删除单篇软删除笔记，级联清理版本与双链并保留附件。"""
        (note_pk,) = _parse_int64_pk(pk)
        permanently_delete_trashed_note(request.user, note_pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class NoteVersionListView(GenericAPIView):
    """笔记历史版本列表接口（不分页，按版本号倒序，严格限定未软删除的归属笔记）。"""

    serializer_class = NoteVersionListItemSerializer
    pagination_class = None
    filter_backends = ()

    def get_queryset(self):
        """防御 Schema 生成期访问，仅返回空基准查询集。"""
        return NoteVersion.objects.none()

    @extend_schema(
        summary="获取笔记历史版本列表",
        responses={200: NoteVersionListItemSerializer(many=True)},
    )
    def get(self, request, id: int):
        """返回指定活跃笔记的历史版本元信息列表。"""
        _validate_int64_pk(id)
        note = get_object_or_404(Note, pk=id, owner=request.user, is_deleted=False)
        versions = NoteVersion.objects.filter(note=note).order_by(
            "-version_number", "-id"
        )
        serializer = self.get_serializer(versions, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class NoteVersionDetailView(GenericAPIView):
    """笔记历史版本详情与行级 Diff 对比接口。"""

    serializer_class = NoteVersionDetailSerializer
    pagination_class = None
    filter_backends = ()

    def get_queryset(self):
        """防御 Schema 生成期访问，仅返回空基准查询集。"""
        return NoteVersion.objects.none()

    @extend_schema(
        summary="获取版本详情与行级 Diff",
        responses={200: NoteVersionDetailSerializer},
    )
    def get(self, request, id: int, vid: int):
        """返回指定历史快照全文及其与当前笔记正文的 1-based 行级 Diff。"""
        _validate_int64_pk(id, vid)
        note = get_object_or_404(Note, pk=id, owner=request.user, is_deleted=False)
        version = get_object_or_404(NoteVersion, pk=vid, note=note)
        diff_lines, diff_stats = build_version_diff(version.content, note.content)
        payload = {
            "id": version.id,
            "note_id": note.id,
            "version_number": version.version_number,
            "title": version.title,
            "content": version.content,
            "content_hash": version.content_hash,
            "change_summary": version.change_summary,
            "created_at": version.created_at,
            "current_title": note.title,
            "diff_lines": diff_lines,
            "diff_stats": diff_stats,
        }
        serializer = self.get_serializer(payload)
        return Response(serializer.data, status=status.HTTP_200_OK)


class NoteVersionRestoreView(GenericAPIView):
    """笔记版本可逆回滚接口。"""

    serializer_class = NoteDetailSerializer
    pagination_class = None
    filter_backends = ()

    def get_queryset(self):
        """防御 Schema 生成期访问，仅返回空基准查询集。"""
        return NoteVersion.objects.none()

    @extend_schema(
        summary="回滚笔记至指定历史版本",
        request=None,
        responses={200: NoteDetailSerializer},
    )
    def post(self, request, id: int, vid: int):
        """将指定活跃笔记安全回滚到历史版本，自动备份当前态并重建双链。"""
        _validate_int64_pk(id, vid)
        restored_note = restore_note_version(request.user, id, vid)
        serializer = self.get_serializer(restored_note)
        return Response(serializer.data, status=status.HTTP_200_OK)
