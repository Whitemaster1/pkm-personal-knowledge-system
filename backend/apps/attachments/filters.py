"""附件列表筛选器。"""

import django_filters
from rest_framework.exceptions import ValidationError

from apps.attachments.models import Attachment
from apps.notes.filters import StrictBooleanFilter, _parse_positive_int


class AttachmentFilter(django_filters.FilterSet):
    """支持按关联笔记 ID 与是否图片过滤附件。"""

    note = django_filters.CharFilter(method="filter_note")
    is_image = StrictBooleanFilter(field_name="is_image")

    class Meta:
        model = Attachment
        fields = ("note", "is_image")

    def filter_note(self, queryset, _name: str, value: str):
        raw = (value or "").strip()
        if not raw:
            return queryset
        if raw.lower() in {"null", "none", "0", "unclassified"}:
            return queryset.filter(note__isnull=True)
        note_id = _parse_positive_int(raw, "note", "无效的笔记 ID 参数")
        if note_id > 9223372036854775807:
            raise ValidationError({"note": "无效的笔记 ID 参数"})
        return queryset.filter(note_id=note_id)
