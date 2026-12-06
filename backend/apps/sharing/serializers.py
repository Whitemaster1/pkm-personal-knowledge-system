"""公开分享、导出与批量导入序列化器。"""

from rest_framework import serializers

from apps.sharing.models import NoteShare


class NoteShareSerializer(serializers.ModelSerializer):
    """公开分享配置响应序列化器。"""

    note_id = serializers.IntegerField(source="note.id", read_only=True)
    note_title = serializers.CharField(source="note.title", read_only=True)
    share_path = serializers.SerializerMethodField()
    has_password = serializers.BooleanField(read_only=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = NoteShare
        fields = (
            "id",
            "note_id",
            "note_title",
            "token",
            "share_path",
            "has_password",
            "expires_at",
            "is_active",
            "is_expired",
            "view_count",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_share_path(self, obj: NoteShare) -> str:
        """返回前端公开分享路由路径。"""
        return f"/share/{obj.token}"


class NoteShareUpsertSerializer(serializers.Serializer):
    """创建或更新公开分享请求序列化器（保留 password 三态语义）。"""

    is_active = serializers.BooleanField(required=False)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)
    password = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        trim_whitespace=False,
        write_only=True,
        max_length=128,
    )


class PublicSharePasswordSerializer(serializers.Serializer):
    """匿名访问受密码保护分享的密码提交请求体。"""

    password = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        trim_whitespace=False,
        default="",
    )


class PublicShareTagSerializer(serializers.Serializer):
    """匿名公开分享响应中的标签简要结构。"""

    name = serializers.CharField()
    color = serializers.CharField()


class PublicShareGateSerializer(serializers.Serializer):
    """匿名公开分享密码门禁态响应结构（不泄露正文）。"""

    requires_password = serializers.BooleanField()
    title = serializers.CharField()
    expires_at = serializers.DateTimeField(allow_null=True)
    author_name = serializers.CharField()


class PublicShareContentSerializer(serializers.Serializer):
    """匿名公开分享正文态响应结构（兼容密码门禁态与正文态）。"""

    requires_password = serializers.BooleanField()
    title = serializers.CharField()
    content = serializers.CharField()
    rendered_html = serializers.CharField()
    author_name = serializers.CharField()
    category_name = serializers.CharField(allow_null=True)
    tags = PublicShareTagSerializer(many=True)
    updated_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField(allow_null=True)
    view_count = serializers.IntegerField()


class PublicShareErrorSerializer(serializers.Serializer):
    """公开分享过期（410）与密码错误（403）标准错误结构。"""

    detail = serializers.CharField()
    code = serializers.CharField()


class NoteImportRequestSerializer(serializers.Serializer):
    """批量导入请求 Schema（multipart/form-data）。"""

    files = serializers.ListField(
        child=serializers.FileField(),
        required=False,
        help_text="多文件上传字段（支持 .md / .zip / .pdf）",
    )
    file = serializers.FileField(
        required=False,
        help_text="单文件上传兼容字段（支持 .md / .zip / .pdf）",
    )
    category = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text="可选目标根分类 ID",
    )


class ImportedNoteItemSerializer(serializers.Serializer):
    """批量导入成功单篇笔记明细。"""

    id = serializers.IntegerField()
    title = serializers.CharField()
    category_id = serializers.IntegerField(allow_null=True)
    source_file = serializers.CharField()


class ImportErrorItemSerializer(serializers.Serializer):
    """批量导入跳过或错误明细。"""

    file = serializers.CharField()
    reason = serializers.CharField()


class NoteImportResponseSerializer(serializers.Serializer):
    """批量导入响应结构。"""

    imported_count = serializers.IntegerField()
    skipped_count = serializers.IntegerField()
    notes = ImportedNoteItemSerializer(many=True)
    errors = ImportErrorItemSerializer(many=True)
