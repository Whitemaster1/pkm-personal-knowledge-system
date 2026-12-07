"""ChromaDB 持久化向量存储（按 owner_id 强隔离，兼容 Windows 文件锁释放）。"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import chromadb
from chromadb.api.shared_system_client import SharedSystemClient
from django.conf import settings

from apps.ai.services.chunker import NoteChunk

COLLECTION_NAME = "pkm_note_chunks"

_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.RLock] = {}


@dataclass(frozen=True, slots=True)
class VectorSearchHit:
    """ChromaDB 向量检索单条命中结果。"""

    note_id: int
    chunk_index: int
    section_path: str
    document: str
    distance: float
    vector_rank: int  # 1-based


def _resolve_persist_dir(persist_dir: str | None = None) -> str:
    """运行时动态读取 CHROMA_PERSIST_DIR，支持测试 @override_settings。"""
    raw = persist_dir or getattr(settings, "CHROMA_PERSIST_DIR", "")
    path_str = str(raw or "").strip()
    if not path_str:
        raise RuntimeError("CHROMA_PERSIST_DIR 未配置")
    return os.path.abspath(path_str)


def _get_path_lock(abs_path: str) -> threading.RLock:
    with _LOCKS_GUARD:
        lock = _PATH_LOCKS.get(abs_path)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[abs_path] = lock
        return lock


@contextmanager
def _open_collection(persist_dir: str | None = None) -> Iterator[chromadb.Collection]:
    """以独占路径锁与上下文管理器打开集合，退出时关闭 Client 释放文件句柄。"""
    abs_path = _resolve_persist_dir(persist_dir)
    Path(abs_path).mkdir(parents=True, exist_ok=True)
    lock = _get_path_lock(abs_path)
    with lock, chromadb.PersistentClient(path=abs_path) as client:
        collection = client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        yield collection


def upsert_note_chunks(
    *,
    owner_id: int,
    note_id: int,
    chunks: Sequence[NoteChunk],
    embeddings: Sequence[Sequence[float]],
    persist_dir: str | None = None,
) -> int:
    """先清理该笔记旧向量分块，再写入最新分块（强制携带 owner_id/note_id）。"""
    if len(chunks) != len(embeddings):
        raise ValueError("chunks 与 embeddings 数量不一致")

    oid = int(owner_id)
    nid = int(note_id)

    with _open_collection(persist_dir) as collection:
        collection.delete(
            where={"$and": [{"owner_id": oid}, {"note_id": nid}]}
        )
        if not chunks:
            return 0

        ids = [f"note_{nid}_chunk_{c.chunk_index}" for c in chunks]
        metadatas = [
            {
                "owner_id": oid,
                "note_id": nid,
                "chunk_index": int(c.chunk_index),
                "section_path": (c.section_path or "")[:500],
            }
            for c in chunks
        ]
        documents = [c.content for c in chunks]
        vectors = [[float(v) for v in emb] for emb in embeddings]
        collection.upsert(
            ids=ids,
            embeddings=vectors,
            metadatas=metadatas,
            documents=documents,
        )
        return len(chunks)


def delete_note_chunks(
    *,
    owner_id: int,
    note_id: int,
    persist_dir: str | None = None,
) -> None:
    """按 owner_id + note_id 精准清理单篇笔记在 ChromaDB 中的全部向量分块。"""
    oid = int(owner_id)
    nid = int(note_id)
    with _open_collection(persist_dir) as collection:
        collection.delete(
            where={"$and": [{"owner_id": oid}, {"note_id": nid}]}
        )


def query_note_chunks(
    *,
    owner_id: int,
    query_embedding: Sequence[float],
    top_k: int,
    note_ids: Sequence[int] | None = None,
    persist_dir: str | None = None,
) -> list[VectorSearchHit]:
    """按 owner_id 强隔离检索向量分块；note_ids 为空列表时提前短路返回空结果。"""
    if top_k <= 0 or not query_embedding:
        return []

    oid = int(owner_id)
    if note_ids is not None:
        unique_ids = list(dict.fromkeys(int(nid) for nid in note_ids))
        if not unique_ids:
            return []
        where: dict = {
            "$and": [
                {"owner_id": oid},
                {"note_id": {"$in": unique_ids}},
            ]
        }
    else:
        where = {"owner_id": oid}

    with _open_collection(persist_dir) as collection:
        if collection.count() == 0:
            return []
        res = collection.query(
            query_embeddings=[[float(v) for v in query_embedding]],
            n_results=int(top_k),
            where=where,
            include=["metadatas", "documents", "distances"],
        )

    ids_batch = (res.get("ids") or [[]])[0]
    metas_batch = (res.get("metadatas") or [[]])[0]
    docs_batch = (res.get("documents") or [[]])[0]
    dists_batch = (res.get("distances") or [[]])[0]

    hits: list[VectorSearchHit] = []
    for idx, _doc_id in enumerate(ids_batch):
        meta = metas_batch[idx] if idx < len(metas_batch) and metas_batch[idx] else {}
        if int(meta.get("owner_id", -1)) != oid:
            continue
        doc_text = docs_batch[idx] if idx < len(docs_batch) and docs_batch[idx] else ""
        dist = float(dists_batch[idx]) if idx < len(dists_batch) and dists_batch[idx] is not None else 0.0
        hits.append(
            VectorSearchHit(
                note_id=int(meta["note_id"]),
                chunk_index=int(meta["chunk_index"]),
                section_path=str(meta.get("section_path") or ""),
                document=str(doc_text),
                distance=dist,
                vector_rank=len(hits) + 1,
            )
        )
    return hits


def reset_vector_store_cache() -> None:
    """清理 ChromaDB SharedSystemClient 内存缓存（测试兜底使用）。"""
    SharedSystemClient.clear_system_cache()
