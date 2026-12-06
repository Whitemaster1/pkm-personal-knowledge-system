"""笔记核心模型 Django Admin 配置。"""

from django.contrib import admin

from apps.notes.models import Category, Note, NoteLink, NoteVersion, Tag


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    """笔记分类后台管理视图。"""

    list_display = ("id", "name", "owner", "parent", "order", "created_at")
    list_filter = ("owner",)
    search_fields = ("name", "owner__username")
    raw_id_fields = ("owner", "parent")
    ordering = ("owner", "order", "id")


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    """笔记标签后台管理视图。"""

    list_display = ("id", "name", "color", "owner", "created_at")
    list_filter = ("owner",)
    search_fields = ("name", "owner__username")
    raw_id_fields = ("owner",)
    ordering = ("owner", "name", "id")


@admin.register(Note)
class NoteAdmin(admin.ModelAdmin):
    """笔记后台管理视图。"""

    list_display = (
        "id",
        "title",
        "owner",
        "category",
        "is_favorite",
        "is_deleted",
        "index_status",
        "updated_at",
    )
    list_filter = ("is_deleted", "is_favorite", "index_status")
    search_fields = ("title", "content", "owner__username")
    raw_id_fields = ("owner", "category")
    filter_horizontal = ("tags",)
    readonly_fields = ("content_hash", "created_at", "updated_at", "deleted_at")
    ordering = ("-updated_at", "-id")


@admin.register(NoteLink)
class NoteLinkAdmin(admin.ModelAdmin):
    """笔记双链后台管理视图。"""

    list_display = ("id", "source", "target", "target_title", "created_at")
    list_select_related = ("source", "target")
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


@admin.register(NoteVersion)
class NoteVersionAdmin(admin.ModelAdmin):
    """笔记历史版本后台管理视图。"""

    list_display = (
        "id",
        "note",
        "version_number",
        "title",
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
