"""语义关联推荐服务（ChromaDB 向量 + BM25 混合排序，无 Key/未向量化自动降级 BM25）。"""

from __future__ import annotations

import logging
from typing import Any

from apps.ai.services.bm25 import BM25Document, search_bm25_chunks
from apps.ai.services.chunker import chunk_note_for_index
from apps.ai.services.client import (
    AIConfigurationError,
    AIUpstreamError,
    embed_texts,
    is_ai_configured,
)
from apps.ai.services.vector_store import query_note_chunks
from apps.notes.models import IndexStatus, Note, NoteLink

logger = logging.getLogger(__name__)

DEFAULT_RELATED_LIMIT = 5
MIN_RELATED_LIMIT = 1
MAX_RELATED_LIMIT = 20
HYBRID_VECTOR_WEIGHT = 0.65
HYBRID_BM25_WEIGHT = 0.35
RELATED_SNIPPET_MAX_CHARS = 180


def _make_related_snippet(text: str, max_chars: int = RELATED_SNIPPET_MAX_CHARS) -> str:
    """折叠空白并截断生成关联推荐摘要片段。"""
    collapsed = " ".join(str(text or "").split())
    if len(collapsed) <= max_chars:
        return collapsed
    return f"{collapsed[:max_chars].rstrip()}..."


def get_related_notes(
    note: Note,
    *,
    user=None,
    limit: int = DEFAULT_RELATED_LIMIT,
) -> dict[str, Any]:
    """返回指定笔记的相关推荐列表，恒返回 200 契约字典（支持自动降级 bm25_fallback）。"""
    resolved_user = user if user is not None else note.owner
    safe_limit = max(MIN_RELATED_LIMIT, min(MAX_RELATED_LIMIT, int(limit)))
    candidates = list(
        Note.objects.filter(owner=resolved_user, is_deleted=False)
        .exclude(pk=note.pk)
        .only("id", "title", "content", "updated_at")
        .order_by("-updated_at", "-id")
    )
    query_text = "\n".join(
        part
        for part in ((note.title or "").strip(), (note.content or "").strip())
        if part
    ).strip()

    if not candidates or not query_text:
        return {
            "note_id": note.id,
            "strategy": "bm25_fallback",
            "items": [],
        }

    # 1. 构建候选分块并计算本地 BM25 分数（同时支撑 hybrid 与 fallback）
    bm25_docs: list[BM25Document] = []
    chunk_text_map: dict[tuple[int, int], str] = {}
    for cand in candidates:
        chunks = chunk_note_for_index(
            title=cand.title or "",
            content=cand.content or "",
        )
        if chunks:
            for chunk in chunks:
                bm25_docs.append(
                    BM25Document(
                        note_id=cand.id,
                        chunk_index=chunk.chunk_index,
                        text=chunk.embed_text,
                    )
                )
                chunk_text_map[(cand.id, chunk.chunk_index)] = chunk.content
        else:
            fallback_text = (cand.title or "").strip()
            if fallback_text:
                bm25_docs.append(
                    BM25Document(
                        note_id=cand.id,
                        chunk_index=0,
                        text=fallback_text,
                    )
                )
                chunk_text_map[(cand.id, 0)] = fallback_text

    raw_bm25_by_note: dict[int, float] = {}
    best_bm25_text: dict[int, str] = {}
    if bm25_docs:
        bm25_hits = search_bm25_chunks(
            bm25_docs,
            query_text,
            top_k=len(bm25_docs),
        )
        for hit in bm25_hits:
            prev = raw_bm25_by_note.get(hit.note_id)
            if prev is None or hit.score > prev:
                raw_bm25_by_note[hit.note_id] = hit.score
                best_bm25_text[hit.note_id] = chunk_text_map.get(
                    (hit.note_id, hit.chunk_index), ""
                )

    max_bm25 = max(raw_bm25_by_note.values(), default=0.0)
    norm_bm25_by_note: dict[int, float] = (
        {nid: score / max_bm25 for nid, score in raw_bm25_by_note.items()}
        if max_bm25 > 0.0
        else {}
    )

    # 2. 条件满足时启用 ChromaDB + BM25 混合推荐，否则静默降级为 bm25_fallback
    strategy = "bm25_fallback"
    vec_sim_by_note: dict[int, float] = {}
    best_vec_text: dict[int, str] = {}

    if is_ai_configured(user=resolved_user) and note.index_status == IndexStatus.COMPLETED:
        try:
            query_vecs = embed_texts([query_text[:4000]], user=resolved_user)
            if query_vecs:
                query_vec = query_vecs[0]
                self_hits = query_note_chunks(
                    owner_id=resolved_user.id,
                    query_embedding=query_vec,
                    top_k=1,
                    note_ids=[note.id],
                )
                if self_hits:
                    cand_hits = query_note_chunks(
                        owner_id=resolved_user.id,
                        query_embedding=query_vec,
                        top_k=max(safe_limit * 5, 30),
                        note_ids=[cand.id for cand in candidates],
                    )
                    for hit in cand_hits:
                        sim = max(0.0, min(1.0, 1.0 - float(hit.distance)))
                        prev = vec_sim_by_note.get(hit.note_id)
                        if prev is None or sim > prev:
                            vec_sim_by_note[hit.note_id] = sim
                            best_vec_text[hit.note_id] = hit.document
                    strategy = "hybrid"
        except (
            AIConfigurationError,
            AIUpstreamError,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
        ) as exc:
            logger.warning(
                "笔记 %s 向量关联检索异常，自动降级为 bm25_fallback: %s",
                note.id,
                exc,
            )
            strategy = "bm25_fallback"
            vec_sim_by_note.clear()
            best_vec_text.clear()

    # 3. 汇总融合评分并按相关性降序排列
    scored_rows: list[tuple[Note, float, str]] = []
    for cand in candidates:
        bm25_score = norm_bm25_by_note.get(cand.id, 0.0)
        if strategy == "hybrid":
            vec_sim = vec_sim_by_note.get(cand.id, 0.0)
            combined = HYBRID_VECTOR_WEIGHT * vec_sim + HYBRID_BM25_WEIGHT * bm25_score
            snippet_source = (
                best_vec_text.get(cand.id)
                or best_bm25_text.get(cand.id)
                or cand.content
                or cand.title
            )
        else:
            combined = bm25_score
            snippet_source = best_bm25_text.get(cand.id) or cand.content or cand.title

        if combined <= 0.0:
            continue
        rounded = round(combined, 4)
        if rounded <= 0.0:
            continue
        scored_rows.append((cand, rounded, _make_related_snippet(snippet_source)))

    scored_rows.sort(
        key=lambda item: (-item[1], -item[0].updated_at.timestamp(), item[0].id)
    )
    top_rows = scored_rows[:safe_limit]

    top_ids = [cand.id for cand, _, _ in top_rows]
    linked_ids = (
        set(
            NoteLink.objects.filter(source=note, target_id__in=top_ids).values_list(
                "target_id", flat=True
            )
        )
        if top_ids
        else set()
    )

    items = [
        {
            "note_id": cand.id,
            "title": cand.title,
            "score": score,
            "snippet": snippet,
            "already_linked": cand.id in linked_ids,
            "updated_at": cand.updated_at,
        }
        for cand, score, snippet in top_rows
    ]

    return {
        "note_id": note.id,
        "strategy": strategy,
        "items": items,
    }
