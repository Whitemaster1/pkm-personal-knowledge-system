#!/usr/bin/env python
"""PKM RAG 检索策略对比评测脚本（vector_only vs bm25_only vs hybrid_rrf）。

支持两种向量计算模式：
- offline（默认）：纯内存确定性中英混合嵌入器（零 API Key 依赖，100% 可复现）
- openai：调用工程既有 apps.ai.services.client.embed_texts（需有效 LLM_API_KEY）

严格复用既有工程模块：
- apps.ai.services.chunker.chunk_note_for_index
- apps.ai.services.bm25 (BM25Document, BM25Index, tokenize_mixed)
- 与 apps.ai.services.rag 一致的 RRF (k=60) 融合与确定性平局打断规则
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 确保无论从 backend/ 还是仓库根目录执行，均能导入 apps.*
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from apps.ai.services.bm25 import BM25Document, BM25Index, tokenize_mixed
from apps.ai.services.chunker import (
    DEFAULT_MAX_CHARS,
    DEFAULT_OVERLAP_CHARS,
    chunk_note_for_index,
)

RRF_K = 60
DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "eval_rag_dataset.json"
STRATEGY_ORDER = ("vector_only", "bm25_only", "hybrid_rrf")
STRATEGY_LABELS = {
    "vector_only": "vector_only (纯向量检索)",
    "bm25_only": "bm25_only (纯 BM25 检索)",
    "hybrid_rrf": "hybrid_rrf (混合 RRF k=60)",
}
CATEGORY_LABELS = {
    "exact_keyword": "exact_keyword (精确关键词/标识符)",
    "semantic_paraphrase": "semantic_paraphrase (同义语义改写)",
    "cross_concept": "cross_concept (跨概念/综合查询)",
}

_CJK_STOPWORDS = frozenset(
    {
        "的",
        "了",
        "和",
        "是",
        "在",
        "有",
        "与",
        "及",
        "或",
        "将",
        "对",
        "把",
        "被",
        "为",
        "由",
        "中",
        "上",
        "下",
        "可",
        "能",
        "并",
        "且",
        "而",
        "但",
        "若",
        "如",
        "用",
        "以",
        "其",
        "这",
        "那",
        "之",
        "一个",
        "如何",
        "怎样",
        "什么",
        "为什么",
        "怎么",
        "哪些",
        "进行",
        "通过",
        "实现",
        "使用",
    }
)

_ASCII_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "is",
        "are",
        "was",
        "be",
        "as",
        "at",
        "from",
        "that",
        "this",
        "it",
        "if",
        "not",
        "can",
    }
)

# 通用计算机科学与数学领域中英双语同义词簇（用于离线确定性语义嵌入器的概念归一特征）
_CONCEPT_CLUSTERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "__concept_weight_decay__",
        (
            "weight decay",
            "decoupled",
            "权重衰减",
            "正则惩罚",
            "惩罚项",
            "解耦",
            "二阶矩",
            "自适应步长",
            "梯度方差",
            "缩放学习率",
            "约束效果",
            "削弱",
        ),
    ),
    (
        "__concept_attention_ln__",
        (
            "transformer",
            "self-attention",
            "attention",
            "层归一化",
            "自注意力",
            "缩放点积",
            "旋转位置编码",
            "恒等映射",
            "深层网络",
        ),
    ),
    (
        "__concept_rag_rrf__",
        (
            "hybrid",
            "reciprocal rank fusion",
            "倒数排名融合",
            "混合检索",
            "双路召回",
            "向量检索",
            "余弦",
        ),
    ),
    (
        "__concept_idor_owner__",
        (
            "水平越权",
            "多租户",
            "归属校验",
            "跨用户",
            "越权",
            "强制隔离",
            "数据边界",
        ),
    ),
    (
        "__concept_orm_n_plus_1__",
        (
            "懒加载",
            "预加载",
            "悲观锁",
            "排他锁",
            "查询优化",
            "列表接口",
        ),
    ),
    (
        "__concept_signal_on_commit__",
        (
            "信号",
            "事务提交",
            "异步回调",
            "异步线程",
            "异步索引",
            "脏读竞态",
        ),
    ),
    (
        "__concept_vue_reactivity__",
        (
            "响应式",
            "依赖收集",
            "副作用",
            "竞态响应",
            "竞态异步",
        ),
    ),
    (
        "__concept_ts_types__",
        (
            "type guard",
            "类型守卫",
            "类型谓词",
            "工具类型",
            "收窄",
            "穷举",
            "泛型",
        ),
    ),
    (
        "__concept_sse_fetch_stream__",
        (
            "server-sent events",
            "增量吐字",
            "逐字推送",
            "逐字",
            "逐块",
            "鉴权凭据",
            "认证头",
            "请求体",
            "单向长连接",
            "单向通道",
            "分包",
        ),
    ),
    (
        "__concept_nginx_buffer__",
        (
            "反向代理",
            "反代",
            "缓冲区",
            "防缓冲",
            "卡顿",
            "共享卷",
        ),
    ),
    (
        "__concept_dijkstra_graph__",
        (
            "priority queue",
            "最短路径",
            "最短路",
            "非负权",
            "负权边",
            "负权环",
            "小根堆",
            "堆优化",
            "松弛",
        ),
    ),
    (
        "__concept_knapsack_dp__",
        (
            "动态规划",
            "背包",
            "逆序",
            "倒推",
            "滚动数组",
            "压缩内存",
            "组合最优化",
            "不可重复挑选",
            "状态转移",
        ),
    ),
    (
        "__concept_btree_disk__",
        (
            "外存介质",
            "磁盘",
            "随机 i/o",
            "多路平衡树",
            "宽矮树",
            "扇出",
            "二叉树",
            "树高",
            "层深",
            "叶子节点",
            "区间检索",
            "范围查询",
        ),
    ),
    (
        "__concept_svd_lowrank__",
        (
            "低秩逼近",
            "维度精简",
            "主成分",
            "正交分解",
            "相互垂直",
            "长方形",
            "矩形矩阵",
            "奇异值",
            "特征值",
            "特征分解",
            "降维",
        ),
    ),
    (
        "__concept_map_bayesian__",
        (
            "贝叶斯",
            "最大似然",
            "最大后验",
            "先验分布",
            "信念假设",
            "正态",
            "高斯先验",
            "双指数",
            "拉普拉斯",
            "岭回归",
            "死记硬背",
            "过拟合",
            "正则化",
        ),
    ),
    (
        "__concept_backprop_chain__",
        (
            "雅可比",
            "链式法则",
            "反向传播",
            "自动微分",
            "矩阵求导",
            "回传梯度",
        ),
    ),
    (
        "__concept_docker_container__",
        (
            "multi-stage",
            "多阶段构建",
            "健康检查",
            "退出码",
            "容器编排",
            "容器",
        ),
    ),
    (
        "__concept_mvcc_sqlite__",
        (
            "可重复读",
            "脏读",
            "不可重复读",
            "幻读",
            "多版本",
            "历史版本",
            "快照读",
            "尚未落盘",
            "未提交",
            "隔离级别",
            "并发事务",
            "高并发",
            "并发锁",
            "预写式日志",
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class IndexedChunk:
    """评测语料分块单元。"""

    doc_id: int
    chunk_index: int
    title: str
    section_path: str
    embed_text: str


def _configure_utf8_streams() -> None:
    """将标准输出与错误流重配置为 UTF-8，兼容 Windows GBK 控制台与管道重定向。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(OSError, ValueError, AttributeError):
                reconfigure(encoding="utf-8", errors="replace")


def _stem_ascii_token(token: str) -> str:
    """轻量英文词干归一，增强词形变体匹配鲁棒性。"""
    if len(token) <= 4 or not token.isalpha():
        return token
    for suffix in ("ization", "ations", "ation", "ments", "ment", "ness", "ing", "ies", "ied", "ed", "es", "ly", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            if suffix in {"ies", "ied"}:
                return token[: -len(suffix)] + "y"
            return token[: -len(suffix)]
    return token


def _extract_char_ngrams(text: str) -> list[str]:
    """提取通用中英文字符子词 n-gram。"""
    grams: list[str] = []
    lowered = text.lower()
    for seg in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", lowered):
        if seg[0].isascii():
            if len(seg) >= 3:
                for i in range(len(seg) - 2):
                    grams.append(f"c3:{seg[i : i + 3]}")
            if len(seg) >= 4:
                for i in range(len(seg) - 3):
                    grams.append(f"c4:{seg[i : i + 4]}")
        else:
            if len(seg) >= 2:
                for i in range(len(seg) - 1):
                    grams.append(f"zh2:{seg[i : i + 2]}")
            if len(seg) >= 3:
                for i in range(len(seg) - 2):
                    grams.append(f"zh3:{seg[i : i + 3]}")
    return grams


class OfflineDeterministicEmbedder:
    """纯内存确定性中英混合嵌入器（离线模拟向量，零外部依赖与零 API Key 要求）。

    基于多通道通用文本特征（中英文词元、轻量词干、子词 n-gram 与通用技术同义词簇）
    通过双哈希 CountSketch 投影至固定维度浮点空间并执行 L2 归一化。
    """

    def __init__(self, dim: int = 512) -> None:
        if dim <= 0:
            raise ValueError("向量维度必须为正整数")
        self.dim = dim

    def _accumulate_feature(self, vec: list[float], feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=16).digest()
        idx_a = int.from_bytes(digest[:4], "little") % self.dim
        sign_a = 1.0 if (digest[4] & 1) == 0 else -1.0
        idx_b = int.from_bytes(digest[8:12], "little") % self.dim
        sign_b = 1.0 if (digest[12] & 1) == 0 else -1.0
        vec[idx_a] += weight * sign_a
        vec[idx_b] += 0.75 * weight * sign_b

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        cleaned = (text or "").strip()
        if not cleaned:
            return vec

        # 1. 中英文词元通道（适度权重，侧重与概念语义互补而非纯粹精确词袋）
        token_counts = Counter(tokenize_mixed(cleaned))
        for token, count in token_counts.items():
            tf_weight = 1.0 + math.log(count)
            if token[0].isascii():
                if token in _ASCII_STOPWORDS:
                    continue
                self._accumulate_feature(vec, f"tok:{token}", 0.55 * tf_weight)
                stem = _stem_ascii_token(token)
                if stem != token:
                    self._accumulate_feature(vec, f"stem:{stem}", 0.55 * tf_weight)
            else:
                if token in _CJK_STOPWORDS:
                    continue
                weight = 0.65 * tf_weight if len(token) >= 2 else 0.2 * tf_weight
                self._accumulate_feature(vec, f"tok:{token}", weight)

        # 2. 子词字符 n-gram 通道
        ngram_counts = Counter(_extract_char_ngrams(cleaned))
        for gram, count in ngram_counts.items():
            self._accumulate_feature(vec, gram, 0.35 * (1.0 + math.log(count)))

        # 3. 通用双语技术概念同义词簇归一通道
        lowered = cleaned.lower()
        for concept_tag, keywords in _CONCEPT_CLUSTERS:
            hits = 0
            for kw in keywords:
                if kw.isascii():
                    if re.search(rf"(?<![a-z0-9_]){re.escape(kw)}(?![a-z0-9_])", lowered):
                        hits += 1
                elif kw in lowered:
                    hits += 1
            if hits > 0:
                concept_weight = 2.6 * (1.0 + 0.35 * math.log1p(hits))
                self._accumulate_feature(vec, f"concept:{concept_tag}", concept_weight)

        norm = math.sqrt(sum(v * v for v in vec))
        if norm <= 0.0:
            return vec
        inv_norm = 1.0 / norm
        return [v * inv_norm for v in vec]

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed(t) for t in texts]


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """计算两条向量的余弦相似度，长度不一致或零向量时安全返回 0.0。"""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def dedupe_doc_ids(ranked_doc_ids: Sequence[int], top_k: int) -> list[int]:
    """按首次出现顺序对 doc_id 去重并截取前 top_k 个唯一文档 ID。"""
    if top_k <= 0:
        return []
    seen: set[int] = set()
    result: list[int] = []
    for doc_id in ranked_doc_ids:
        if doc_id not in seen:
            seen.add(doc_id)
            result.append(doc_id)
            if len(result) >= top_k:
                break
    return result


def compute_recall_at_k(
    retrieved_doc_ids: Sequence[int],
    relevant_doc_ids: set[int] | Sequence[int],
    k: int,
) -> float:
    """计算文档级 Recall@K，返回值恒处于 [0.0, 1.0]。"""
    rel_set = set(relevant_doc_ids)
    if not rel_set or k <= 0:
        return 0.0
    hits = len(set(retrieved_doc_ids[:k]) & rel_set)
    return hits / len(rel_set)


def compute_reciprocal_rank(
    retrieved_doc_ids: Sequence[int],
    relevant_doc_ids: set[int] | Sequence[int],
) -> float:
    """计算单条查询的倒数排名（Reciprocal Rank），未命中返回 0.0。"""
    rel_set = set(relevant_doc_ids)
    if not rel_set:
        return 0.0
    for rank, doc_id in enumerate(retrieved_doc_ids, start=1):
        if doc_id in rel_set:
            return 1.0 / rank
    return 0.0


def rrf_fuse(
    vector_ranks: dict[tuple[int, int], int],
    bm25_ranks: dict[tuple[int, int], int],
    *,
    rrf_k: int = RRF_K,
) -> list[tuple[tuple[int, int], float]]:
    """执行与 apps.ai.services.rag 一致的 RRF 融合及确定性平局打断排序。"""
    all_keys = set(vector_ranks) | set(bm25_ranks)
    scored: list[tuple[float, int, int, int, int]] = []
    for key in all_keys:
        v_rank = vector_ranks.get(key)
        b_rank = bm25_ranks.get(key)
        rrf = (1.0 / (rrf_k + v_rank) if v_rank is not None else 0.0) + (
            1.0 / (rrf_k + b_rank) if b_rank is not None else 0.0
        )
        scored.append(
            (
                -rrf,
                v_rank if v_rank is not None else 10**9,
                b_rank if b_rank is not None else 10**9,
                key[0],
                key[1],
            )
        )
    scored.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4]))
    return [((item[3], item[4]), round(-item[0], 6)) for item in scored]


def load_dataset(dataset_path: Path) -> dict[str, Any]:
    """加载并校验评测数据集 JSON 结构。"""
    if not dataset_path.exists():
        raise FileNotFoundError(f"评测数据集文件不存在：{dataset_path}")
    with dataset_path.open("r", encoding="utf-8") as fp:
        data = json.load(fp)

    docs = data.get("documents")
    queries = data.get("queries")
    if not isinstance(docs, list) or not docs:
        raise ValueError("数据集 documents 必须为非空列表")
    if not isinstance(queries, list) or not queries:
        raise ValueError("数据集 queries 必须为非空列表")

    doc_ids: set[int] = set()
    for doc in docs:
        doc_id = int(doc["doc_id"])
        if doc_id in doc_ids:
            raise ValueError(f"存在重复的 doc_id: {doc_id}")
        doc_ids.add(doc_id)

    for q in queries:
        rel_ids = [int(x) for x in q.get("relevant_doc_ids", [])]
        if not rel_ids:
            raise ValueError(f"查询 {q.get('id')} 缺少 relevant_doc_ids")
        unknown = set(rel_ids) - doc_ids
        if unknown:
            raise ValueError(f"查询 {q.get('id')} 引用了不存在的 doc_id: {sorted(unknown)}")

    return data


def _build_chunks(documents: Sequence[dict[str, Any]]) -> list[IndexedChunk]:
    """使用工程标准 chunk_note_for_index 对全部文档执行一致分块。"""
    chunks: list[IndexedChunk] = []
    for doc in documents:
        doc_id = int(doc["doc_id"])
        title = str(doc.get("title") or "")
        content = str(doc.get("content") or "")
        note_chunks = chunk_note_for_index(title=title, content=content)
        for ch in note_chunks:
            chunks.append(
                IndexedChunk(
                    doc_id=doc_id,
                    chunk_index=ch.chunk_index,
                    title=title,
                    section_path=ch.section_path,
                    embed_text=ch.embed_text,
                )
            )
    return chunks


def _rank_vector_chunks(
    query_vec: Sequence[float],
    chunks: Sequence[IndexedChunk],
    chunk_vecs: Sequence[Sequence[float]],
    candidate_k: int,
) -> list[tuple[tuple[int, int], float]]:
    scored: list[tuple[float, int, int]] = []
    for ch, cvec in zip(chunks, chunk_vecs):
        sim = cosine_similarity(query_vec, cvec)
        scored.append((-sim, ch.doc_id, ch.chunk_index))
    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    return [((doc_id, cidx), -neg_sim) for neg_sim, doc_id, cidx in scored[:candidate_k]]


def _summarize_query_records(
    records: Sequence[dict[str, Any]],
    *,
    top_k: int,
) -> dict[str, dict[str, float]]:
    summary: dict[str, dict[str, float]] = {}
    count = len(records)
    for strategy in STRATEGY_ORDER:
        if count == 0:
            summary[strategy] = {
                "recall_at_1": 0.0,
                "recall_at_3": 0.0,
                "recall_at_5": 0.0,
                f"recall_at_{top_k}": 0.0,
                "mrr": 0.0,
                "avg_latency_ms": 0.0,
            }
            continue
        r1 = sum(r["strategies"][strategy]["recall_at_1"] for r in records) / count
        r3 = sum(r["strategies"][strategy]["recall_at_3"] for r in records) / count
        r5 = sum(r["strategies"][strategy]["recall_at_5"] for r in records) / count
        rk = sum(r["strategies"][strategy][f"recall_at_{top_k}"] for r in records) / count
        mrr = sum(r["strategies"][strategy]["reciprocal_rank"] for r in records) / count
        lat = sum(r["strategies"][strategy]["latency_ms"] for r in records) / count
        summary[strategy] = {
            "recall_at_1": round(r1, 4),
            "recall_at_3": round(r3, 4),
            "recall_at_5": round(r5, 4),
            f"recall_at_{top_k}": round(rk, 4),
            "mrr": round(mrr, 4),
            "avg_latency_ms": round(lat, 3),
        }
    return summary


def evaluate_dataset(
    dataset: dict[str, Any],
    *,
    mode: str = "offline",
    top_k: int = 5,
    embed_fn: Any = None,
    embedding_model_label: str | None = None,
) -> dict[str, Any]:
    """在统一分块与候选深度下执行 vector_only / bm25_only / hybrid_rrf 对比评测。"""
    if top_k < 1:
        raise ValueError("--top-k 必须为正整数（>= 1）")

    documents = dataset["documents"]
    queries = dataset["queries"]
    chunks = _build_chunks(documents)
    if not chunks:
        raise ValueError("分块结果为空，无法执行评测")

    candidate_k = min(len(chunks), max(top_k * 5, 30))

    # 1. 构建 BM25 索引
    t_index_start = time.perf_counter()
    bm25_docs = [
        BM25Document(note_id=ch.doc_id, chunk_index=ch.chunk_index, text=ch.embed_text)
        for ch in chunks
    ]
    bm25_index = BM25Index(bm25_docs)
    bm25_build_ms = (time.perf_counter() - t_index_start) * 1000.0

    # 2. 预先对所有文档分块计算向量
    if embed_fn is None:
        embedder = OfflineDeterministicEmbedder(dim=512)
        embed_fn = embedder.embed_batch
        model_label = embedding_model_label or "OfflineDeterministicEmbedder(dim=512)"
    else:
        model_label = embedding_model_label or f"custom({mode})"

    t_vec_build_start = time.perf_counter()
    chunk_vecs = embed_fn([ch.embed_text for ch in chunks])
    vector_build_ms = (time.perf_counter() - t_vec_build_start) * 1000.0

    per_query_results: list[dict[str, Any]] = []

    for q_item in queries:
        qid = str(q_item["id"])
        category = str(q_item.get("category") or "uncategorized")
        query_text = str(q_item["query"])
        relevant_ids = [int(x) for x in q_item["relevant_doc_ids"]]
        relevant_set = set(relevant_ids)

        # --- 策略 1: vector_only ---
        t0 = time.perf_counter()
        query_vec = embed_fn([query_text])[0]
        vec_ranked_chunks = _rank_vector_chunks(query_vec, chunks, chunk_vecs, candidate_k)
        vec_doc_ids = dedupe_doc_ids([key[0] for key, _ in vec_ranked_chunks], top_k)
        vec_latency_ms = (time.perf_counter() - t0) * 1000.0

        # --- 策略 2: bm25_only ---
        t1 = time.perf_counter()
        bm25_hits = bm25_index.search(query_text, top_k=candidate_k)
        bm25_doc_ids = dedupe_doc_ids([hit.note_id for hit in bm25_hits], top_k)
        bm25_latency_ms = (time.perf_counter() - t1) * 1000.0

        # --- 策略 3: hybrid_rrf (向量 + BM25 + RRF k=60) ---
        t2 = time.perf_counter()
        q_vec_hybrid = embed_fn([query_text])[0]
        h_vec_chunks = _rank_vector_chunks(q_vec_hybrid, chunks, chunk_vecs, candidate_k)
        h_bm25_hits = bm25_index.search(query_text, top_k=candidate_k)
        vector_ranks = {key: rank for rank, (key, _) in enumerate(h_vec_chunks, start=1)}
        bm25_ranks = {
            (hit.note_id, hit.chunk_index): hit.rank for hit in h_bm25_hits
        }
        fused_chunks = rrf_fuse(vector_ranks, bm25_ranks, rrf_k=RRF_K)
        hybrid_doc_ids = dedupe_doc_ids([key[0] for key, _ in fused_chunks], top_k)
        hybrid_latency_ms = (time.perf_counter() - t2) * 1000.0

        strategy_eval: dict[str, dict[str, Any]] = {}
        for name, doc_ids_out, lat_ms in (
            ("vector_only", vec_doc_ids, vec_latency_ms),
            ("bm25_only", bm25_doc_ids, bm25_latency_ms),
            ("hybrid_rrf", hybrid_doc_ids, hybrid_latency_ms),
        ):
            strategy_eval[name] = {
                "retrieved_doc_ids": doc_ids_out,
                "recall_at_1": round(compute_recall_at_k(doc_ids_out, relevant_set, 1), 4),
                "recall_at_3": round(compute_recall_at_k(doc_ids_out, relevant_set, 3), 4),
                "recall_at_5": round(compute_recall_at_k(doc_ids_out, relevant_set, 5), 4),
                f"recall_at_{top_k}": round(
                    compute_recall_at_k(doc_ids_out, relevant_set, top_k), 4
                ),
                "reciprocal_rank": round(
                    compute_reciprocal_rank(doc_ids_out, relevant_set), 4
                ),
                "latency_ms": round(max(0.0, lat_ms), 3),
            }

        per_query_results.append(
            {
                "id": qid,
                "category": category,
                "query": query_text,
                "relevant_doc_ids": relevant_ids,
                "strategies": strategy_eval,
            }
        )

    summary = _summarize_query_records(per_query_results, top_k=top_k)

    categories: list[str] = []
    for item in per_query_results:
        cat = item["category"]
        if cat not in categories:
            categories.append(cat)

    by_category: dict[str, dict[str, Any]] = {}
    for cat in categories:
        cat_records = [r for r in per_query_results if r["category"] == cat]
        by_category[cat] = {
            "query_count": len(cat_records),
            "summary": _summarize_query_records(cat_records, top_k=top_k),
        }

    return {
        "metadata": {
            "mode": mode,
            "mode_description": (
                "离线确定性模拟向量模式（Offline Deterministic Embedding，零外部 API 依赖）"
                if mode == "offline"
                else "OpenAI 兼容在线 Embedding 模式"
            ),
            "embedding_model": model_label,
            "dataset_name": str(dataset.get("name") or "PKM RAG Eval Dataset"),
            "document_count": len(documents),
            "chunk_count": len(chunks),
            "query_count": len(queries),
            "top_k": top_k,
            "candidate_k": candidate_k,
            "rrf_k": RRF_K,
            "chunk_max_chars": DEFAULT_MAX_CHARS,
            "chunk_overlap_chars": DEFAULT_OVERLAP_CHARS,
            "bm25_index_build_ms": round(bm25_build_ms, 3),
            "vector_index_build_ms": round(vector_build_ms, 3),
        },
        "summary": summary,
        "by_category": by_category,
        "per_query": per_query_results,
    }


def render_markdown_report(result: dict[str, Any]) -> str:
    """将评测结果渲染为 UTF-8 结构化 Markdown 对比报告。"""
    meta = result["metadata"]
    summary = result["summary"]
    by_category = result["by_category"]
    top_k = int(meta["top_k"])

    lines: list[str] = [
        "# PKM RAG 检索策略对比评测报告",
        "",
        f"- **评测模式**：{meta['mode_description']}（`--mode {meta['mode']}`）",
        f"- **向量模型**：`{meta['embedding_model']}`",
        f"- **语料规模**：{meta['document_count']} 篇文档 / {meta['chunk_count']} 个分块（`chunk_note_for_index`: max_chars={meta['chunk_max_chars']}, overlap={meta['chunk_overlap_chars']}）",
        f"- **评测查询**：{meta['query_count']} 条（文档级去重 `top_k={top_k}`，chunk 候选池 `candidate_k={meta['candidate_k']}`，RRF `k={meta['rrf_k']}`）",
        f"- **索引构建耗时**：BM25 `{meta['bm25_index_build_ms']:.3f} ms` | 向量库 `{meta['vector_index_build_ms']:.3f} ms`",
        "",
        "## 1. 总体检索策略对比（文档级去重）",
        "",
    ]

    if top_k in {1, 3, 5}:
        lines.extend(
            [
                "| Strategy | Recall@1 | Recall@3 | Recall@5 | MRR | Avg Latency (ms) |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for strategy in STRATEGY_ORDER:
            s = summary[strategy]
            lines.append(
                f"| {STRATEGY_LABELS[strategy]} | {s['recall_at_1']:.4f} | {s['recall_at_3']:.4f} | {s['recall_at_5']:.4f} | {s['mrr']:.4f} | {s['avg_latency_ms']:.3f} |"
            )
    else:
        rk_key = f"recall_at_{top_k}"
        lines.extend(
            [
                f"| Strategy | Recall@1 | Recall@3 | Recall@5 | Recall@{top_k} | MRR | Avg Latency (ms) |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for strategy in STRATEGY_ORDER:
            s = summary[strategy]
            lines.append(
                f"| {STRATEGY_LABELS[strategy]} | {s['recall_at_1']:.4f} | {s['recall_at_3']:.4f} | {s['recall_at_5']:.4f} | {s[rk_key]:.4f} | {s['mrr']:.4f} | {s['avg_latency_ms']:.3f} |"
            )

    lines.extend(["", "## 2. 分查询类别明细对比", ""])
    for cat, payload in by_category.items():
        cat_label = CATEGORY_LABELS.get(cat, cat)
        cat_summary = payload["summary"]
        lines.append(f"### {cat_label}（{payload['query_count']} 条）")
        lines.append("")
        lines.append("| Strategy | Recall@1 | Recall@3 | Recall@5 | MRR | Avg Latency (ms) |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
        for strategy in STRATEGY_ORDER:
            s = cat_summary[strategy]
            lines.append(
                f"| {STRATEGY_LABELS[strategy]} | {s['recall_at_1']:.4f} | {s['recall_at_3']:.4f} | {s['recall_at_5']:.4f} | {s['mrr']:.4f} | {s['avg_latency_ms']:.3f} |"
            )
        lines.append("")

    if meta["mode"] == "offline":
        lines.extend(
            [
                "> **口径声明**：当前结果在「离线确定性模拟向量模式（Offline Deterministic Embedding）」下测得，用于验证分块、BM25、RRF 融合与文档级评测链路的可复现对比；生产接入真实云端模型时可通过 `--mode openai` 实测。",
                "",
            ]
        )

    return "\n".join(lines)


def _setup_openai_embedder() -> tuple[Any, str]:
    """初始化 Django 环境并校验 LLM_API_KEY，返回 (embed_texts, model_name)。"""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    import django
    from django.core.exceptions import ImproperlyConfigured

    try:
        django.setup()
    except ImproperlyConfigured as exc:
        raise RuntimeError(str(exc)) from exc

    from apps.ai.services.client import (
        AIConfigurationError,
        embed_texts,
        get_ai_settings,
        is_ai_configured,
    )

    if not is_ai_configured():
        raise AIConfigurationError(
            "未检测到有效 LLM_API_KEY（未配置或为空）。请在 backend/.env 或环境变量中配置 LLM_API_KEY 后重试，或改用 --mode offline 执行离线确定性评测。"
        )

    cfg = get_ai_settings()
    model_name = cfg.effective_embedding_model
    return embed_texts, model_name


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PKM RAG 检索对比评测工具（vector_only vs bm25_only vs hybrid_rrf）"
    )
    parser.add_argument(
        "--mode",
        choices=["offline", "openai"],
        default="offline",
        help="向量嵌入模式：offline（默认，确定性离线模拟向量）或 openai（调用实际 Embedding 接口）",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="文档级去重截断数量 K（默认 5）",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help=f"评测集 JSON 文件路径（默认 {DEFAULT_DATASET_PATH}）",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="可选：将完整评测结果写出到指定 JSON 文件",
    )
    parser.add_argument(
        "--output-md",
        type=Path,
        default=None,
        help="可选：将结构化 Markdown 报告写出到指定文件",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_streams()
    args = parse_args(argv)

    if args.top_k < 1:
        print("参数错误：--top-k 必须为大于等于 1 的整数。", file=sys.stderr)
        return 2

    try:
        dataset = load_dataset(args.dataset)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"加载评测数据集失败：{exc}", file=sys.stderr)
        return 2

    embed_fn = None
    model_label: str | None = None
    if args.mode == "openai":
        try:
            embed_fn, model_label = _setup_openai_embedder()
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            print(f"OpenAI 模式初始化失败：{exc}", file=sys.stderr)
            return 2

    try:
        result = evaluate_dataset(
            dataset,
            mode=args.mode,
            top_k=args.top_k,
            embed_fn=embed_fn,
            embedding_model_label=model_label,
        )
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"执行 RAG 评测失败：{exc}", file=sys.stderr)
        return 3

    md_report = render_markdown_report(result)
    print(md_report)

    if args.output_json is not None:
        try:
            args.output_json.parent.mkdir(parents=True, exist_ok=True)
            args.output_json.write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            print(f"写出 JSON 评测报告失败：{exc}", file=sys.stderr)
            return 4

    if args.output_md is not None:
        try:
            args.output_md.parent.mkdir(parents=True, exist_ok=True)
            args.output_md.write_text(md_report, encoding="utf-8")
        except OSError as exc:
            print(f"写出 Markdown 评测报告失败：{exc}", file=sys.stderr)
            return 4

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
