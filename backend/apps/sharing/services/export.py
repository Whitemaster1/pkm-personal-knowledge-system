"""单篇 Markdown（含 YAML Frontmatter）与分类树 ZIP 导出服务。"""

import io
import re
import zipfile
from collections import defaultdict, deque
from urllib.parse import quote

import yaml
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from apps.notes.models import Category, Note
from apps.sharing.services.share import parse_int64_pk

_MAX_INT64 = 9_223_372_036_854_775_807
_MAX_INT_STR_LEN = 128
_INVALID_FILENAME_CHARS_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')
_ASCII_FALLBACK_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_path_segment(raw: str | None, *, fallback: str = "untitled", max_len: int = 100) -> str:
    """清洗文件名或目录段，彻底消除控制字符、斜杠、盘符及 `.`/`..` 穿越风险。"""
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", raw or "").strip()
    cleaned = cleaned.strip(". ")
    if not cleaned or cleaned in {".", ".."} or ".." in cleaned.split("/"):
        cleaned = fallback
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].strip(". ") or fallback
    return cleaned


def build_content_disposition(filename: str, *, fallback_stem: str = "export") -> str:
    """生成符合 RFC 5987 的安全 Content-Disposition 附件头（含 ASCII 回退与 UTF-8 编码）。"""
    safe_name = _INVALID_FILENAME_CHARS_RE.sub("_", filename or "").strip()
    if not safe_name or safe_name in {".", ".."}:
        safe_name = f"{fallback_stem}.bin"

    if "." in safe_name:
        stem, ext = safe_name.rsplit(".", 1)
        ext_part = f".{ext}" if ext else ""
    else:
        stem, ext_part = safe_name, ""

    ascii_stem = _ASCII_FALLBACK_RE.sub("_", stem).strip("._") or fallback_stem
    ascii_ext = _ASCII_FALLBACK_RE.sub("", ext_part.lstrip("."))
    ascii_filename = f"{ascii_stem}.{ascii_ext}" if ascii_ext else ascii_stem
    utf8_encoded = quote(safe_name, safe="")
    return f'attachment; filename="{ascii_filename}"; filename*=UTF-8\'\'{utf8_encoded}'


def render_note_markdown_bytes(note: Note) -> bytes:
    """将单篇笔记渲染为带 UTF-8 YAML Frontmatter 的 Markdown 字节流。"""
    dt_field = serializers.DateTimeField()
    frontmatter = {
        "title": note.title,
        "category": note.category.name if note.category is not None else None,
        "tags": [tag.name for tag in note.tags.all()],
        "created_at": dt_field.to_representation(note.created_at),
        "updated_at": dt_field.to_representation(note.updated_at),
    }
    yaml_text = yaml.safe_dump(
        frontmatter,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    markdown_text = f"---\n{yaml_text}\n---\n\n{note.content or ''}"
    return markdown_text.encode("utf-8")


def export_single_note_markdown(user, note_id: int) -> tuple[bytes, str]:
    """导出指定用户的单篇未软删除笔记为 Markdown 字节流与安全文件名。"""
    (parsed_id,) = parse_int64_pk(note_id)
    note = get_object_or_404(
        Note.objects.select_related("category").prefetch_related("tags"),
        pk=parsed_id,
        owner=user,
        is_deleted=False,
    )
    safe_stem = sanitize_path_segment(note.title, fallback="note")
    return render_note_markdown_bytes(note), f"{safe_stem}.md"


def _parse_include_children(raw_value: str | None) -> bool:
    """严格校验 include_children 布尔参数（默认 False），非法返回 400。"""
    if raw_value is None:
        return False
    raw = str(raw_value).strip().lower()
    if not raw:
        return False
    mapping = {"true": True, "1": True, "false": False, "0": False}
    if raw in mapping:
        return mapping[raw]
    raise ValidationError(
        {"include_children": "include_children 参数必须为合法的布尔值（true/false/1/0）"}
    )


def _parse_category_filter(raw_value: str | None) -> tuple[str, int | None]:
    """解析 ZIP 导出 category 参数，返回 (模式, 分类ID)。

    模式取值：'all' | 'unclassified' | 'category'
    """
    if raw_value is None:
        return "all", None
    raw = str(raw_value).strip()
    if not raw:
        return "all", None
    if raw.lower() in {"unclassified", "null", "0"}:
        return "unclassified", None

    if len(raw) > _MAX_INT_STR_LEN:
        raise ValidationError({"category": "category 参数格式非法或长度过长"})
    if not raw.isascii() or not raw.isdigit():
        raise ValidationError(
            {"category": "category 参数必须为正整数或 unclassified/null/0"}
        )
    digits = raw.lstrip("0")
    if not digits:
        return "unclassified", None
    if len(digits) > 19:
        raise ValidationError({"category": "category 参数超出允许的整数范围"})
    cat_id = int(digits)
    if cat_id <= 0 or cat_id > _MAX_INT64:
        raise ValidationError({"category": "category 参数超出允许的整数范围"})
    return "category", cat_id


def export_notes_zip(
    user,
    *,
    category_raw: str | None = None,
    include_children_raw: str | None = None,
) -> tuple[bytes, str]:
    """按分类树目录结构打包当前用户未软删除笔记为内存 ZIP 文件。"""
    include_children = _parse_include_children(include_children_raw)
    mode, cat_id = _parse_category_filter(category_raw)

    all_categories = list(Category.objects.filter(owner=user).order_by("order", "id"))
    cat_map: dict[int, Category] = {cat.id: cat for cat in all_categories}
    children_map: dict[int, list[int]] = defaultdict(list)
    for cat in all_categories:
        if cat.parent_id is not None:
            children_map[cat.parent_id].append(cat.id)

    def _get_category_segments(cid: int) -> list[str]:
        segments: list[str] = []
        visited: set[int] = set()
        curr_id: int | None = cid
        while curr_id is not None and curr_id in cat_map and curr_id not in visited:
            visited.add(curr_id)
            cat_obj = cat_map[curr_id]
            segments.append(sanitize_path_segment(cat_obj.name, fallback="未命名分类"))
            curr_id = cat_obj.parent_id
        segments.reverse()
        return segments or ["未分类"]

    notes_qs = (
        Note.objects.filter(owner=user, is_deleted=False)
        .select_related("category")
        .prefetch_related("tags")
        .order_by("id")
    )

    target_category_ids: list[int] = []
    if mode == "unclassified":
        notes_qs = notes_qs.filter(category__isnull=True)
    elif mode == "category":
        assert cat_id is not None
        if cat_id not in cat_map:
            notes_qs = Note.objects.none()
        else:
            if include_children:
                visited: set[int] = {cat_id}
                queue: deque[int] = deque([cat_id])
                while queue:
                    curr = queue.popleft()
                    target_category_ids.append(curr)
                    for child_id in children_map.get(curr, ()):
                        if child_id not in visited:
                            visited.add(child_id)
                            queue.append(child_id)
            else:
                target_category_ids = [cat_id]
            notes_qs = notes_qs.filter(category_id__in=target_category_ids)
    else:
        target_category_ids = [cat.id for cat in all_categories]

    buffer = io.BytesIO()
    used_file_paths: set[str] = set()
    used_dir_prefixes: set[str] = set()

    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for note in notes_qs:
            if note.category_id is not None and note.category_id in cat_map:
                folder_segments = _get_category_segments(note.category_id)
            else:
                folder_segments = ["未分类"]

            prefix = "/".join(folder_segments)
            for idx in range(1, len(folder_segments) + 1):
                used_dir_prefixes.add("/".join(folder_segments[:idx]).casefold())

            stem = sanitize_path_segment(note.title, fallback="无标题笔记")
            candidate = f"{prefix}/{stem}.md"
            suffix_idx = 1
            while candidate.casefold() in used_file_paths:
                candidate = f"{prefix}/{stem} ({suffix_idx}).md"
                suffix_idx += 1

            used_file_paths.add(candidate.casefold())
            zf.writestr(candidate, render_note_markdown_bytes(note))

        # 为目标范围内的空分类保留目录结构（跳过已有笔记覆盖的目录）
        for cid in target_category_ids:
            dir_segs = _get_category_segments(cid)
            dir_prefix = "/".join(dir_segs)
            if dir_prefix.casefold() not in used_dir_prefixes:
                used_dir_prefixes.add(dir_prefix.casefold())
                zf.writestr(f"{dir_prefix}/", b"")

    stamp = timezone.localtime(timezone.now()).strftime("%Y%m%d-%H%M%S")
    return buffer.getvalue(), f"pkm-export-{stamp}.zip"
