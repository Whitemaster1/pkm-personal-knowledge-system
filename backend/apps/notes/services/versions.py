"""笔记历史版本自动快照、行级 Diff 对比与事务级可逆回滚服务。"""

import difflib

from django.db import transaction
from django.db.models import Max
from rest_framework.generics import get_object_or_404

from apps.notes.models import (
    DEFAULT_NOTE_TITLE,
    NOTE_MAX_VERSIONS,
    Note,
    NoteVersion,
    compute_note_content_hash,
)
from apps.notes.services.links import (
    resolve_dangling_links,
    sync_note_links,
    unbind_mismatched_target_links,
)


def _prune_old_versions(note_id: int, max_versions: int = NOTE_MAX_VERSIONS) -> int:
    """在事务内淘汰超出上限的最旧历史版本，保留最新 max_versions 条。"""
    excess_ids = list(
        NoteVersion.objects.filter(note_id=note_id)
        .order_by("-version_number", "-id")
        .values_list("id", flat=True)[max_versions:]
    )
    if not excess_ids:
        return 0
    deleted_count, _ = NoteVersion.objects.filter(id__in=excess_ids).delete()
    return deleted_count


def record_note_version_on_update(
    note: Note,
    *,
    old_title: str,
    old_content: str,
    old_content_hash: str,
    change_summary: str = "内容更新",
) -> NoteVersion | None:
    """笔记更新后按规范化内容哈希判定是否生成快照（仅标题或正文实际变化时建版）。

    若为该笔记首次建版且更新前已有非空正文或非默认标题，先补留「初始版本」作为 v1，
    再写入当前新版本 v2；若新建空笔记首次写入内容则直接生成 v1。
    """
    norm_old_title = (old_title or "").strip() or DEFAULT_NOTE_TITLE
    norm_old_content = old_content or ""
    effective_old_hash = compute_note_content_hash(
        norm_old_title,
        norm_old_content,
    )

    norm_new_title = (note.title or "").strip() or DEFAULT_NOTE_TITLE
    norm_new_content = note.content or ""
    new_hash = compute_note_content_hash(
        norm_new_title,
        norm_new_content,
    )

    if new_hash == effective_old_hash:
        return None

    with transaction.atomic():
        # 单表无外连接行锁，串行化同一笔记的并发版本号自增
        locked_note = Note.objects.select_for_update().get(pk=note.pk)
        latest_ver = NoteVersion.objects.filter(note_id=locked_note.pk).aggregate(
            max_ver=Max("version_number")
        )["max_ver"]

        if latest_ver is None:
            had_meaningful_initial = bool(norm_old_content) or (
                norm_old_title != DEFAULT_NOTE_TITLE
            )
            if had_meaningful_initial:
                NoteVersion.objects.create(
                    note=locked_note,
                    version_number=1,
                    title=norm_old_title,
                    content=norm_old_content,
                    content_hash=effective_old_hash,
                    change_summary="初始版本",
                )
                next_version = 2
            else:
                next_version = 1
        else:
            next_version = latest_ver + 1

        created = NoteVersion.objects.create(
            note=locked_note,
            version_number=next_version,
            title=norm_new_title,
            content=norm_new_content,
            content_hash=new_hash,
            change_summary=(change_summary or "内容更新")[:120],
        )
        _prune_old_versions(locked_note.pk)
        return created


def build_version_diff(old_content: str, new_content: str) -> tuple[list[dict], dict]:
    """基于标准库 difflib.SequenceMatcher 生成 1-based 纯文本行级 Diff。

    对比方向：old_content 为历史版本正文，new_content 为当前笔记最新正文。
    replace 操作拆分为先 delete（历史行）再 insert（当前行）。
    """
    norm_old = (old_content or "").replace("\r\n", "\n").replace("\r", "\n")
    norm_new = (new_content or "").replace("\r\n", "\n").replace("\r", "\n")
    old_lines = norm_old.splitlines()
    new_lines = norm_new.splitlines()

    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    diff_lines: list[dict] = []
    added = 0
    removed = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                diff_lines.append(
                    {
                        "type": "equal",
                        "text": old_lines[i1 + offset],
                        "old_line": i1 + offset + 1,
                        "new_line": j1 + offset + 1,
                    }
                )
        elif tag == "delete":
            for idx in range(i1, i2):
                diff_lines.append(
                    {
                        "type": "delete",
                        "text": old_lines[idx],
                        "old_line": idx + 1,
                        "new_line": None,
                    }
                )
                removed += 1
        elif tag == "insert":
            for idx in range(j1, j2):
                diff_lines.append(
                    {
                        "type": "insert",
                        "text": new_lines[idx],
                        "old_line": None,
                        "new_line": idx + 1,
                    }
                )
                added += 1
        elif tag == "replace":
            for idx in range(i1, i2):
                diff_lines.append(
                    {
                        "type": "delete",
                        "text": old_lines[idx],
                        "old_line": idx + 1,
                        "new_line": None,
                    }
                )
                removed += 1
            for idx in range(j1, j2):
                diff_lines.append(
                    {
                        "type": "insert",
                        "text": new_lines[idx],
                        "old_line": None,
                        "new_line": idx + 1,
                    }
                )
                added += 1

    return diff_lines, {"added": added, "removed": removed}


def restore_note_version(user, note_id: int, version_id: int) -> Note:
    """在事务行锁内可逆回滚笔记至指定历史版本，并同步 M4 双向链接。"""
    with transaction.atomic():
        locked_note = get_object_or_404(
            Note.objects.select_for_update(),
            pk=note_id,
            owner=user,
            is_deleted=False,
        )
        target_version = get_object_or_404(
            NoteVersion,
            pk=version_id,
            note=locked_note,
        )

        # 提前读取目标版本字段，避免后续淘汰操作影响目标行
        target_ver_num = target_version.version_number
        target_title = (target_version.title or "").strip() or DEFAULT_NOTE_TITLE
        target_content = target_version.content or ""

        old_title_norm = (locked_note.title or "").strip() or DEFAULT_NOTE_TITLE
        old_content = locked_note.content or ""
        current_hash = compute_note_content_hash(
            old_title_norm,
            old_content,
        )

        latest_version = (
            NoteVersion.objects.filter(note=locked_note)
            .order_by("-version_number", "-id")
            .first()
        )
        latest_ver_num = latest_version.version_number if latest_version else 0

        needs_backup = (
            latest_version is None
            or latest_version.content_hash != current_hash
            or ((latest_version.title or "").strip() or DEFAULT_NOTE_TITLE)
            != old_title_norm
            or (latest_version.content or "") != old_content
        )

        if needs_backup:
            latest_ver_num += 1
            NoteVersion.objects.create(
                note=locked_note,
                version_number=latest_ver_num,
                title=old_title_norm,
                content=old_content,
                content_hash=current_hash,
                change_summary="回滚前自动备份",
            )

        locked_note.title = target_title
        locked_note.content = target_content
        locked_note.save()

        restore_ver_num = latest_ver_num + 1
        NoteVersion.objects.create(
            note=locked_note,
            version_number=restore_ver_num,
            title=locked_note.title,
            content=locked_note.content,
            content_hash=locked_note.content_hash,
            change_summary=f"从版本 v{target_ver_num} 恢复"[:120],
        )
        _prune_old_versions(locked_note.pk)

        # 先解绑不再匹配新标题的旧入链，再重建出链并接回匹配新标题的悬空入链
        unbind_mismatched_target_links(locked_note)
        sync_note_links(locked_note)
        resolve_dangling_links(locked_note)

    return Note.objects.select_related("category").prefetch_related("tags").get(
        pk=locked_note.pk
    )
