"""附件上传、查询与删除视图。"""

import logging

from django.db import transaction
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.parsers import FormParser, MultiPartParser

from apps.attachments.filters import AttachmentFilter
from apps.attachments.models import Attachment
from apps.attachments.serializers import AttachmentSerializer
from apps.common.views import OwnerScopedViewSet

logger = logging.getLogger(__name__)


@extend_schema_view(
    list=extend_schema(summary="获取附件列表", tags=["附件"]),
    retrieve=extend_schema(summary="获取附件详情", tags=["附件"]),
    create=extend_schema(summary="上传图片或文件附件", tags=["附件"]),
    destroy=extend_schema(summary="删除附件并清理文件", tags=["附件"]),
)
class AttachmentViewSet(OwnerScopedViewSet):
    """附件管理 ViewSet，强制按用户隔离并同步清理磁盘物理文件。"""

    queryset = Attachment.objects.all()
    serializer_class = AttachmentSerializer
    filterset_class = AttachmentFilter
    parser_classes = (MultiPartParser, FormParser)
    http_method_names = ("get", "post", "delete", "head", "options")
    ordering_fields = ("created_at", "size", "original_name", "id")
    ordering = ("-created_at", "-id")

    def get_queryset(self):
        """防御匿名/Schema 生成请求，并仅返回当前用户的附件。"""
        if (
            getattr(self, "swagger_fake_view", False)
            or not self.request.user.is_authenticated
        ):
            return self.queryset.none()
        return super().get_queryset().select_related("note")

    def perform_destroy(self, instance: Attachment) -> None:
        """在事务提交后清理物理文件，防止数据库回滚导致误删磁盘文件。"""
        with transaction.atomic():
            storage = instance.file.storage if instance.file else None
            file_name = instance.file.name if instance.file else ""
            instance.delete()

            if storage and file_name:

                def _cleanup() -> None:
                    try:
                        storage.delete(file_name)
                    except Exception:
                        logger.warning(
                            "清理附件磁盘文件失败: %s", file_name, exc_info=True
                        )

                transaction.on_commit(_cleanup)
