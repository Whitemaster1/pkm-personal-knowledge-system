"""笔记向量索引状态机执行器（保护 updated_at 乐观锁与并发软删隔离）。"""

from __future__ import annotations

import logging
import time
from typing import Any

from django.db import OperationalError

from apps.ai.services.chunker import chunk_note_for_index
from apps.ai.services.client import embed_texts, is_ai_configured
from apps.ai.services.vector_store import delete_note_chunks, upsert_note_chunks
from apps.notes.models import IndexStatus, Note

logger = logging.getLogger(__name__)

_SQLITE_LOCK_MAX_RETRIES = 5
_SQLITE_LOCK_BASE_DELAY_SECONDS = 0.02


def _run_with_sqlite_lock_retry(fn):
    """遇到 SQLite 瞬时锁表（database table is locked）时执行极短指数退避重试。"""
    for attempt in range(_SQLITE_LOCK_MAX_RETRIES + 1):
        try:
            return fn()
        except OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt >= _SQLITE_LOCK_MAX_RETRIES:
                raise
            time.sleep(_SQLITE_LOCK_BASE_DELAY_SECONDS * (2**attempt))
    return None  # pragma: no cover


def _update_note_index_fields(note_id: int, **fields: Any) -> int:
    """使用 QuerySet.update() 更新索引状态，遇到 SQLite 瞬时锁表时做极短退避重试。"""
    return int(
        _run_with_sqlite_lock_retry(
            lambda: Note.objects.filter(pk=note_id, is_deleted=False).update(**fields)
        )
    )


def _is_note_active(note_id: int) -> bool:
    """检查笔记是否仍存在且未软删除（带瞬时锁表重试）。"""
    return bool(
        _run_with_sqlite_lock_retry(
            lambda: Note.objects.filter(pk=note_id, is_deleted=False).exists()
        )
    )


def remove_note_vectors(owner_id: int, note_id: int) -> None:
    """清理指定笔记在 ChromaDB 中的向量分块（不依赖 LLM_API_KEY）。"""
    delete_note_chunks(owner_id=owner_id, note_id=note_id)


def index_note(note_id: int, *, raise_on_error: bool = False) -> tuple[str, str]:
    """为单篇活跃笔记执行分块、向量化与 ChromaDB 写入。

    全程使用 QuerySet.update() 更新 index_status / index_error，
    绝不调用 note.save()，避免信号重入或刷新 updated_at 破坏乐观锁。
    """
    note = _run_with_sqlite_lock_retry(
        lambda: Note.objects.select_related("owner").filter(pk=note_id).first()
    )
    if note is None:
        return IndexStatus.PENDING, ""

    owner_id = int(note.owner_id)
    if note.is_deleted:
        remove_note_vectors(owner_id, note_id)
        return IndexStatus.PENDING, ""

    if not _run_with_sqlite_lock_retry(lambda: is_ai_configured(user=note.owner)):
        return str(note.index_status), str(note.index_error)

    updated = _update_note_index_fields(
        note_id,
        index_status=IndexStatus.PROCESSING,
        index_error="",
    )
    if updated == 0:
        remove_note_vectors(owner_id, note_id)
        return IndexStatus.PENDING, ""

    try:
        chunks = chunk_note_for_index(
            title=str(note.title or ""),
            content=str(note.content or ""),
        )
        if not chunks:
            remove_note_vectors(owner_id, note_id)
            _update_note_index_fields(
                note_id,
                index_status=IndexStatus.COMPLETED,
                index_error="",
            )
            return IndexStatus.COMPLETED, ""

        embeddings = embed_texts(
            [chunk.embed_text for chunk in chunks],
            user=note.owner,
        )

        # 调用外部 Embedding 期间可能发生并发软删除或物理删除，写入前强校验
        if not _is_note_active(note_id):
            remove_note_vectors(owner_id, note_id)
            return IndexStatus.PENDING, ""

        upsert_note_chunks(
            owner_id=owner_id,
            note_id=note_id,
            chunks=chunks,
            embeddings=embeddings,
        )

        # 写入向量后再次复核是否被并发删除，防止脏向量残留
        if not _is_note_active(note_id):
            remove_note_vectors(owner_id, note_id)
            return IndexStatus.PENDING, ""

        _update_note_index_fields(
            note_id,
            index_status=IndexStatus.COMPLETED,
            index_error="",
        )
        return IndexStatus.COMPLETED, ""
    except Exception as exc:
        err_msg = str(exc)[:1000]
        logger.warning("索引笔记 %s 失败: %s", note_id, err_msg)
        _update_note_index_fields(
            note_id,
            index_status=IndexStatus.FAILED,
            index_error=err_msg,
        )
        if raise_on_error:
            raise
        return IndexStatus.FAILED, err_msg
