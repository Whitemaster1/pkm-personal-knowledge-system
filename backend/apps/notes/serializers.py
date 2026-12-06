"""笔记、分类与标签序列化器。"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import serializers

from apps.notes.models import (
    DEFAULT_NOTE_TITLE,
    DEFAULT_TAG_COLOR,
    HEX_COLOR_VALIDATOR,
    Category,
    Note,
    NoteVersion,
    Tag,
    compute_note_content_hash,
    validate_category_parent,
)
from apps.notes.services.links import (
    resolve_dangling_links,
    sync_note_links,
    unbind_mismatched_target_links,
)
from apps.notes.services.trash import calculate_days_remaining
from apps.notes.services.versions import record_note_version_on_update


def build_note_excerpt(content: str) -> str:
    """压缩空白与换行后截取正文前 120 个字符作为摘要。"""
    normalized = " ".join((content or "").split())
    return normalized[:120]


class ScopedCategoryField(serializers.PrimaryKeyRelatedField):
    """仅限当前登录用户名下分类的外键字段（兼容 drf_spectacular 空上下文）。"""

    def get_queryset(self):
        request = self.context.get("request")
        if (
            not request
            or not getattr(request, "user", None)
            or not request.user.is_authenticated
        ):
            return Category.objects.none()
        return Category.objects.filter(owner=request.user)


class ScopedTagField(serializers.PrimaryKeyRelatedField):
    """仅限当前登录用户名下标签的外键字段（兼容 drf_spectacular 空上下文）。"""

    def get_queryset(self):
        request = self.context.get("request")
        if (
            not request
            or not getattr(request, "user", None)
            or not request.user.is_authenticated
        ):
            return Tag.objects.none()
        return Tag.objects.filter(owner=request.user)


class CategoryBriefSerializer(serializers.ModelSerializer):
    """笔记响应中嵌套的只读分类简要信息。"""

    class Meta:
        model = Category
        fields = ("id", "name")
        read_only_fields = ("id", "name")


class TagBriefSerializer(serializers.ModelSerializer):
    """笔记响应中嵌套的只读标签简要信息。"""

    class Meta:
        model = Tag
        fields = ("id", "name", "color")
        read_only_fields = ("id", "name", "color")


class CategorySerializer(serializers.ModelSerializer):
    """分类增改查序列化器（不暴露/不可写 owner）。"""

    parent = ScopedCategoryField(required=False, allow_null=True)

    class Meta:
        model = Category
        fields = ("id", "name", "parent", "order", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_name(self, value: str) -> str:
        """去除首尾空白并校验非空。"""
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("分类名称不能为空")
        return cleaned

    def validate(self, attrs: dict) -> dict:
        """校验父分类归属、防环与层级深度、以及同级大小写不敏感查重。"""
        request = self.context.get("request")
        owner = getattr(request, "user", None)
        if not owner or not owner.is_authenticated:
            return attrs

        name = attrs.get("name", getattr(self.instance, "name", ""))
        parent = (
            attrs["parent"]
            if "parent" in attrs
            else getattr(self.instance, "parent", None)
        )

        if parent is not None and parent.owner_id != owner.id:
            raise serializers.ValidationError({"parent": "父分类必须属于当前用户"})

        if self.instance is None or "parent" in attrs:
            try:
                validate_category_parent(
                    owner.id,
                    getattr(self.instance, "pk", None),
                    parent,
                )
            except DjangoValidationError as exc:
                detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
                raise serializers.ValidationError(detail) from exc

        dup_qs = Category.objects.filter(
            owner=owner,
            parent=parent,
            name__iexact=name,
        )
        if self.instance is not None:
            dup_qs = dup_qs.exclude(pk=self.instance.pk)
        if dup_qs.exists():
            raise serializers.ValidationError({"name": "同级目录下已存在同名分类"})

        return attrs

    def create(self, validated_data: dict) -> Category:
        try:
            return super().create(validated_data)
        except IntegrityError as exc:
            raise serializers.ValidationError(
                {"name": "同级目录下已存在同名分类"}
            ) from exc

    def update(self, instance: Category, validated_data: dict) -> Category:
        try:
            return super().update(instance, validated_data)
        except IntegrityError as exc:
            raise serializers.ValidationError(
                {"name": "同级目录下已存在同名分类"}
            ) from exc


class CategoryTreeNodeSerializer(serializers.Serializer):
    """分类树接口 OpenAPI 响应结构声明。"""

    id = serializers.IntegerField()
    name = serializers.CharField()
    parent = serializers.IntegerField(allow_null=True)
    order = serializers.IntegerField()
    note_count = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    children = serializers.ListField(child=serializers.DictField())


class TagSerializer(serializers.ModelSerializer):
    """标签增改查序列化器，支持颜色规范化大写与创建态 note_count 缺省 0。"""

    note_count = serializers.SerializerMethodField()
    color = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = Tag
        fields = ("id", "name", "color", "note_count", "created_at", "updated_at")
        read_only_fields = ("id", "note_count", "created_at", "updated_at")

    def get_note_count(self, obj: Tag) -> int:
        """安全读取 annotate 统计值，新建态无属性时返回 0。"""
        return int(getattr(obj, "note_count", 0) or 0)

    def validate_name(self, value: str) -> str:
        """去空白、校验长度并执行同用户大小写不敏感查重。"""
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("标签名称不能为空")
        if len(cleaned) > 50:
            raise serializers.ValidationError("标签名称不能超过 50 个字符")

        request = self.context.get("request")
        owner = getattr(request, "user", None)
        if owner and owner.is_authenticated:
            dup_qs = Tag.objects.filter(owner=owner, name__iexact=cleaned)
            if self.instance is not None:
                dup_qs = dup_qs.exclude(pk=self.instance.pk)
            if dup_qs.exists():
                raise serializers.ValidationError("该标签已存在")

        return cleaned

    def validate_color(self, value: str) -> str:
        """校验 #RRGGBB 颜色格式并统一规范为大写。"""
        cleaned = (value or "").strip() or DEFAULT_TAG_COLOR
        try:
            HEX_COLOR_VALIDATOR(cleaned)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        return cleaned.upper()

    def create(self, validated_data: dict) -> Tag:
        try:
            return super().create(validated_data)
        except IntegrityError as exc:
            raise serializers.ValidationError({"name": "该标签已存在"}) from exc

    def update(self, instance: Tag, validated_data: dict) -> Tag:
        try:
            return super().update(instance, validated_data)
        except IntegrityError as exc:
            raise serializers.ValidationError({"name": "该标签已存在"}) from exc


class NoteListSerializer(serializers.ModelSerializer):
    """笔记列表只读摘要序列化器（不返回完整 content 与 owner）。"""

    excerpt = serializers.SerializerMethodField()
    category_detail = CategoryBriefSerializer(
        source="category",
        read_only=True,
        allow_null=True,
    )
    tags_detail = TagBriefSerializer(source="tags", many=True, read_only=True)

    class Meta:
        model = Note
        fields = (
            "id",
            "title",
            "excerpt",
            "category",
            "category_detail",
            "tags",
            "tags_detail",
            "is_favorite",
            "index_status",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_excerpt(self, obj: Note) -> str:
        """压缩空白与换行后截取正文前 120 个字符作为摘要。"""
        return build_note_excerpt(obj.content)


class NoteDetailSerializer(serializers.ModelSerializer):
    """笔记详情与新建/更新序列化器，锁定系统只读字段并容错 expected_updated_at。"""

    category = ScopedCategoryField(required=False, allow_null=True)
    tags = ScopedTagField(many=True, required=False)
    category_detail = CategoryBriefSerializer(
        source="category",
        read_only=True,
        allow_null=True,
    )
    tags_detail = TagBriefSerializer(source="tags", many=True, read_only=True)
    expected_updated_at = serializers.DateTimeField(
        required=False,
        write_only=True,
        allow_null=True,
    )

    class Meta:
        model = Note
        fields = (
            "id",
            "title",
            "content",
            "category",
            "category_detail",
            "tags",
            "tags_detail",
            "is_favorite",
            "is_deleted",
            "deleted_at",
            "index_status",
            "index_error",
            "content_hash",
            "expected_updated_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "is_deleted",
            "deleted_at",
            "index_status",
            "index_error",
            "content_hash",
            "created_at",
            "updated_at",
        )

    def validate_title(self, value: str) -> str:
        """标题空白时自动兜底为默认标题。"""
        return (value or "").strip() or DEFAULT_NOTE_TITLE

    def validate_category(self, value: Category | None) -> Category | None:
        """复核分类归属权，防止跨用户绑定。"""
        if value is not None:
            request = self.context.get("request")
            user = getattr(request, "user", None)
            if not user or not user.is_authenticated or value.owner_id != user.id:
                raise serializers.ValidationError("分类不存在或无权访问")
        return value

    def validate_tags(self, value: list[Tag]) -> list[Tag]:
        """复核所有标签归属权并按原序去重。"""
        request = self.context.get("request")
        user = getattr(request, "user", None)
        user_id = user.id if user and user.is_authenticated else None
        for tag in value:
            if user_id is None or tag.owner_id != user_id:
                raise serializers.ValidationError("存在无效或无权访问的标签")
        return list(dict.fromkeys(value))

    def create(self, validated_data: dict) -> Note:
        """新建笔记，显式剔除 expected_updated_at 后落库并同步双向链接。"""
        validated_data.pop("expected_updated_at", None)
        tags = validated_data.pop("tags", [])
        with transaction.atomic():
            note = Note.objects.create(**validated_data)
            if tags:
                note.tags.set(tags)
            sync_note_links(note)
            resolve_dangling_links(note)
        return note

    def update(self, instance: Note, validated_data: dict) -> Note:
        """更新笔记，显式剔除 expected_updated_at、同步 M2M 标签、版本快照与双向链接。"""
        validated_data.pop("expected_updated_at", None)
        tags = validated_data.pop("tags", None)
        old_title_raw = instance.title
        old_title_norm = (old_title_raw or "").strip()
        old_content = instance.content or ""
        old_content_hash = compute_note_content_hash(
            old_title_norm or DEFAULT_NOTE_TITLE,
            old_content,
        )

        with transaction.atomic():
            for attr, val in validated_data.items():
                setattr(instance, attr, val)
            instance.save()
            if tags is not None:
                instance.tags.set(tags)

            record_note_version_on_update(
                instance,
                old_title=old_title_norm or DEFAULT_NOTE_TITLE,
                old_content=old_content,
                old_content_hash=old_content_hash,
                change_summary="内容更新",
            )

            new_title_norm = (instance.title or "").strip()
            title_changed = new_title_norm != old_title_norm
            title_key_changed = new_title_norm.casefold() != old_title_norm.casefold()
            content_changed = instance.content != old_content

            if content_changed or title_changed:
                sync_note_links(instance)
            if title_key_changed:
                unbind_mismatched_target_links(instance)
            if title_changed:
                resolve_dangling_links(instance)
        return instance


class NoteFavoriteSerializer(serializers.Serializer):
    """收藏切换请求序列化器（is_favorite 可选，不传则取反）。"""

    is_favorite = serializers.BooleanField(required=False, allow_null=False)


class NoteFavoriteResponseSerializer(serializers.Serializer):
    """收藏切换响应结构声明。"""

    id = serializers.IntegerField()
    is_favorite = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class NoteTitleItemSerializer(serializers.Serializer):
    """笔记标题联想条目响应结构声明。"""

    id = serializers.IntegerField()
    title = serializers.CharField()


class NoteSearchResultSerializer(serializers.Serializer):
    """全文搜索单条结果响应结构声明。"""

    id = serializers.IntegerField()
    title = serializers.CharField()
    title_highlighted = serializers.CharField()
    snippet = serializers.CharField()
    match_count = serializers.IntegerField()
    category_detail = CategoryBriefSerializer(allow_null=True)
    tags_detail = TagBriefSerializer(many=True)
    is_favorite = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class NoteBacklinkItemSerializer(serializers.Serializer):
    """反向链接来源条目响应结构声明。"""

    id = serializers.IntegerField()
    title = serializers.CharField()
    excerpt = serializers.CharField()
    updated_at = serializers.DateTimeField()


class NoteOutlinkItemSerializer(serializers.Serializer):
    """出链目标条目响应结构声明。"""

    target_id = serializers.IntegerField(allow_null=True)
    target_title = serializers.CharField()
    exists = serializers.BooleanField()


class NoteBacklinksResponseSerializer(serializers.Serializer):
    """笔记反向链接与出链聚合响应结构声明。"""

    note_id = serializers.IntegerField()
    backlinks = NoteBacklinkItemSerializer(many=True)
    outlinks = NoteOutlinkItemSerializer(many=True)


class GraphNodeSerializer(serializers.Serializer):
    """知识图谱节点响应结构声明。"""

    id = serializers.IntegerField()
    title = serializers.CharField()
    category_id = serializers.IntegerField(allow_null=True)
    category_name = serializers.CharField(allow_null=True)
    degree = serializers.IntegerField()
    is_favorite = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class GraphLinkSerializer(serializers.Serializer):
    """知识图谱边响应结构声明。"""

    source = serializers.IntegerField()
    target = serializers.IntegerField()


class NoteGraphResponseSerializer(serializers.Serializer):
    """知识图谱全量响应结构声明。"""

    nodes = GraphNodeSerializer(many=True)
    links = GraphLinkSerializer(many=True)


class TrashNoteSerializer(serializers.ModelSerializer):
    """回收站分页列表只读序列化器。"""

    excerpt = serializers.SerializerMethodField()
    category_detail = CategoryBriefSerializer(
        source="category",
        read_only=True,
        allow_null=True,
    )
    tags_detail = TagBriefSerializer(source="tags", many=True, read_only=True)
    days_remaining = serializers.SerializerMethodField()

    class Meta:
        model = Note
        fields = (
            "id",
            "title",
            "excerpt",
            "category_detail",
            "tags_detail",
            "is_favorite",
            "deleted_at",
            "days_remaining",
            "updated_at",
        )
        read_only_fields = fields

    def get_excerpt(self, obj: Note) -> str:
        """压缩空白与换行后截取正文前 120 个字符作为摘要。"""
        return build_note_excerpt(obj.content)

    def get_days_remaining(self, obj: Note) -> int:
        """计算该软删除笔记的剩余保留天数。"""
        return calculate_days_remaining(
            obj.deleted_at,
            now=self.context.get("now"),
        )


class TrashEmptyResponseSerializer(serializers.Serializer):
    """清空回收站响应结构声明。"""

    deleted_count = serializers.IntegerField()


class NoteVersionListItemSerializer(serializers.ModelSerializer):
    """笔记历史版本列表轻量条目序列化器。"""

    class Meta:
        model = NoteVersion
        fields = (
            "id",
            "version_number",
            "title",
            "content_hash",
            "change_summary",
            "created_at",
        )
        read_only_fields = fields


class NoteDiffLineSerializer(serializers.Serializer):
    """版本行级 Diff 单行结构声明。"""

    type = serializers.ChoiceField(choices=("equal", "insert", "delete"))
    text = serializers.CharField(allow_blank=True)
    old_line = serializers.IntegerField(allow_null=True)
    new_line = serializers.IntegerField(allow_null=True)


class NoteDiffStatsSerializer(serializers.Serializer):
    """版本行级 Diff 变更行统计声明。"""

    added = serializers.IntegerField()
    removed = serializers.IntegerField()


class NoteVersionDetailSerializer(serializers.Serializer):
    """版本详情与行级 Diff 对比响应结构声明。"""

    id = serializers.IntegerField()
    note_id = serializers.IntegerField()
    version_number = serializers.IntegerField()
    title = serializers.CharField()
    content = serializers.CharField(allow_blank=True)
    content_hash = serializers.CharField()
    change_summary = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    current_title = serializers.CharField()
    diff_lines = NoteDiffLineSerializer(many=True)
    diff_stats = NoteDiffStatsSerializer()
