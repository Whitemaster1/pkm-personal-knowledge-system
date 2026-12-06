"""回收站列表计算、单篇恢复、彻底物理删除、一键清空与定期清理服务。"""

from datetime import UTC, datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.generics import get_object_or_404

from apps.attachments.models import Attachment
from apps.notes.models import (
    TRASH_RETENTION_DAYS,
    Category,
    Note,
    NoteLink,
    NoteVersion,
)
from apps.notes.services.links import resolve_dangling_links, sync_note_links

_DELETE_CHUNK_SIZE = 500


def calculate_days_remaining(
    deleted_at: datetime | None,
    *,
    now: datetime | None = None,
    retention_days: int = TRASH_RETENTION_DAYS,
) -> int:
    """计算软删除笔记的剩余保留天数（deleted_at 为空时兜底返回保留上限，最小截断为 0）。"""
    if deleted_at is None:
        return max(0, retention_days)

    deleted_utc = (
        timezone.make_aware(deleted_at, UTC)
        if timezone.is_naive(deleted_at)
        else deleted_at.astimezone(UTC)
    )
    ref_now = now or timezone.now()
    now_utc = (
        timezone.make_aware(ref_now, UTC)
        if timezone.is_naive(ref_now)
        else ref_now.astimezone(UTC)
    )
    elapsed_days = max(0, (now_utc - deleted_utc).days)
    return max(0, retention_days - elapsed_days)


def restore_trashed_note(user, note_id) -> Note:
    """在事务行锁内恢复软删除笔记并联动重建 M4 双向链接。

    若原分类已被删除或不再属于当前用户，自动将 category 置空。
    """
    with transaction.atomic():
        locked_note = get_object_or_404(
            Note.objects.select_for_update(),
            pk=note_id,
            owner=user,
            is_deleted=True,
        )

        if (
            locked_note.category_id is not None
            and not Category.objects.filter(
                pk=locked_note.category_id,
                owner=user,
            ).exists()
        ):
            locked_note.category = None

        locked_note.is_deleted = False
        locked_note.deleted_at = None
        locked_note.save(
            update_fields=["is_deleted", "deleted_at", "category", "updated_at"]
        )
        sync_note_links(locked_note)
        resolve_dangling_links(locked_note)

    return Note.objects.select_related("category").prefetch_related("tags").get(
        pk=locked_note.pk
    )


def permanently_delete_trashed_note(user, note_id) -> None:
    """在事务行锁内彻底物理删除单篇软删除笔记（级联清理版本与双链，附件保留置空）。"""
    with transaction.atomic():
        locked_note = get_object_or_404(
            Note.objects.select_for_update(),
            pk=note_id,
            owner=user,
            is_deleted=True,
        )
        locked_note.delete()


def empty_user_trash(user) -> int:
    """分块物理删除当前用户回收站内全部软删除笔记，返回精确被删笔记篇数。"""
    with transaction.atomic():
        note_ids = list(
            Note.objects.select_for_update()
            .filter(owner=user, is_deleted=True)
            .values_list("id", flat=True)
        )
        if not note_ids:
            return 0

        deleted_notes = 0
        for offset in range(0, len(note_ids), _DELETE_CHUNK_SIZE):
            chunk = note_ids[offset : offset + _DELETE_CHUNK_SIZE]
            _, deleted_map = Note.objects.filter(pk__in=chunk).delete()
            deleted_notes += int(deleted_map.get(Note._meta.label, 0))
        return deleted_notes


def purge_expired_trash(
    *,
    days: int = TRASH_RETENTION_DAYS,
    dry_run: bool = False,
    now: datetime | None = None,
) -> dict:
    """清理超过保留期限的软删除笔记（支持 --dry-run 预演统计，排除 deleted_at 为空的数据）。"""
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        raise ValueError("保留天数必须为非负整数")

    ref_now = now or timezone.now()
    cutoff = ref_now - timedelta(days=days)
    expired_qs = Note.objects.filter(
        is_deleted=True,
        deleted_at__isnull=False,
        deleted_at__lte=cutoff,
    )

    if dry_run:
        note_ids = list(expired_qs.order_by("id").values_list("id", flat=True))
        matched_versions = 0
        matched_links = 0
        matched_attachments = 0
        for offset in range(0, len(note_ids), _DELETE_CHUNK_SIZE):
            chunk = note_ids[offset : offset + _DELETE_CHUNK_SIZE]
            matched_versions += NoteVersion.objects.filter(note_id__in=chunk).count()
            matched_links += NoteLink.objects.filter(
                Q(source_id__in=chunk) | Q(target_id__in=chunk)
            ).count()
            matched_attachments += Attachment.objects.filter(note_id__in=chunk).count()
        return {
            "dry_run": True,
            "days": days,
            "cutoff": cutoff,
            "matched_notes": len(note_ids),
            "matched_versions": matched_versions,
            "matched_links": matched_links,
            "matched_attachments": matched_attachments,
            "deleted_notes": 0,
            "deleted_versions": 0,
            "deleted_links": 0,
            "detached_attachments": 0,
        }

    with transaction.atomic():
        note_ids = list(
            expired_qs.select_for_update().order_by("id").values_list("id", flat=True)
        )
        deleted_notes = 0
        deleted_versions = 0
        deleted_links = 0
        detached_attachments = 0

        for offset in range(0, len(note_ids), _DELETE_CHUNK_SIZE):
            chunk = note_ids[offset : offset + _DELETE_CHUNK_SIZE]
            detached_attachments += Attachment.objects.filter(note_id__in=chunk).count()
            _, deleted_map = Note.objects.filter(pk__in=chunk).delete()
            deleted_notes += int(deleted_map.get(Note._meta.label, 0))
            deleted_versions += int(deleted_map.get(NoteVersion._meta.label, 0))
            deleted_links += int(deleted_map.get(NoteLink._meta.label, 0))

    return {
        "dry_run": False,
        "days": days,
        "cutoff": cutoff,
        "matched_notes": len(note_ids),
        "matched_versions": deleted_versions,
        "matched_links": deleted_links,
        "matched_attachments": detached_attachments,
        "deleted_notes": deleted_notes,
        "deleted_versions": deleted_versions,
        "deleted_links": deleted_links,
        "detached_attachments": detached_attachments,
    }
