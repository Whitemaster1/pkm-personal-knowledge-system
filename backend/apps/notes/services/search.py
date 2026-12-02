"""全文搜索查询构造、SQLite/MySQL 兼容权重排序与 XSS 安全高亮服务。"""

import html
import re

from django.db.models import Case, IntegerField, Q, QuerySet, Value, When
from django_filters import utils as filter_utils
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from apps.notes.filters import NoteFilter
from apps.notes.models import Note

_SNIPPET_BEFORE = 45
_SNIPPET_AFTER = 95
_SNIPPET_MIN_WIDTH = 160
_PLAIN_SNIPPET_LENGTH = 120
_MAX_INT64 = 9223372036854775807
_MAX_INT_STR_LEN = 128
_MAX_SEARCH_TERMS = 20


def parse_search_terms(q: str | None) -> list[str]:
    """按空白分词并做大小写不敏感去重，保持输入顺序并限制词数上限防表达式过深。"""
    raw_terms = (q or "").strip().split()
    seen: set[str] = set()
    terms: list[str] = []
    for term in raw_terms:
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            terms.append(term)
            if len(terms) >= _MAX_SEARCH_TERMS:
                break
    return terms


def _find_merged_spans(raw_text: str, terms: list[str]) -> list[tuple[int, int]]:
    """在原始文本上定位所有关键词命中区间，并按起止位置合并重叠或相邻区间。"""
    if not raw_text or not terms:
        return []

    spans: list[tuple[int, int]] = []
    for term in terms:
        for match in re.finditer(re.escape(term), raw_text, flags=re.IGNORECASE):
            if match.end() > match.start():
                spans.append((match.start(), match.end()))

    if not spans:
        return []

    spans.sort(key=lambda item: (item[0], -item[1]))
    merged: list[tuple[int, int]] = [spans[0]]
    for start, end in spans[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def highlight_safe(raw_text: str, terms: list[str]) -> tuple[str, int]:
    """先在原文定位并合并区间，再分片执行 html.escape 后包裹 <mark> 防 XSS。"""
    text = raw_text or ""
    spans = _find_merged_spans(text, terms)
    if not spans:
        return html.escape(text, quote=True), 0

    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        if start > cursor:
            parts.append(html.escape(text[cursor:start], quote=True))
        parts.append(f"<mark>{html.escape(text[start:end], quote=True)}</mark>")
        cursor = end
    if cursor < len(text):
        parts.append(html.escape(text[cursor:], quote=True))

    return "".join(parts), len(spans)


def build_snippet(content: str, terms: list[str]) -> tuple[str, int]:
    """构建安全 HTML 转义并带 <mark> 高亮的上下文摘要，同时返回正文非重叠命中数。"""
    normalized = " ".join((content or "").split())
    if not normalized:
        return "", 0

    if not terms:
        plain = normalized[:_PLAIN_SNIPPET_LENGTH]
        escaped = html.escape(plain, quote=True)
        if len(normalized) > _PLAIN_SNIPPET_LENGTH:
            escaped = f"{escaped}..."
        return escaped, 0

    full_spans = _find_merged_spans(normalized, terms)
    if not full_spans:
        plain = normalized[:_PLAIN_SNIPPET_LENGTH]
        escaped = html.escape(plain, quote=True)
        if len(normalized) > _PLAIN_SNIPPET_LENGTH:
            escaped = f"{escaped}..."
        return escaped, 0

    first_start, first_end = full_spans[0]
    win_start = max(0, first_start - _SNIPPET_BEFORE)
    win_end = min(
        len(normalized),
        max(first_end + _SNIPPET_AFTER, win_start + _SNIPPET_MIN_WIDTH),
    )
    window = normalized[win_start:win_end]
    highlighted_window, _ = highlight_safe(window, terms)
    if win_start > 0:
        highlighted_window = f"...{highlighted_window}"
    if win_end < len(normalized):
        highlighted_window = f"{highlighted_window}..."
    return highlighted_window, len(full_spans)


def _validate_int64_query_param(
    query_params,
    field_name: str,
    *,
    allow_unclassified: bool = False,
) -> None:
    """在传入 NoteFilter 前拦截超 64 位有符号整型正整数参数，避免底层数据库 OverflowError。"""
    raw_val = query_params.get(field_name)
    if raw_val is None:
        return
    raw = str(raw_val).strip()
    if not raw:
        return
    if allow_unclassified and raw.lower() in ("unclassified", "null", "0"):
        return
    if not raw.isascii() or not raw.isdigit():
        # 非纯数字字符交由 NoteFilter 原有逻辑校验并返 400
        return
    # 先在 lstrip("0") 前限制原始数字串总长，防止超 4300 位前导零串触发 Python int() 转换上限 500
    if len(raw) > _MAX_INT_STR_LEN:
        raise ValidationError({field_name: f"{field_name} 参数格式非法或长度过长"})
    digits = raw.lstrip("0")
    if not digits:
        return
    # 64 位有符号整型最大值共 19 位数字，先按长度截断可避免超长数字串触发 Python int 转换限制
    if len(digits) > 19 or int(digits) > _MAX_INT64:
        raise ValidationError({field_name: f"{field_name} 参数超出允许的整数范围"})


def search_notes_queryset(request, query_params) -> tuple[QuerySet[Note], list[str]]:
    """构造带属主/软删除隔离、NoteFilter 校验及双级权重的搜索查询集。"""
    _validate_int64_query_param(query_params, "category", allow_unclassified=True)
    _validate_int64_query_param(query_params, "tag", allow_unclassified=False)

    terms = parse_search_terms(query_params.get("q"))

    base_qs = (
        Note.objects.filter(owner=request.user, is_deleted=False)
        .select_related("category")
        .prefetch_related("tags")
    )
    filterset = NoteFilter(data=query_params, queryset=base_qs, request=request)
    if not filterset.is_valid():
        raise filter_utils.translate_validation(filterset.errors)

    qs = filterset.qs
    for term in terms:
        qs = qs.filter(Q(title__icontains=term) | Q(content__icontains=term))

    if terms:
        title_score_expr = sum(
            (
                Case(
                    When(
                        title__icontains=term,
                        then=Value(1, output_field=IntegerField()),
                    ),
                    default=Value(0, output_field=IntegerField()),
                    output_field=IntegerField(),
                )
                for term in terms
            ),
            Value(0, output_field=IntegerField()),
        )
        content_score_expr = sum(
            (
                Case(
                    When(
                        content__icontains=term,
                        then=Value(1, output_field=IntegerField()),
                    ),
                    default=Value(0, output_field=IntegerField()),
                    output_field=IntegerField(),
                )
                for term in terms
            ),
            Value(0, output_field=IntegerField()),
        )
        qs = qs.annotate(
            title_hits=title_score_expr,
            content_hits=content_score_expr,
        ).order_by("-title_hits", "-content_hits", "-updated_at", "-id")
    else:
        qs = qs.order_by("-updated_at", "-id")

    return qs, terms


def build_search_results(notes: list[Note], terms: list[str]) -> list[dict]:
    """为当前分页后的笔记列表组装契约格式的搜索高亮响应数据。"""
    dt_field = serializers.DateTimeField()
    results: list[dict] = []

    for note in notes:
        title_highlighted, title_matches = highlight_safe(note.title, terms)
        snippet, content_matches = build_snippet(note.content, terms)
        results.append(
            {
                "id": note.id,
                "title": note.title,
                "title_highlighted": title_highlighted,
                "snippet": snippet,
                "match_count": title_matches + content_matches,
                "category_detail": (
                    {"id": note.category.id, "name": note.category.name}
                    if note.category is not None
                    else None
                ),
                "tags_detail": [
                    {"id": tag.id, "name": tag.name, "color": tag.color}
                    for tag in note.tags.all()
                ],
                "is_favorite": note.is_favorite,
                "updated_at": dt_field.to_representation(note.updated_at),
            }
        )

    return results
