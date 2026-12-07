"""纯 Python 中英文混合分词与 Okapi BM25 检索实现。"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

_TOKEN_SPAN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")


@dataclass(frozen=True, slots=True)
class BM25Document:
    """BM25 检索语料单元（与 ChromaDB 分块保持 (note_id, chunk_index) 对齐）。"""

    note_id: int
    chunk_index: int
    text: str


@dataclass(frozen=True, slots=True)
class BM25Hit:
    """BM25 命中条目。"""

    note_id: int
    chunk_index: int
    score: float
    rank: int  # 1-based


def tokenize_mixed(text: str) -> list[str]:
    """中英文混合分词：ASCII [a-z0-9_]+ 转小写，连续 CJK 生成单字 unigram 与相邻 bigram。"""
    if not text:
        return []

    tokens: list[str] = []
    for match in _TOKEN_SPAN_RE.finditer(text):
        seg = match.group(0)
        if seg[0].isascii():
            tokens.append(seg.lower())
        else:
            tokens.extend(seg)
            if len(seg) >= 2:
                tokens.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    return tokens


class BM25Index:
    """Okapi BM25 内存倒排索引。"""

    def __init__(
        self,
        documents: Sequence[BM25Document],
        *,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self.k1 = float(k1)
        self.b = float(b)
        self._docs = list(documents)
        self._n = len(self._docs)
        self._doc_freqs: list[Counter[str]] = []
        self._doc_lens: list[int] = []
        self._idf: dict[str, float] = {}

        if self._n == 0:
            self._avgdl = 0.0
            return

        df_counter: Counter[str] = Counter()
        total_len = 0
        for doc in self._docs:
            tokens = tokenize_mixed(doc.text)
            tf = Counter(tokens)
            self._doc_freqs.append(tf)
            dl = len(tokens)
            self._doc_lens.append(dl)
            total_len += dl
            for term in tf:
                df_counter[term] += 1

        self._avgdl = total_len / self._n if total_len > 0 else 0.0
        for term, df in df_counter.items():
            # +1.0 平滑保证小语料下 IDF 恒为正
            self._idf[term] = math.log(((self._n - df + 0.5) / (df + 0.5)) + 1.0)

    def search(self, query: str, *, top_k: int = 20) -> list[BM25Hit]:
        """检索并按得分降序返回至多 top_k 条正分命中。"""
        if self._n == 0 or self._avgdl <= 0.0 or top_k <= 0:
            return []

        query_tokens = tokenize_mixed(query)
        if not query_tokens:
            return []

        unique_terms = list(dict.fromkeys(query_tokens))
        scored: list[tuple[float, int, int]] = []

        for idx, doc in enumerate(self._docs):
            tf_map = self._doc_freqs[idx]
            dl = self._doc_lens[idx]
            if dl == 0:
                continue
            norm = self.k1 * (1.0 - self.b + self.b * (dl / self._avgdl))
            score = 0.0
            for term in unique_terms:
                tf = tf_map.get(term, 0)
                if tf <= 0:
                    continue
                idf = self._idf.get(term)
                if idf is None:
                    continue
                score += idf * (tf * (self.k1 + 1.0)) / (tf + norm)

            if score > 0.0:
                scored.append((score, doc.note_id, doc.chunk_index))

        scored.sort(key=lambda item: (-item[0], item[1], item[2]))
        return [
            BM25Hit(
                note_id=nid,
                chunk_index=cidx,
                score=sc,
                rank=pos,
            )
            for pos, (sc, nid, cidx) in enumerate(scored[:top_k], start=1)
        ]


def search_bm25_chunks(
    documents: Sequence[BM25Document],
    query: str,
    *,
    top_k: int = 20,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[BM25Hit]:
    """针对给定分块列表一次性构建索引并执行 BM25 检索。"""
    return BM25Index(documents, k1=k1, b=b).search(query, top_k=top_k)
