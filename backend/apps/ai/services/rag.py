"""混合检索（ChromaDB 向量 + BM25 + RRF k=60）与 SSE / 非流式 RAG 引擎。"""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from rest_framework.exceptions import ValidationError

from apps.ai.models import AIQueryLog
from apps.ai.services.bm25 import BM25Document, search_bm25_chunks
from apps.ai.services.chunker import NoteChunk, chunk_note_for_index
from apps.ai.services.client import (
    AIConfigurationError,
    AIUpstreamError,
    create_chat_completion,
    embed_texts,
    stream_chat_completion,
)
from apps.ai.services.vector_store import query_note_chunks
from apps.notes.models import Category, Note, Tag

_MAX_SQLITE_INT64 = 9_223_372_036_854_775_807
_RRF_K = 60
_MAX_HISTORY_TURNS = 10
_SNIPPET_MAX_CHARS = 240

_SYSTEM_PROMPT = (
    "你是 PKM 个人知识库智能问答助手，请全程使用简体中文回答。\n"
    "请严格依据【参考笔记片段】中的事实作答，不要编造未在片段中出现的信息。\n"
    "当你引用某条片段的内容时，请在对应句子或结论末尾使用方括号角标标注出处编号，例如 [1] 或 [1][2]。\n"
    "如果【参考笔记片段】为空或不足以回答用户问题，请坦诚说明当前知识库检索范围内暂无足够记录，并给出基于已有片段的客观边界。"
)


@dataclass(frozen=True, slots=True)
class RagScope:
    """单次 RAG 检索范围参数。"""

    category: int | str | None
    include_children: bool
    tags: list[int]
    top_k: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "include_children": self.include_children,
            "tags": list(self.tags),
            "top_k": self.top_k,
        }


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """RRF 融合后的高相关引用分块。"""

    citation_index: int
    note_id: int
    note_title: str
    section_path: str
    snippet: str
    content: str
    vector_rank: int | None
    bm25_rank: int | None
    rrf_score: float


def _parse_positive_int(raw: int | str, field: str, message: str) -> int:
    if isinstance(raw, bool):
        raise ValidationError({field: message})
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text.isascii() or not text.isdigit() or len(text) > 20:
            raise ValidationError({field: message})
        val = int(text)
    else:
        raise ValidationError({field: message})

    if val < 1 or val > _MAX_SQLITE_INT64:
        raise ValidationError({field: message})
    return val


def resolve_scoped_notes(
    user,
    *,
    category_raw: int | str | None = None,
    include_children: bool = False,
    tag_ids: Sequence[int] = (),
) -> tuple[list[Note], int | str | None]:
    """校验检索范围参数（分类/标签归属）并返回当前用户的活跃笔记列表。"""
    qs = Note.objects.filter(owner=user, is_deleted=False).order_by("-updated_at", "-id")

    scope_category: int | str | None = None
    if category_raw is None or (isinstance(category_raw, str) and not category_raw.strip()):
        scope_category = None
    elif (isinstance(category_raw, int) and not isinstance(category_raw, bool) and category_raw == 0) or (
        isinstance(category_raw, str)
        and category_raw.strip().lower() in {"unclassified", "null", "0"}
    ):
        qs = qs.filter(category__isnull=True)
        scope_category = "unclassified"
    else:
        cat_id = _parse_positive_int(
            category_raw,
            "category",
            "category 参数必须为正整数或 unclassified/null/0",
        )
        pairs = list(
            Category.objects.filter(owner=user).values_list("id", "parent_id")
        )
        owned_ids: set[int] = set()
        children_map: dict[int, list[int]] = {}
        for cid, pid in pairs:
            owned_ids.add(cid)
            if pid is not None:
                children_map.setdefault(pid, []).append(cid)

        if cat_id not in owned_ids:
            raise ValidationError({"category": "指定的分类不存在或无权访问"})

        if not include_children:
            qs = qs.filter(category_id=cat_id)
        else:
            visited: set[int] = {cat_id}
            queue: deque[int] = deque([cat_id])
            while queue:
                curr_id = queue.popleft()
                for child_id in children_map.get(curr_id, ()):
                    if child_id not in visited:
                        visited.add(child_id)
                        queue.append(child_id)
            qs = qs.filter(category_id__in=visited)

        scope_category = cat_id

    unique_tags = list(dict.fromkeys(int(tid) for tid in tag_ids))
    if unique_tags:
        owned_tag_count = Tag.objects.filter(owner=user, id__in=unique_tags).count()
        if owned_tag_count != len(unique_tags):
            raise ValidationError({"tags": "存在无效或无权访问的标签"})
        qs = qs.filter(tags__id__in=unique_tags).distinct()

    return list(qs), scope_category


def _make_snippet(content: str, max_chars: int = _SNIPPET_MAX_CHARS) -> str:
    collapsed = " ".join((content or "").split())
    if len(collapsed) <= max_chars:
        return collapsed
    return f"{collapsed[:max_chars]}..."


def retrieve_hybrid_chunks(
    *,
    user,
    question: str,
    scope: RagScope,
    scoped_notes: Sequence[Note],
) -> tuple[list[RetrievedChunk], int]:
    """执行向量检索 + 纯 Python BM25 检索，并通过 RRF(k=60) 融合排序。"""
    t0 = time.perf_counter()
    if not scoped_notes:
        return [], 0

    chunk_lookup: dict[tuple[int, int], tuple[Note, NoteChunk]] = {}
    bm25_docs: list[BM25Document] = []
    scoped_note_ids: list[int] = []

    for note in scoped_notes:
        scoped_note_ids.append(note.id)
        note_chunks = chunk_note_for_index(
            title=note.title or "",
            content=note.content or "",
        )
        for chunk in note_chunks:
            chunk_lookup[(note.id, chunk.chunk_index)] = (note, chunk)
            bm25_docs.append(
                BM25Document(
                    note_id=note.id,
                    chunk_index=chunk.chunk_index,
                    text=chunk.embed_text,
                )
            )

    if not chunk_lookup:
        retrieval_ms = max(0, int((time.perf_counter() - t0) * 1000))
        return [], retrieval_ms

    candidate_k = max(scope.top_k * 3, 20)

    # 1. BM25 关键词检索
    bm25_hits = search_bm25_chunks(bm25_docs, question, top_k=candidate_k)
    bm25_ranks: dict[tuple[int, int], int] = {
        (hit.note_id, hit.chunk_index): hit.rank for hit in bm25_hits
    }

    # 2. ChromaDB 向量语义检索（强制 owner_id 隔离）
    try:
        query_vecs = embed_texts([question], user=user)
    except AIConfigurationError as exc:
        raise AIUpstreamError(str(exc)) from exc

    query_vec = query_vecs[0] if query_vecs else []
    vector_hits = query_note_chunks(
        owner_id=user.id,
        query_embedding=query_vec,
        top_k=candidate_k,
        note_ids=scoped_note_ids,
    )
    vector_ranks: dict[tuple[int, int], int] = {}
    for hit in vector_hits:
        key = (hit.note_id, hit.chunk_index)
        if key in chunk_lookup and key not in vector_ranks:
            vector_ranks[key] = len(vector_ranks) + 1

    # 3. RRF (k = 60) 融合排序
    all_keys = set(vector_ranks) | set(bm25_ranks)
    scored_keys: list[tuple[float, int, int, tuple[int, int]]] = []
    for key in all_keys:
        v_rank = vector_ranks.get(key)
        b_rank = bm25_ranks.get(key)
        rrf = (1.0 / (_RRF_K + v_rank) if v_rank is not None else 0.0) + (
            1.0 / (_RRF_K + b_rank) if b_rank is not None else 0.0
        )
        scored_keys.append(
            (
                -rrf,
                v_rank if v_rank is not None else 10**9,
                b_rank if b_rank is not None else 10**9,
                key,
            )
        )

    scored_keys.sort(key=lambda item: (item[0], item[1], item[2], item[3][0], item[3][1]))

    results: list[RetrievedChunk] = []
    for idx, (neg_rrf, _v_sort, _b_sort, key) in enumerate(
        scored_keys[: scope.top_k], start=1
    ):
        note, chunk = chunk_lookup[key]
        results.append(
            RetrievedChunk(
                citation_index=idx,
                note_id=note.id,
                note_title=note.title,
                section_path=chunk.section_path,
                snippet=_make_snippet(chunk.content),
                content=chunk.content,
                vector_rank=vector_ranks.get(key),
                bm25_rank=bm25_ranks.get(key),
                rrf_score=round(-neg_rrf, 6),
            )
        )

    retrieval_ms = max(0, int((time.perf_counter() - t0) * 1000))
    return results, retrieval_ms


def trim_history(
    history: Sequence[dict[str, str]],
    *,
    max_turns: int = _MAX_HISTORY_TURNS,
) -> list[dict[str, str]]:
    """截断对话历史，仅保留最近 max_turns 轮（2 * max_turns 条消息）。"""
    if not history or max_turns <= 0:
        return []
    limit = max_turns * 2
    return [
        {"role": str(item["role"]), "content": str(item["content"])}
        for item in history[-limit:]
    ]


def build_rag_messages(
    question: str,
    chunks: Sequence[RetrievedChunk],
    history: Sequence[dict[str, str]],
) -> list[dict[str, str]]:
    """组装 System Prompt、截断后的多轮 history 及带编号参考片段。"""
    messages: list[dict[str, str]] = [{"role": "system", "content": _SYSTEM_PROMPT}]
    messages.extend(trim_history(history))

    if chunks:
        context_blocks = []
        for item in chunks:
            sec_label = item.section_path or "正文"
            context_blocks.append(
                f"[{item.citation_index}] 标题：{item.note_title}｜章节：{sec_label}\n{item.content}"
            )
        context_text = "\n\n---\n\n".join(context_blocks)
    else:
        context_text = "（当前检索范围内暂无匹配的笔记片段）"

    user_prompt = f"【参考笔记片段】\n{context_text}\n\n【用户问题】\n{question}"
    messages.append({"role": "user", "content": user_prompt})
    return messages


def _serialize_trace_chunks(chunks: Sequence[RetrievedChunk]) -> list[dict[str, Any]]:
    return [
        {
            "citation_index": c.citation_index,
            "note_id": c.note_id,
            "note_title": c.note_title,
            "section_path": c.section_path,
            "snippet": c.snippet,
            "vector_rank": c.vector_rank,
            "bm25_rank": c.bm25_rank,
            "rrf_score": c.rrf_score,
        }
        for c in chunks
    ]


def _serialize_citations(chunks: Sequence[RetrievedChunk]) -> list[dict[str, Any]]:
    return [
        {
            "index": c.citation_index,
            "note_id": c.note_id,
            "note_title": c.note_title,
            "section_path": c.section_path,
        }
        for c in chunks
    ]


def format_sse_event(event: str, payload: dict[str, Any]) -> str:
    """格式化标准 SSE 事件帧。"""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def stream_rag_answer(
    *,
    user,
    question: str,
    history: Sequence[dict[str, str]],
    scope: RagScope,
    scoped_notes: Sequence[Note],
) -> Iterator[str]:
    """流式执行混合检索与回答生成，依次输出 trace -> delta... -> done（或 error）。"""
    req_start = time.perf_counter()
    try:
        chunks, retrieval_ms = retrieve_hybrid_chunks(
            user=user,
            question=question,
            scope=scope,
            scoped_notes=scoped_notes,
        )
        trace_chunks = _serialize_trace_chunks(chunks)
        citations = _serialize_citations(chunks)
        scope_dict = scope.to_dict()

        yield format_sse_event(
            "trace",
            {
                "retrieval_ms": retrieval_ms,
                "scope": scope_dict,
                "chunks": trace_chunks,
            },
        )

        messages = build_rag_messages(question, chunks, history)
        model_name, delta_iter = stream_chat_completion(messages, user=user)

        answer_parts: list[str] = []
        for delta_text in delta_iter:
            answer_parts.append(delta_text)
            yield format_sse_event("delta", {"content": delta_text})

        full_answer = "".join(answer_parts)
        latency_ms = max(0, int((time.perf_counter() - req_start) * 1000))

        log = AIQueryLog.objects.create(
            owner=user,
            question=question,
            answer=full_answer,
            scope_json=scope_dict,
            retrieved_chunks=trace_chunks,
            citations=citations,
            model_name=model_name,
            latency_ms=latency_ms,
            retrieval_ms=retrieval_ms,
            feedback=AIQueryLog.FEEDBACK_NONE,
        )

        yield format_sse_event(
            "done",
            {
                "log_id": log.id,
                "answer": full_answer,
                "citations": citations,
                "latency_ms": latency_ms,
                "retrieval_ms": retrieval_ms,
                "model_name": model_name,
            },
        )
    except (AIUpstreamError, AIConfigurationError) as exc:
        yield format_sse_event(
            "error",
            {
                "detail": str(exc) or "AI 模型服务调用失败，请稍后重试",
                "code": "ai_upstream_error",
            },
        )
    except Exception as exc:  # noqa: BLE001 - 流式生成器内需兜底转化为 SSE error 事件
        yield format_sse_event(
            "error",
            {
                "detail": str(exc) or "AI 问答处理发生未知错误",
                "code": "ai_upstream_error",
            },
        )


def run_rag_answer(
    *,
    user,
    question: str,
    history: Sequence[dict[str, str]],
    scope: RagScope,
    scoped_notes: Sequence[Note],
) -> dict[str, Any]:
    """非流式执行混合检索与回答生成，落库 AIQueryLog 并返回完整响应字典。"""
    req_start = time.perf_counter()
    chunks, retrieval_ms = retrieve_hybrid_chunks(
        user=user,
        question=question,
        scope=scope,
        scoped_notes=scoped_notes,
    )
    trace_chunks = _serialize_trace_chunks(chunks)
    citations = _serialize_citations(chunks)
    scope_dict = scope.to_dict()

    messages = build_rag_messages(question, chunks, history)
    try:
        answer, model_name = create_chat_completion(messages, user=user)
    except AIConfigurationError as exc:
        raise AIUpstreamError(str(exc)) from exc

    latency_ms = max(0, int((time.perf_counter() - req_start) * 1000))
    log = AIQueryLog.objects.create(
        owner=user,
        question=question,
        answer=answer,
        scope_json=scope_dict,
        retrieved_chunks=trace_chunks,
        citations=citations,
        model_name=model_name,
        latency_ms=latency_ms,
        retrieval_ms=retrieval_ms,
        feedback=AIQueryLog.FEEDBACK_NONE,
    )

    return {
        "log_id": log.id,
        "answer": answer,
        "citations": citations,
        "trace": {
            "retrieval_ms": retrieval_ms,
            "scope": scope_dict,
            "chunks": trace_chunks,
        },
        "latency_ms": latency_ms,
        "model_name": model_name,
    }
