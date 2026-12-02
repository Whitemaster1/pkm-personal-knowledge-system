"""笔记反向链接、出链详情与知识图谱数据聚合服务。"""

from collections import defaultdict

from django.db.models import F
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.generics import get_object_or_404

from apps.notes.filters import _parse_positive_int
from apps.notes.models import Note, NoteLink
from apps.notes.services.links import extract_wiki_link_excerpt

_MAX_INT64 = 9223372036854775807
_MAX_INT_STR_LEN = 128


def get_note_backlinks(user, note_id) -> dict:
    """获取指定笔记的反向链接与出链详情，非当前用户或已软删除统一抛 404。"""
    note = get_object_or_404(Note, pk=note_id, owner=user, is_deleted=False)
    dt_field = serializers.DateTimeField()

    incoming_links = (
        NoteLink.objects.filter(
            target=note,
            source__owner=user,
            source__is_deleted=False,
        )
        .exclude(source_id=note.id)
        .select_related("source")
        .order_by("-source__updated_at", "-source__id")
    )

    seen_sources: set[int] = set()
    backlinks: list[dict] = []
    for link in incoming_links:
        source_note = link.source
        if source_note.id in seen_sources:
            continue
        seen_sources.add(source_note.id)
        backlinks.append(
            {
                "id": source_note.id,
                "title": source_note.title,
                "excerpt": extract_wiki_link_excerpt(
                    source_note.content,
                    link.target_title,
                ),
                "updated_at": dt_field.to_representation(source_note.updated_at),
            }
        )

    outgoing_links = (
        NoteLink.objects.filter(source=note)
        .select_related("target")
        .order_by("id")
    )
    outlinks: list[dict] = []
    for link in outgoing_links:
        target = link.target
        valid_target = (
            target is not None
            and target.owner_id == user.id
            and not target.is_deleted
            and target.id != note.id
        )
        outlinks.append(
            {
                "target_id": target.id if valid_target else None,
                "target_title": target.title if valid_target else link.target_title,
                "exists": valid_target,
            }
        )

    return {
        "note_id": note.id,
        "backlinks": backlinks,
        "outlinks": outlinks,
    }


def _parse_include_isolated(raw_value: str | None) -> bool:
    """严格解析 include_isolated 布尔参数，默认 True，非法值抛 400。"""
    raw = (raw_value or "").strip().lower()
    if not raw:
        return True
    mapping = {"true": True, "1": True, "false": False, "0": False}
    if raw in mapping:
        return mapping[raw]
    raise ValidationError(
        {"include_isolated": "include_isolated 参数必须为合法的布尔值（true/false/1/0）"}
    )


def get_knowledge_graph(
    user,
    *,
    category_raw: str | None = None,
    include_isolated_raw: str | None = None,
) -> dict:
    """聚合当前用户活跃笔记节点（含连接度）与去重无自环有效边。"""
    include_isolated = _parse_include_isolated(include_isolated_raw)

    notes_qs = (
        Note.objects.filter(owner=user, is_deleted=False)
        .select_related("category")
        .order_by("-updated_at", "-id")
    )

    raw_cat = (category_raw or "").strip()
    if raw_cat:
        if raw_cat.lower() in ("unclassified", "null", "0"):
            notes_qs = notes_qs.filter(category__isnull=True)
        else:
            if raw_cat.isascii() and raw_cat.isdigit():
                # 先在 lstrip("0") 前限制原始数字串总长，防止超 4300 位前导零串触发 Python int() 转换上限 500
                if len(raw_cat) > _MAX_INT_STR_LEN:
                    raise ValidationError({"category": "category 参数格式非法或长度过长"})
                # 64 位有符号整型最大值共 19 位数字，提前拦截超长纯数字串以防数据库溢出
                if len(raw_cat.lstrip("0")) > 19:
                    raise ValidationError({"category": "category 参数超出允许的整数范围"})
            cat_id = _parse_positive_int(
                raw_cat,
                "category",
                "category 参数必须为正整数或 unclassified/null/0",
            )
            if cat_id > _MAX_INT64:
                raise ValidationError({"category": "category 参数超出允许的整数范围"})
            notes_qs = notes_qs.filter(category_id=cat_id)

    active_notes = list(notes_qs)
    active_ids = {note.id for note in active_notes}
    if not active_ids:
        return {"nodes": [], "links": []}

    raw_edges = (
        NoteLink.objects.filter(
            source_id__in=active_ids,
            target_id__in=active_ids,
            source__owner=user,
            target__owner=user,
            source__is_deleted=False,
            target__is_deleted=False,
        )
        .exclude(source_id=F("target_id"))
        .order_by("id")
        .values_list("source_id", "target_id")
    )

    seen_edges: set[tuple[int, int]] = set()
    deduped_edges: list[tuple[int, int]] = []
    degree_map: dict[int, int] = defaultdict(int)
    for src_id, tgt_id in raw_edges:
        edge = (src_id, tgt_id)
        if edge in seen_edges:
            continue
        seen_edges.add(edge)
        deduped_edges.append(edge)
        degree_map[src_id] += 1
        degree_map[tgt_id] += 1

    if not include_isolated:
        active_notes = [n for n in active_notes if degree_map.get(n.id, 0) > 0]

    dt_field = serializers.DateTimeField()
    nodes = [
        {
            "id": note.id,
            "title": note.title,
            "category_id": note.category_id,
            "category_name": note.category.name if note.category is not None else None,
            "degree": degree_map.get(note.id, 0),
            "is_favorite": note.is_favorite,
            "updated_at": dt_field.to_representation(note.updated_at),
        }
        for note in active_notes
    ]
    links = [{"source": src_id, "target": tgt_id} for src_id, tgt_id in deduped_edges]

    return {"nodes": nodes, "links": links}
