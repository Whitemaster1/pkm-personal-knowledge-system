"""附件序列化与上传安全校验。"""

import mimetypes
import struct
import zlib
from pathlib import Path

from django.conf import settings
from PIL import Image, UnidentifiedImageError
from rest_framework import serializers

from apps.attachments.models import Attachment
from apps.notes.models import Note

# 仅放行安全图片格式（故意排除 SVG 以避免内嵌脚本 XSS）
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
ALLOWED_IMAGE_FORMATS = {"PNG", "JPEG", "GIF", "WEBP"}
IMAGE_EXT_FORMAT_MAP = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".gif": "GIF",
    ".webp": "WEBP",
}
ALLOWED_FILE_EXTENSIONS = {
    ".pdf",
    ".md",
    ".txt",
    ".csv",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".zip",
}
ALLOWED_EXTENSIONS = ALLOWED_IMAGE_EXTENSIONS | ALLOWED_FILE_EXTENSIONS

# 安全扩展名与规范 MIME 类型映射，防止客户端伪造危险 Content-Type
EXT_MIME_MAP = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".zip": "application/zip",
}
UNSAFE_MIME_TYPES = {
    "text/html",
    "application/xhtml+xml",
    "image/svg+xml",
    "application/javascript",
    "text/javascript",
    "application/x-javascript",
    "application/x-httpd-php",
    "text/x-python",
    "application/x-sh",
}


def _clean_filename(raw_name: str) -> str:
    """清洗路径前缀（兼容 Windows 反斜杠）并将超长文件名保留扩展名截断至 255 字符。"""
    name = Path((raw_name or "").replace("\\", "/")).name.strip()
    if not name:
        return "attachment"
    if len(name) <= 255:
        return name
    path_obj = Path(name)
    ext = path_obj.suffix[:32]
    stem = path_obj.stem[: 255 - len(ext)]
    return f"{stem}{ext}" or name[:255]


def _resolve_mime_type(
    clean_name: str, ext: str, is_image: bool, raw_content_type: str
) -> str:
    """基于扩展名白名单与安全映射规范化 MIME 类型，拒绝客户端伪造危险类型。"""
    if is_image:
        return EXT_MIME_MAP.get(ext, "image/png")

    guessed, _ = mimetypes.guess_type(clean_name)
    candidate = EXT_MIME_MAP.get(ext) or guessed or ""
    if candidate and candidate.lower() not in UNSAFE_MIME_TYPES:
        return candidate.lower()[:120]

    normalized_raw = (raw_content_type or "").split(";", 1)[0].strip().lower()
    if (
        normalized_raw
        and "/" in normalized_raw
        and normalized_raw not in UNSAFE_MIME_TYPES
        and not normalized_raw.startswith("text/html")
    ):
        return normalized_raw[:120]
    return "application/octet-stream"


class ScopedNoteField(serializers.PrimaryKeyRelatedField):
    """仅允许关联当前登录用户未软删除的笔记，防止跨用户绑定。"""

    def get_queryset(self):
        request = self.context.get("request")
        if (
            not request
            or not getattr(request, "user", None)
            or not request.user.is_authenticated
        ):
            return Note.objects.none()
        return Note.objects.filter(owner=request.user, is_deleted=False)


class AttachmentSerializer(serializers.ModelSerializer):
    """附件上传与列表序列化器。"""

    note = ScopedNoteField(required=False, allow_null=True)
    file = serializers.FileField(write_only=True)
    url = serializers.SerializerMethodField()

    class Meta:
        model = Attachment
        fields = (
            "id",
            "note",
            "file",
            "url",
            "original_name",
            "size",
            "mime_type",
            "is_image",
            "created_at",
        )
        read_only_fields = (
            "id",
            "url",
            "original_name",
            "size",
            "mime_type",
            "is_image",
            "created_at",
        )

    def get_url(self, obj: Attachment) -> str:
        if not obj.file:
            return ""
        return obj.file.url

    def validate_note(self, value: Note | None) -> Note | None:
        """复核关联笔记归属权及活跃状态，防止跨用户或绑定软删除笔记。"""
        if value is not None:
            request = self.context.get("request")
            user = getattr(request, "user", None)
            if (
                not user
                or not user.is_authenticated
                or value.owner_id != user.id
                or value.is_deleted
            ):
                raise serializers.ValidationError("关联笔记不存在或无权访问")
        return value

    def validate_file(self, uploaded_file):
        file_size = getattr(uploaded_file, "size", 0) or 0
        if file_size <= 0:
            raise serializers.ValidationError("上传文件不能为空")

        max_size = getattr(settings, "MAX_ATTACHMENT_SIZE", 10 * 1024 * 1024)
        if file_size > max_size:
            if max_size >= 1024 * 1024:
                limit_label = f"{max_size // (1024 * 1024)}MB"
            else:
                limit_label = f"{max_size} 字节"
            raise serializers.ValidationError(f"文件大小不能超过 {limit_label}")

        clean_name = _clean_filename(getattr(uploaded_file, "name", ""))
        ext = Path(clean_name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise serializers.ValidationError(f"不支持的文件类型：{ext or '无扩展名'}")

        if ext in ALLOWED_IMAGE_EXTENSIONS:
            try:
                uploaded_file.seek(0)
                with Image.open(uploaded_file) as img:
                    if img.format not in ALLOWED_IMAGE_FORMATS:
                        raise serializers.ValidationError("不支持的图片格式")
                    expected_format = IMAGE_EXT_FORMAT_MAP.get(ext)
                    if expected_format and img.format != expected_format:
                        raise serializers.ValidationError("图片文件格式与扩展名不匹配")
                    img.verify()
            except serializers.ValidationError:
                raise
            except (
                UnidentifiedImageError,
                Image.DecompressionBombError,
                OSError,
                ValueError,
                SyntaxError,
                EOFError,
                struct.error,
                zlib.error,
            ) as exc:
                raise serializers.ValidationError("图片文件内容无效或已损坏") from exc
            finally:
                # Image.verify() 会消耗文件指针，必须复位以防写入空文件
                uploaded_file.seek(0)

        return uploaded_file

    def create(self, validated_data: dict) -> Attachment:
        uploaded_file = validated_data["file"]
        clean_name = _clean_filename(getattr(uploaded_file, "name", ""))
        ext = Path(clean_name).suffix.lower()
        is_image = ext in ALLOWED_IMAGE_EXTENSIONS
        raw_ct = getattr(uploaded_file, "content_type", "") or ""
        mime_type = _resolve_mime_type(clean_name, ext, is_image, raw_ct)

        return Attachment.objects.create(
            owner=validated_data["owner"],
            note=validated_data.get("note"),
            file=uploaded_file,
            original_name=clean_name,
            size=uploaded_file.size or 0,
            mime_type=mime_type,
            is_image=is_image,
        )
