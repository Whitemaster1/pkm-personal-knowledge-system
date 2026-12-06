"""笔记核心模块路由（由 config/urls.py 在 /api/ 下挂载）。"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.notes.views import (
    CategoryViewSet,
    NoteGraphView,
    NoteSearchView,
    NoteVersionDetailView,
    NoteVersionListView,
    NoteVersionRestoreView,
    NoteViewSet,
    TagViewSet,
    TrashViewSet,
)

router = DefaultRouter()
router.register("categories", CategoryViewSet, basename="category")
router.register("tags", TagViewSet, basename="tag")
router.register("notes", NoteViewSet, basename="note")
router.register("trash", TrashViewSet, basename="trash")

urlpatterns = [
    path("search/", NoteSearchView.as_view(), name="note-search"),
    path("graph/", NoteGraphView.as_view(), name="note-graph"),
    path(
        "notes/<int:id>/versions/",
        NoteVersionListView.as_view(),
        name="note-version-list",
    ),
    path(
        "notes/<int:id>/versions/<int:vid>/",
        NoteVersionDetailView.as_view(),
        name="note-version-detail",
    ),
    path(
        "notes/<int:id>/versions/<int:vid>/restore/",
        NoteVersionRestoreView.as_view(),
        name="note-version-restore",
    ),
    *router.urls,
]
