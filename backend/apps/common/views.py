"""公共基础视图：多用户数据隔离基类与系统健康检查接口。"""

from importlib.util import find_spec

from django.conf import settings
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class OwnerScopedViewSet(viewsets.ModelViewSet):
    """按当前登录用户隔离资源的统一 ViewSet 基类。

    所有用户私有业务资源都应继承此类，确保查询与写入强制绑定 request.user。
    """

    owner_field = "owner"

    def get_queryset(self):
        """仅返回属于当前登录用户的记录。"""
        queryset = super().get_queryset()
        return queryset.filter(**{self.owner_field: self.request.user})

    def perform_create(self, serializer):
        """创建资源时自动绑定当前登录用户为拥有者。"""
        serializer.save(**{self.owner_field: self.request.user})


class HealthCheckSerializer(serializers.Serializer):
    """健康检查响应结构。"""

    status = serializers.CharField()
    version = serializers.CharField()
    database = serializers.CharField()
    ai_configured = serializers.BooleanField()
    ocr_available = serializers.BooleanField()


class HealthCheckView(APIView):
    """系统健康检查接口，供前端状态监测与 Docker 多环境验收使用。"""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        summary="系统健康检查",
        responses={200: HealthCheckSerializer},
        tags=["系统"],
    )
    def get(self, request):
        """检查数据库连接、AI 配置与 OCR 可用状态。"""
        db_ok = True
        try:
            connection.ensure_connection()
        except Exception:
            db_ok = False

        db_engine = settings.DATABASES["default"]["ENGINE"].rsplit(".", 1)[-1]
        ai_configured = bool(getattr(settings, "LLM_API_KEY", "").strip())
        ocr_available = find_spec("rapidocr_onnxruntime") is not None

        return Response(
            {
                "status": "ok" if db_ok else "degraded",
                "version": "0.1.0",
                "database": db_engine,
                "ai_configured": ai_configured,
                "ocr_available": ocr_available,
            }
        )
