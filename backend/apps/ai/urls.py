"""AI 引擎模块路由配置（挂载于 config/urls.py 的 api/ 前缀下）。"""

from django.urls import path

from apps.ai.views import (
    AIAskView,
    AILogFeedbackView,
    AILogListView,
    AINoteReindexView,
    AIStatusView,
)

urlpatterns = [
    path("ai/status/", AIStatusView.as_view(), name="ai-status"),
    path("ai/ask/", AIAskView.as_view(), name="ai-ask"),
    path("ai/logs/", AILogListView.as_view(), name="ai-log-list"),
    path(
        "ai/logs/<int:id>/feedback/",
        AILogFeedbackView.as_view(),
        name="ai-log-feedback",
    ),
    path(
        "notes/<int:id>/reindex/",
        AINoteReindexView.as_view(),
        name="ai-note-reindex",
    ),
]
