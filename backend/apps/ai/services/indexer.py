"""笔记向量索引状态机执行器（保护 updated_at 乐观锁与并发软删隔离）。"""

from __future__ import annotations

import logging

from apps.ai.services.chunker import chunk_note_for_index
from apps.ai.services.client import embed_texts, is_ai_configured
from apps.ai.services.vector_store import delete_note_chunks, upsert_note_chunks
from apps.notes.models import IndexStatus, Note

logger = logging.getLogger(__name__)


def remove_note_vectors(owner_id: int, note_id: int) -> None:
    """清理指定笔记在 ChromaDB 中的向量分块（不依赖 LLM_API_KEY）。"""
    delete_note_chunks(owner_id=owner_id, note_id=note_id)


def index_note(note_id: int, *, raise_on_error: bool = False) -> tuple[str, str]:
    """为单篇活跃笔记执行分块、向量化与 ChromaDB 写入。

    全程使用 QuerySet.update() 更新 index_status / index_error，
    绝不调用 note.save()，避免信号重入或刷新 updated_at 破坏乐观锁。
    """
    if not is_ai_configured():
        row = (
            Note.objects.filter(pk=note_id)
            .values_list("index_status", "index_error")
            .first()
        )
        if row is not None:
            return str(row[0]), str(row[1])
        return IndexStatus.PENDING, ""

    note = (
        Note.objects.filter(pk=note_id)
        .values("id", "owner_id", "title", "content", "is_deleted")
        .first()
    )
    if note is None:
        return IndexStatus.PENDING, ""

    owner_id = int(note["owner_id"])
    if note["is_deleted"]:
        remove_note_vectors(owner_id, note_id)
        return IndexStatus.PENDING, ""

    updated = Note.objects.filter(pk=note_id, is_deleted=False).update(
        index_status=IndexStatus.PROCESSING,
        index_error="",
    )
    if updated == 0:
        remove_note_vectors(owner_id, note_id)
        return IndexStatus.PENDING, ""

    try:
        chunks = chunk_note_for_index(
            title=str(note["title"] or ""),
            content=str(note["content"] or ""),
        )
        if not chunks:
            remove_note_vectors(owner_id, note_id)
            Note.objects.filter(pk=note_id, is_deleted=False).update(
                index_status=IndexStatus.COMPLETED,
                index_error="",
            )
            return IndexStatus.COMPLETED, ""

        embeddings = embed_texts([chunk.embed_text for chunk in chunks])

        # 调用外部 Embedding 期间可能发生并发软删除或物理删除，写入前强校验
        if not Note.objects.filter(pk=note_id, is_deleted=False).exists():
            remove_note_vectors(owner_id, note_id)
            return IndexStatus.PENDING, ""

        upsert_note_chunks(
            owner_id=owner_id,
            note_id=note_id,
            chunks=chunks,
            embeddings=embeddings,
        )

        # 写入向量后再次复核是否被并发删除，防止脏向量残留
        if not Note.objects.filter(pk=note_id, is_deleted=False).exists():
            remove_note_vectors(owner_id, note_id)
            return IndexStatus.PENDING, ""

        Note.objects.filter(pk=note_id, is_deleted=False).update(
            index_status=IndexStatus.COMPLETED,
            index_error="",
        )
        return IndexStatus.COMPLETED, ""
    except Exception as exc:
        err_msg = str(exc)[:1000]
        logger.warning("索引笔记 %s 失败: %s", note_id, err_msg)
        Note.objects.filter(pk=note_id, is_deleted=False).update(
            index_status=IndexStatus.FAILED,
            index_error=err_msg,
        )
        if raise_on_error:
            raise
        return IndexStatus.FAILED, err_msg
