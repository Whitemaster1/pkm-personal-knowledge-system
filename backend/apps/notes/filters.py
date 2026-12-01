"""分类、标签与笔记查询过滤器（含非法参数 400 防御与防环保护）。"""

from collections import deque

from django import forms
from django_filters import rest_framework as filters
from django_filters.widgets import BooleanWidget
from rest_framework.exceptions import ValidationError

from apps.notes.models import Category, Note, Tag


def _parse_positive_int(raw_value: str, field_name: str, msg: str) -> int:
    """将字符串严格解析为正整数，非法格式抛出 400 ValidationError。"""
    if not raw_value.isascii() or not raw_value.isdigit():
        raise ValidationError({field_name: msg})
    parsed = int(raw_value)
    if parsed <= 0:
        raise ValidationError({field_name: msg})
    return parsed


class StrictBooleanWidget(BooleanWidget):
    """保留非法非空布尔入参以触发表单校验错误，避免静默忽略。"""

    def value_from_datadict(self, data, files, name):
        value = data.get(name, None)
        if value in (None, ""):
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if not lowered:
                return None
            mapping = {"1": True, "0": False, "true": True, "false": False}
            if lowered in mapping:
                return mapping[lowered]
            return value
        return value


class StrictNullBooleanField(forms.NullBooleanField):
    """严格布尔表单字段：合法返回 True/False/None，非法字符串抛校验错误。"""

    widget = StrictBooleanWidget

    def to_python(self, value):
        if value in (None, ""):
            return None
        if value is True or value is False:
            return value
        raise forms.ValidationError("必须为合法的布尔值（true/false/1/0）")


class StrictBooleanFilter(filters.BooleanFilter):
    """兼容 true/false/1/0 且对非法非空布尔字符串返 400 的过滤器。"""

    field_class = StrictNullBooleanField

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", StrictBooleanWidget)
        super().__init__(*args, **kwargs)


class CategoryFilter(filters.FilterSet):
    """分类列表过滤器，避免全局 ModelChoiceFilter 跨用户探测侧信道。"""

    parent = filters.CharFilter(method="filter_parent")

    class Meta:
        model = Category
        fields = ("parent",)

    def filter_parent(self, queryset, name, value):
        raw = (value or "").strip()
        if not raw:
            return queryset
        if raw.lower() in ("null", "none", "0"):
            return queryset.filter(parent__isnull=True)
        parent_id = _parse_positive_int(
            raw,
            "parent",
            "parent 参数必须为正整数或 null/none/0",
        )
        return queryset.filter(parent_id=parent_id)


class TagFilter(filters.FilterSet):
    """标签列表过滤器。"""

    search = filters.CharFilter(field_name="name", lookup_expr="icontains")

    class Meta:
        model = Tag
        fields = ("search",)


class NoteFilter(filters.FilterSet):
    """笔记分页列表过滤器，支持未分类筛选、含子分类树筛选、标签去重与收藏筛选。"""

    category = filters.CharFilter(method="filter_category")
    include_children = StrictBooleanFilter(method="filter_include_children")
    tag = filters.CharFilter(method="filter_tag")
    is_favorite = StrictBooleanFilter(field_name="is_favorite")

    class Meta:
        model = Note
        fields = ("category", "include_children", "tag", "is_favorite")

    def filter_include_children(self, queryset, name, value):
        """标记位参数，实际树扩散逻辑由 filter_category 读取执行。"""
        return queryset

    def filter_category(self, queryset, name, value):
        raw = (value or "").strip()
        if not raw:
            return queryset
        if raw.lower() in ("unclassified", "null", "0"):
            return queryset.filter(category__isnull=True)

        cat_id = _parse_positive_int(
            raw,
            "category",
            "category 参数必须为正整数或 unclassified/null/0",
        )
        include_children = bool(self.form.cleaned_data.get("include_children"))
        if not include_children:
            return queryset.filter(category_id=cat_id)

        request = getattr(self, "request", None)
        user = getattr(request, "user", None)
        if not request or not user or not user.is_authenticated:
            return queryset.none()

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
            return queryset.none()

        # BFS 收集后代分类 ID，维护 visited 集合防止脏数据成环导致死循环
        visited: set[int] = {cat_id}
        queue: deque[int] = deque([cat_id])
        while queue:
            curr_id = queue.popleft()
            for child_id in children_map.get(curr_id, ()):
                if child_id not in visited:
                    visited.add(child_id)
                    queue.append(child_id)

        return queryset.filter(category_id__in=visited)

    def filter_tag(self, queryset, name, value):
        raw = (value or "").strip()
        if not raw:
            return queryset
        tag_id = _parse_positive_int(raw, "tag", "tag 参数必须为正整数")
        return queryset.filter(tags__id=tag_id).distinct()
