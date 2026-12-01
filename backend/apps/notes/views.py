"""笔记、分类与标签 REST API 视图集。"""

from datetime import UTC

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from apps.common.pagination import StandardPagination
from apps.common.views import OwnerScopedViewSet
from apps.notes.filters import CategoryFilter, NoteFilter, TagFilter
from apps.notes.models import Category, Note, Tag
from apps.notes.serializers import (
    CategorySerializer,
    CategoryTreeNodeSerializer,
    NoteDetailSerializer,
    NoteFavoriteResponseSerializer,
    NoteFavoriteSerializer,
    NoteListSerializer,
    TagSerializer,
)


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

    def perform_destroy(self, instance: Note) -> None:
        """执行软删除，仅更新软删除相关字段，不修改内容哈希与索引状态。"""
        instance.is_deleted = True
        instance.deleted_at = timezone.now()
        instance.save(update_fields=["is_deleted", "deleted_at", "updated_at"])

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
