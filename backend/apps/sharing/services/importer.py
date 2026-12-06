"""Markdown、ZIP 分类树与 PDF 批量导入服务（含防 Zip Bomb、防穿越与双链联动）。"""

import io
import re
import zipfile
from pathlib import Path

import yaml
from django.conf import settings
from django.db import transaction
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from rest_framework.exceptions import ValidationError

from apps.notes.models import (
    DEFAULT_NOTE_TITLE,
    MAX_CATEGORY_DEPTH,
    Category,
    Note,
    Tag,
    apply_note_content_hash,
)
from apps.notes.services.links import resolve_dangling_links, sync_note_links

SUPPORTED_IMPORT_EXTENSIONS = {".md", ".zip", ".pdf"}
MAX_ZIP_ENTRIES = 200
MAX_ZIP_RAW_INFOLIST = 1000
MAX_ZIP_UNCOMPRESSED_BYTES = 30 * 1024 * 1024  # 30 MB
ZIP_READ_CHUNK_SIZE = 64 * 1024  # 64 KB
_MAX_INT64 = 9_223_372_036_854_775_807
_MAX_INT_STR_LEN = 128
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _clean_upload_filename(raw_name: str | None) -> str:
    """提取并清洗上传文件名（兼容 Windows 反斜杠路径）。"""
    name = Path((raw_name or "").replace("\\", "/")).name.strip()
    return name or "uploaded"


def _parse_optional_category(user, raw_category) -> tuple[Category | None, int]:
    """校验可选目标分类归属当前用户，并返回 (Category | None, 起始深度)。"""
    if raw_category is None:
        return None, 0
    raw = str(raw_category).strip()
    if not raw or raw.lower() in {"null", "none"}:
        return None, 0

    if len(raw) > _MAX_INT_STR_LEN:
        raise ValidationError({"category": "category 参数格式非法或长度过长"})
    if not raw.isascii() or not raw.isdigit():
        raise ValidationError({"category": "category 参数必须为正整数"})
    digits = raw.lstrip("0")
    if not digits or len(digits) > 19:
        raise ValidationError({"category": "category 参数超出允许的整数范围"})
    cat_id = int(digits)
    if cat_id <= 0 or cat_id > _MAX_INT64:
        raise ValidationError({"category": "category 参数超出允许的整数范围"})

    category = Category.objects.filter(pk=cat_id, owner=user).first()
    if category is None:
        raise ValidationError({"category": "目标分类不存在或无权访问"})

    # 计算当前分类在用户分类树中的深度（带 visited 防环）
    parent_map = dict(
        Category.objects.filter(owner=user).values_list("id", "parent_id")
    )
    depth = 0
    curr_id: int | None = category.id
    visited: set[int] = set()
    while curr_id is not None and curr_id not in visited:
        visited.add(curr_id)
        depth += 1
        curr_id = parent_map.get(curr_id)
    return category, depth


def _decode_text_bytes(raw_bytes: bytes) -> str:
    """按 UTF-8(含 BOM) -> GB18030 -> 容错 UTF-8 顺序解码 Markdown 文本。"""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _parse_markdown_document(raw_bytes: bytes, fallback_title: str) -> tuple[str, list[str], str]:
    """解析可选 YAML Frontmatter，返回 (标题, 标签名列表, 正文内容)。"""
    text = _decode_text_bytes(raw_bytes).replace("\r\n", "\n").replace("\r", "\n")
    default_title = (fallback_title or "").strip()[:200] or DEFAULT_NOTE_TITLE

    if not text.startswith("---\n"):
        return default_title, [], text

    lines = text.split("\n")
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        return default_title, [], text

    yaml_text = "\n".join(lines[1:end_idx])
    try:
        meta = yaml.safe_load(yaml_text)
    except yaml.YAMLError:
        return default_title, [], text

    if not isinstance(meta, dict):
        return default_title, [], text

    raw_title = meta.get("title")
    if raw_title is not None and not isinstance(raw_title, (dict, list)):
        parsed_title = str(raw_title).strip()[:200]
    else:
        parsed_title = ""
    title = parsed_title or default_title

    raw_tags = meta.get("tags")
    tag_names: list[str] = []
    if isinstance(raw_tags, (list, tuple)):
        for item in raw_tags:
            if item is not None and not isinstance(item, (dict, list)):
                cleaned = str(item).strip()[:50].strip()
                if cleaned:
                    tag_names.append(cleaned)
    elif isinstance(raw_tags, str):
        for item in raw_tags.split(","):
            cleaned = item.strip()[:50].strip()
            if cleaned:
                tag_names.append(cleaned)

    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return title, tag_names, body


def _decode_zip_filename(info: zipfile.ZipInfo) -> str:
    """解码 ZIP 条目文件名：无 0x800 时优先严格尝试 UTF-8 再回退 GBK，并保留原始字节以兼容含 0x5C 低字节的 GBK 路径。"""
    filename = info.filename
    orig = getattr(info, "orig_filename", None)
    # 若 0x7075 Unicode Path Extra Field 覆盖了 info.filename，则直接使用 info.filename；
    # 否则优先取未经过 _sanitize_filename 替换 `\` 与截断 `\x00` 的 orig_filename。
    has_faithful_orig = (
        isinstance(orig, str)
        and orig.split("\x00", 1)[0].replace("\\", "/") == filename
    )
    raw_name = orig if has_faithful_orig else filename

    if (info.flag_bits & 0x800) != 0 or not has_faithful_orig:
        return raw_name

    try:
        raw_bytes = raw_name.encode("cp437")
    except UnicodeEncodeError:
        return raw_name

    for encoding in ("utf-8", "gbk"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_name


def _validate_zip_member_safety(decoded_name: str, info: zipfile.ZipInfo, zip_label: str) -> list[str] | None:
    """严格拦截 symlink、绝对路径、盘符与 `..` 穿越；忽略目录与 `__MACOSX`/隐藏条目。

    返回清洗后的非空路径段列表；若该条目应被静默忽略则返回 None。
    """
    # 拦截 symlink (POSIX S_IFLNK = 0o120000)
    unix_mode = (info.external_attr >> 16) & 0o170000
    if unix_mode == 0o120000:
        raise ValidationError({"files": f"压缩包 {zip_label} 包含不允许的符号链接"})

    if "\x00" in decoded_name:
        raise ValidationError({"files": f"压缩包 {zip_label} 包含非法空字符路径"})

    if decoded_name.startswith(("/", "\\")) or _DRIVE_PREFIX_RE.match(decoded_name):
        raise ValidationError({"files": f"压缩包 {zip_label} 包含不允许的绝对路径：{decoded_name}"})

    raw_parts = re.split(r"[/\\]+", decoded_name)
    for part in raw_parts:
        if part == "..":
            raise ValidationError({"files": f"压缩包 {zip_label} 检测到路径穿越片段：{decoded_name}"})

    # 基于完整解码后的路径判断是否目录条目，避免含 0x5C 低字节的 GBK 文件名被误判为目录
    if decoded_name.endswith(("/", "\\")):
        return None

    clean_parts = [part for part in raw_parts if part and part != "."]
    if not clean_parts:
        return None

    # 静默忽略 macOS 元数据目录及隐藏文件
    if any(part == "__MACOSX" or part.startswith(".") for part in clean_parts):
        return None

    return clean_parts


class _ImportContext:
    """单次批量导入事务内缓存与创建上下文（避免重复查询用户分类与标签）。"""

    def __init__(self, user, base_category: Category | None, base_depth: int) -> None:
        self.user = user
        self.base_category = base_category
        self.base_depth = base_depth
        self.created_notes: list[Note] = []
        self.imported_records: list[dict] = []
        self.skipped_count = 0
        self.errors: list[dict] = []

        self.tag_cache: dict[str, Tag] = {
            tag.name.casefold(): tag
            for tag in Tag.objects.filter(owner=user)
        }
        self.category_cache: dict[tuple[int | None, str], Category] = {
            (cat.parent_id, cat.name.casefold()): cat
            for cat in Category.objects.filter(owner=user)
        }

    def resolve_tags(self, tag_names: list[str]) -> list[Tag]:
        """按同用户大小写不敏感原则复用或新建标签。"""
        resolved: list[Tag] = []
        seen_keys: set[str] = set()
        for raw_name in tag_names:
            name = (raw_name or "").strip()[:50].strip()
            if not name:
                continue
            key = name.casefold()
            if key in seen_keys:
                continue
            seen_keys.add(key)

            tag_obj = self.tag_cache.get(key)
            if tag_obj is None:
                tag_obj = Tag.objects.create(owner=self.user, name=name)
                self.tag_cache[key] = tag_obj
            resolved.append(tag_obj)
        return resolved

    def resolve_category_path(self, dir_parts: list[str]) -> Category | None:
        """按子目录层级复用或创建分类树，严格保证总深度 <= MAX_CATEGORY_DEPTH。"""
        cleaned_dirs: list[str] = []
        for part in dir_parts:
            cleaned = part.strip()[:64].strip()
            if cleaned:
                cleaned_dirs.append(cleaned)
        if self.base_depth + len(cleaned_dirs) > MAX_CATEGORY_DEPTH:
            raise ValidationError(
                {"files": f"导入目录层级超过分类最大 {MAX_CATEGORY_DEPTH} 层限制"}
            )

        current = self.base_category
        for seg_name in cleaned_dirs:
            parent_id = current.id if current is not None else None
            cache_key = (parent_id, seg_name.casefold())
            existing = self.category_cache.get(cache_key)
            if existing is None:
                existing = Category.objects.create(
                    owner=self.user,
                    parent=current,
                    name=seg_name,
                )
                self.category_cache[cache_key] = existing
            current = existing
        return current

    def create_note(
        self,
        *,
        title: str,
        content: str,
        category: Category | None,
        tag_names: list[str],
        source_file: str,
    ) -> None:
        """创建单篇笔记、绑定标签并记录导入明细。"""
        note = Note(
            owner=self.user,
            category=category,
            title=title[:200] or DEFAULT_NOTE_TITLE,
            content=content,
        )
        apply_note_content_hash(note, force=True)
        note.save()
        if tag_names:
            note.tags.set(self.resolve_tags(tag_names))

        self.created_notes.append(note)
        self.imported_records.append(
            {
                "id": note.id,
                "title": note.title,
                "category_id": note.category_id,
                "source_file": source_file,
            }
        )


def _import_markdown_bytes(
    ctx: _ImportContext,
    raw_bytes: bytes,
    *,
    filename: str,
    category: Category | None,
    source_file: str,
) -> None:
    """导入单个 Markdown 字节内容为笔记。"""
    fallback_title = Path(filename).stem
    title, tag_names, body = _parse_markdown_document(raw_bytes, fallback_title)
    ctx.create_note(
        title=title,
        content=body,
        category=category,
        tag_names=tag_names,
        source_file=source_file,
    )


def _import_pdf_bytes(ctx: _ImportContext, raw_bytes: bytes, *, filename: str) -> None:
    """使用 pypdf 逐页提取 PDF 文本创建笔记；纯扫描无文本时计入 skipped 与 errors。"""
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        if reader.is_encrypted:
            decrypt_res = reader.decrypt("")
            if decrypt_res == 0:
                ctx.skipped_count += 1
                ctx.errors.append(
                    {"file": filename, "reason": "PDF 已加密，无法提取文本内容"}
                )
                return

        page_chunks: list[str] = []
        for page in reader.pages:
            extracted = (page.extract_text() or "").strip()
            if extracted:
                page_chunks.append(extracted)
    except (PyPdfError, ValueError, TypeError, KeyError, IndexError, OSError, UnicodeDecodeError):
        ctx.skipped_count += 1
        ctx.errors.append(
            {"file": filename, "reason": "PDF 解析失败或文件已损坏"}
        )
        return

    if not page_chunks:
        ctx.skipped_count += 1
        ctx.errors.append(
            {
                "file": filename,
                "reason": "未检测到可提取文本（可能为纯扫描图片 PDF）",
            }
        )
        return

    title = Path(filename).stem.strip()[:200] or DEFAULT_NOTE_TITLE
    content = "\n\n".join(page_chunks)
    ctx.create_note(
        title=title,
        content=content,
        category=ctx.base_category,
        tag_names=[],
        source_file=filename,
    )


def _import_zip_bytes(ctx: _ImportContext, raw_bytes: bytes, *, zip_filename: str) -> None:
    """解析 ZIP 压缩包并按子目录映射分类树，严格防护 Zip Bomb 与路径穿越。"""
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r")
    except zipfile.BadZipFile as exc:
        raise ValidationError({"files": f"无效的 ZIP 压缩包：{zip_filename}"}) from exc

    with zf_ctx as zf:
        infolist = zf.infolist()
        if len(infolist) > MAX_ZIP_RAW_INFOLIST:
            raise ValidationError(
                {"files": f"压缩包 {zip_filename} 条目总数过多，疑似 Zip Bomb"}
            )

        effective_entries = 0
        declared_bytes = 0
        actual_bytes = 0

        for info in infolist:
            decoded_name = _decode_zip_filename(info)
            clean_parts = _validate_zip_member_safety(decoded_name, info, zip_filename)
            if clean_parts is None:
                continue

            effective_entries += 1
            if effective_entries > MAX_ZIP_ENTRIES:
                raise ValidationError(
                    {
                        "files": (
                            f"压缩包 {zip_filename} 有效条目数超过 {MAX_ZIP_ENTRIES} 条限制"
                        )
                    }
                )

            declared_bytes += max(0, info.file_size)
            if declared_bytes > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise ValidationError(
                    {"files": f"压缩包 {zip_filename} 解压总体积超过 30MB 限制"}
                )

            # 按块读取真实解压流并实时累计字节，防止伪造 ZipInfo.file_size 绕过限制
            chunks: list[bytes] = []
            try:
                with zf.open(info, mode="r") as member_fp:
                    while True:
                        chunk = member_fp.read(ZIP_READ_CHUNK_SIZE)
                        if not chunk:
                            break
                        actual_bytes += len(chunk)
                        if actual_bytes > MAX_ZIP_UNCOMPRESSED_BYTES:
                            raise ValidationError(
                                {
                                    "files": (
                                        f"压缩包 {zip_filename} 实际解压总体积超过 30MB 限制"
                                    )
                                }
                            )
                        chunks.append(chunk)
            except ValidationError:
                raise
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
                raise ValidationError(
                    {"files": f"压缩包 {zip_filename} 内文件损坏或受密码保护"}
                ) from exc

            member_path = "/".join(clean_parts)
            member_name = clean_parts[-1]
            ext = Path(member_name).suffix.lower()
            if ext != ".md":
                ctx.skipped_count += 1
                ctx.errors.append(
                    {
                        "file": f"{zip_filename}:{member_path}",
                        "reason": "ZIP 导入仅支持 .md 文件，已跳过非 Markdown 条目",
                    }
                )
                continue

            target_category = ctx.resolve_category_path(clean_parts[:-1])
            _import_markdown_bytes(
                ctx,
                b"".join(chunks),
                filename=member_name,
                category=target_category,
                source_file=member_path,
            )


def import_notes_batch(
    user,
    *,
    uploaded_files: list,
    raw_category=None,
) -> tuple[int, dict]:
    """批量导入 .md/.zip/.pdf 文件并在事务内联动 M4 双链与内容哈希。"""
    if not uploaded_files:
        raise ValidationError({"files": "请至少上传一个 .md、.zip 或 .pdf 文件"})

    max_file_size = getattr(settings, "MAX_ATTACHMENT_SIZE", 10 * 1024 * 1024)
    limit_mb = max(1, max_file_size // (1024 * 1024))

    validated_uploads: list[tuple[str, str, bytes]] = []
    for uploaded in uploaded_files:
        clean_name = _clean_upload_filename(getattr(uploaded, "name", ""))
        ext = Path(clean_name).suffix.lower()
        if ext not in SUPPORTED_IMPORT_EXTENSIONS:
            raise ValidationError(
                {"files": f"不支持的文件格式：{clean_name}（仅支持 .md/.zip/.pdf）"}
            )
        file_size = getattr(uploaded, "size", 0) or 0
        if file_size <= 0:
            raise ValidationError({"files": f"上传文件不能为空：{clean_name}"})
        if file_size > max_file_size:
            raise ValidationError(
                {"files": f"文件 {clean_name} 大小超过 {limit_mb}MB 限制"}
            )

        uploaded.seek(0)
        raw_bytes = uploaded.read()
        if not raw_bytes:
            raise ValidationError({"files": f"上传文件不能为空：{clean_name}"})
        if len(raw_bytes) > max_file_size:
            raise ValidationError(
                {"files": f"文件 {clean_name} 大小超过 {limit_mb}MB 限制"}
            )
        validated_uploads.append((clean_name, ext, raw_bytes))

    with transaction.atomic():
        base_category, base_depth = _parse_optional_category(user, raw_category)
        ctx = _ImportContext(user, base_category, base_depth)

        for clean_name, ext, raw_bytes in validated_uploads:
            if ext == ".md":
                _import_markdown_bytes(
                    ctx,
                    raw_bytes,
                    filename=clean_name,
                    category=ctx.base_category,
                    source_file=clean_name,
                )
            elif ext == ".pdf":
                _import_pdf_bytes(ctx, raw_bytes, filename=clean_name)
            elif ext == ".zip":
                _import_zip_bytes(ctx, raw_bytes, zip_filename=clean_name)

        # 全部落库后再逐篇同步双链与悬空入链，确保同批导入互链即时连通
        for note in ctx.created_notes:
            sync_note_links(note)
        for note in ctx.created_notes:
            resolve_dangling_links(note)

    http_status = 201 if ctx.imported_records else 200
    payload = {
        "imported_count": len(ctx.imported_records),
        "skipped_count": ctx.skipped_count,
        "notes": ctx.imported_records,
        "errors": ctx.errors,
    }
    return http_status, payload
