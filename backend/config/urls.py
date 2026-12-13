"""主路由配置。"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)

from apps.common.views import HealthCheckView

admin.site.site_header = "PKM 个人知识管理系统后台"
admin.site.site_title = "PKM 管理后台"
admin.site.index_title = "系统运维与数据总览"

urlpatterns = [
    path("admin/", admin.site.urls),
    # 健康检查与 OpenAPI 文档
    path("api/health/", HealthCheckView.as_view(), name="api-health"),
    path("api/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="api-schema"), name="api-docs"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="api-schema"), name="api-redoc"),
    # 各业务模块路由挂载（M1~M8 逐步填充；sharing 与 ai 前置以防 notes 子路径被 NoteViewSet pk 吞噬）
    path("api/", include("apps.accounts.urls")),
    path("api/", include("apps.sharing.urls")),
    path("api/", include("apps.ai.urls")),
    path("api/", include("apps.notes.urls")),
    path("api/", include("apps.attachments.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
