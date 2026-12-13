"""笔记核心模型 Django Admin 配置。"""

from django.contrib import admin, messages
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.html import format_html

from apps.notes.models import Category, IndexStatus, Note, NoteLink, NoteVersion, Tag


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    """笔记分类后台管理视图。"""

    list_display = (
        "id",
        "name",
        "owner",
        "parent",
        "order",
        "note_count_display",
        "created_at",
    )
    list_select_related = ("owner", "parent")
    list_filter = ("owner", "created_at")
    search_fields = ("name", "owner__username")
    raw_id_fields = ("owner", "parent")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("owner", "order", "id")

    def get_queryset(self, request):
        """预加载关联对象并聚合统计分类下有效笔记数，避免 N+1 查询。"""
        qs = super().get_queryset(request).select_related("owner", "parent")
        return qs.annotate(
            _note_count=Count(
                "notes",
                filter=Q(notes__is_deleted=False),
                distinct=True,
            )
        )

    @admin.display(description="有效笔记数", ordering="_note_count")
    def note_count_display(self, obj: Category) -> int:
        annotated = getattr(obj, "_note_count", None)
        if annotated is not None:
            return annotated
        return obj.notes.filter(is_deleted=False).count()


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    """笔记标签后台管理视图。"""

    list_display = (
        "id",
        "name",
        "color_badge",
        "owner",
        "note_count_display",
        "created_at",
    )
    list_select_related = ("owner",)
    list_filter = ("owner", "created_at")
    search_fields = ("name", "color", "owner__username")
    raw_id_fields = ("owner",)
    readonly_fields = ("created_at", "updated_at")
    ordering = ("owner", "name", "id")

    def get_queryset(self, request):
        """预加载所属用户并聚合统计标签关联的有效笔记数，避免 N+1 查询。"""
        qs = super().get_queryset(request).select_related("owner")
        return qs.annotate(
            _note_count=Count(
                "notes",
                filter=Q(notes__is_deleted=False),
                distinct=True,
            )
        )

    @admin.display(description="颜色预览", ordering="color")
    def color_badge(self, obj: Tag) -> str:
        return format_html(
            '<span style="display:inline-block;width:12px;height:12px;border-radius:3px;'
            'background:{0};vertical-align:middle;margin-right:6px;"></span><code>{0}</code>',
            obj.color,
        )

    @admin.display(description="关联笔记数", ordering="_note_count")
    def note_count_display(self, obj: Tag) -> int:
        annotated = getattr(obj, "_note_count", None)
        if annotated is not None:
            return annotated
        return obj.notes.filter(is_deleted=False).count()


@admin.register(Note)
class NoteAdmin(admin.ModelAdmin):
    """笔记后台管理视图。"""

    list_display = (
        "id",
        "title",
        "owner",
        "category",
        "word_count",
        "is_favorite",
        "is_deleted",
        "index_status",
        "updated_at",
    )
    list_select_related = ("owner", "category")
    list_filter = ("is_deleted", "is_favorite", "index_status", "created_at", "updated_at")
    search_fields = ("title", "content", "content_hash", "owner__username")
    raw_id_fields = ("owner", "category")
    filter_horizontal = ("tags",)
    readonly_fields = ("content_hash", "created_at", "updated_at", "deleted_at")
    ordering = ("-updated_at", "-id")
    actions = (
        "mark_as_favorite",
        "unmark_favorite",
        "soft_delete_notes",
        "restore_notes",
        "reset_index_status_pending",
    )

    @admin.display(description="正文字数")
    def word_count(self, obj: Note) -> str:
        return f"{len(obj.content or '')} 字"

    @admin.action(description="批量设为收藏")
    def mark_as_favorite(self, request, queryset) -> None:
        total = queryset.count()
        updated = queryset.filter(is_favorite=False).update(
            is_favorite=True,
            updated_at=timezone.now(),
        )
        self.message_user(
            request,
            f"已将 {updated} 篇笔记设为收藏（共选中 {total} 篇）。",
            messages.SUCCESS,
        )

    @admin.action(description="批量取消收藏")
    def unmark_favorite(self, request, queryset) -> None:
        total = queryset.count()
        updated = queryset.filter(is_favorite=True).update(
            is_favorite=False,
            updated_at=timezone.now(),
        )
        self.message_user(
            request,
            f"已取消 {updated} 篇笔记的收藏状态（共选中 {total} 篇）。",
            messages.SUCCESS,
        )

    @admin.action(description="批量移入回收站（软删除）")
    def soft_delete_notes(self, request, queryset) -> None:
        total = queryset.count()
        now = timezone.now()
        updated = queryset.filter(is_deleted=False).update(
            is_deleted=True,
            deleted_at=now,
            updated_at=now,
        )
        self.message_user(
            request,
            f"已将 {updated} 篇笔记移入回收站（共选中 {total} 篇）。",
            messages.SUCCESS,
        )

    @admin.action(description="批量从回收站恢复")
    def restore_notes(self, request, queryset) -> None:
        total = queryset.count()
        updated = queryset.filter(is_deleted=True).update(
            is_deleted=False,
            deleted_at=None,
            updated_at=timezone.now(),
        )
        self.message_user(
            request,
            f"已从回收站恢复 {updated} 篇笔记（共选中 {total} 篇）。",
            messages.SUCCESS,
        )

    @admin.action(description="批量重置向量索引状态为待处理")
    def reset_index_status_pending(self, request, queryset) -> None:
        total = queryset.count()
        updated = (
            queryset.exclude(index_status=IndexStatus.PENDING, index_error="")
            .update(
                index_status=IndexStatus.PENDING,
                index_error="",
                updated_at=timezone.now(),
            )
        )
        self.message_user(
            request,
            f"已重置 {updated} 篇笔记的向量索引状态为待处理（共选中 {total} 篇）。",
            messages.SUCCESS,
        )


@admin.register(NoteLink)
class NoteLinkAdmin(admin.ModelAdmin):
    """笔记双链后台管理视图。"""

    list_display = ("id", "source", "target", "target_title", "is_resolved", "created_at")
    list_select_related = ("source", "source__owner", "target")
    list_filter = ("created_at",)
    search_fields = (
        "target_title",
        "source__title",
        "target__title",
        "source__owner__username",
    )
    raw_id_fields = ("source", "target")
    readonly_fields = ("created_at",)
    ordering = ("-created_at", "-id")

    @admin.display(description="目标已关联", boolean=True)
    def is_resolved(self, obj: NoteLink) -> bool:
        return obj.target_id is not None


@admin.register(NoteVersion)
class NoteVersionAdmin(admin.ModelAdmin):
    """笔记历史版本后台管理视图。"""

    list_display = (
        "id",
        "note",
        "version_number",
        "title",
        "content_length",
        "change_summary",
        "created_at",
    )
    list_select_related = ("note", "note__owner")
    list_filter = ("created_at",)
    search_fields = (
        "title",
        "change_summary",
        "content_hash",
        "note__title",
        "note__owner__username",
    )
    raw_id_fields = ("note",)
    readonly_fields = ("content_hash", "created_at")
    ordering = ("-created_at", "-id")

    @admin.display(description="快照字数")
    def content_length(self, obj: NoteVersion) -> str:
        return f"{len(obj.content or '')} 字"
