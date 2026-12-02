"""笔记核心模块路由（由 config/urls.py 在 /api/ 下挂载）。"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.notes.views import (
    CategoryViewSet,
    NoteGraphView,
    NoteSearchView,
    NoteViewSet,
    TagViewSet,
)

router = DefaultRouter()
router.register("categories", CategoryViewSet, basename="category")
router.register("tags", TagViewSet, basename="tag")
router.register("notes", NoteViewSet, basename="note")

urlpatterns = [
    path("search/", NoteSearchView.as_view(), name="note-search"),
    path("graph/", NoteGraphView.as_view(), name="note-graph"),
    *router.urls,
]
