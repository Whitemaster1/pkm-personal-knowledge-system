"""分享、导出与批量导入模块路由（由 config/urls.py 在 /api/ 下挂载）。"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.sharing.views import (
    NoteExportMarkdownView,
    NoteExportZipView,
    NoteImportView,
    NoteShareUpsertView,
    NoteShareViewSet,
    PublicShareAccessView,
)

router = DefaultRouter()
router.register("shares", NoteShareViewSet, basename="share")

urlpatterns = [
    path(
        "notes/import/",
        NoteImportView.as_view(),
        name="note-import",
    ),
    path(
        "notes/<int:id>/share/",
        NoteShareUpsertView.as_view(),
        name="note-share-upsert",
    ),
    path(
        "notes/<int:id>/export/md/",
        NoteExportMarkdownView.as_view(),
        name="note-export-md",
    ),
    path(
        "export/zip/",
        NoteExportZipView.as_view(),
        name="note-export-zip",
    ),
    path(
        "share/<str:token>/",
        PublicShareAccessView.as_view(),
        name="public-share-access",
    ),
    *router.urls,
]
