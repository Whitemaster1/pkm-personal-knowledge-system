"""AI 引擎模块路由配置（挂载于 config/urls.py 的 api/ 前缀下）。"""

from django.urls import path

from apps.ai.views import (
    AIAskView,
    AIConfigTestView,
    AIConfigView,
    AILogFeedbackView,
    AILogListView,
    AINoteReindexView,
    AINoteRelatedView,
    AINoteSuggestTagsView,
    AIStatusView,
    NoteFromImageView,
    NoteOCRInfoView,
    NoteReOCRView,
)

urlpatterns = [
    path("ai/status/", AIStatusView.as_view(), name="ai-status"),
    path("ai/config/", AIConfigView.as_view(), name="ai-config"),
    path("ai/config/test/", AIConfigTestView.as_view(), name="ai-config-test"),
    path("ai/ask/", AIAskView.as_view(), name="ai-ask"),
    path("ai/logs/", AILogListView.as_view(), name="ai-log-list"),
    path(
        "ai/logs/<int:id>/feedback/",
        AILogFeedbackView.as_view(),
        name="ai-log-feedback",
    ),
    path(
        "notes/from-image/",
        NoteFromImageView.as_view(),
        name="ai-note-from-image",
    ),
    path(
        "notes/<int:id>/reindex/",
        AINoteReindexView.as_view(),
        name="ai-note-reindex",
    ),
    path(
        "notes/<int:id>/suggest-tags/",
        AINoteSuggestTagsView.as_view(),
        name="ai-note-suggest-tags",
    ),
    path(
        "notes/<int:id>/related/",
        AINoteRelatedView.as_view(),
        name="ai-note-related",
    ),
    path(
        "notes/<int:id>/ocr-info/",
        NoteOCRInfoView.as_view(),
        name="ai-note-ocr-info",
    ),
    path(
        "notes/<int:id>/reocr-vision/",
        NoteReOCRView.as_view(),
        name="ai-note-reocr-vision",
    ),
]
