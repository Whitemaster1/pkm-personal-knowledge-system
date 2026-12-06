"""笔记、分类、标签数据模型与哈希/防环校验逻辑。"""

import hashlib
from collections import deque
from typing import ClassVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

MAX_CATEGORY_DEPTH = 10
DEFAULT_NOTE_TITLE = "无标题笔记"
DEFAULT_TAG_COLOR = "#3B82F6"
NOTE_MAX_VERSIONS = 50
TRASH_RETENTION_DAYS = 30

HEX_COLOR_VALIDATOR = RegexValidator(
    regex=r"^#[0-9A-Fa-f]{6}$",
    message="标签颜色必须为 #RRGGBB 格式（如 #3B82F6）",
)


class IndexStatus(models.TextChoices):
    """笔记 AI 后台索引处理状态枚举。"""

    PENDING = "pending", "后台处理中"
    PROCESSING = "processing", "处理中"
    COMPLETED = "completed", "处理完成"
    FAILED = "failed", "处理失败"


def compute_note_content_hash(title: str, content: str) -> str:
    """计算规范化后的笔记内容 SHA-256 哈希（64 位小写十六进制）。"""
    normalized_title = (title or "").strip()
    normalized_content = (content or "").replace("\r\n", "\n")
    raw = f"{normalized_title}\n{normalized_content}".encode()
    return hashlib.sha256(raw).hexdigest()


def apply_note_content_hash(note: "Note", *, force: bool = False) -> bool:
    """按需重算笔记内容哈希并在变更时重置索引状态。

    返回是否实际更新了 content_hash / index_status / index_error。
    """
    new_hash = compute_note_content_hash(note.title, note.content)
    if force or new_hash != note.content_hash:
        note.content_hash = new_hash
        note.index_status = IndexStatus.PENDING
        note.index_error = ""
        return True
    return False


def validate_category_parent(
    owner_id: int,
    category_id: int | None,
    new_parent: "Category | None",
    parent_map: dict[int, int | None] | None = None,
) -> None:
    """校验分类父级归属、防自环/多级成环及最大层级深度（<= MAX_CATEGORY_DEPTH）。"""
    if new_parent is None:
        return

    if new_parent.owner_id != owner_id:
        raise ValidationError({"parent": "父分类必须属于当前用户"})

    if category_id is not None and new_parent.id == category_id:
        raise ValidationError({"parent": "不能将分类的父级设置为自身"})

    if parent_map is None:
        parent_map = dict(
            Category.objects.filter(owner_id=owner_id).values_list("id", "parent_id")
        )

    # 从目标父节点向上回溯，同时检测成环、历史脏环与祖先深度
    visited: set[int] = set()
    ancestor_depth = 0
    curr_id: int | None = new_parent.id
    while curr_id is not None:
        if category_id is not None and curr_id == category_id:
            raise ValidationError({"parent": "不能将分类移动至其自身或子孙分类下"})
        if curr_id in visited:
            raise ValidationError({"parent": "分类层级结构存在异常循环"})
        visited.add(curr_id)
        ancestor_depth += 1
        curr_id = parent_map.get(curr_id)

    # 计算当前节点自身向下的最大子树高度（新建节点为 1）
    if category_id is None:
        subtree_height = 1
    else:
        children_map: dict[int, list[int]] = {}
        for cid, pid in parent_map.items():
            if pid is not None:
                children_map.setdefault(pid, []).append(cid)

        subtree_height = 1
        queue: deque[tuple[int, int]] = deque([(category_id, 1)])
        bfs_visited: set[int] = {category_id}
        while queue:
            node_id, depth = queue.popleft()
            subtree_height = max(subtree_height, depth)
            for child_id in children_map.get(node_id, ()):
                if child_id not in bfs_visited:
                    bfs_visited.add(child_id)
                    queue.append((child_id, depth + 1))

    if ancestor_depth + subtree_height > MAX_CATEGORY_DEPTH:
        raise ValidationError({"parent": f"分类层级不能超过 {MAX_CATEGORY_DEPTH} 层"})


class Category(models.Model):
    """笔记多级树形分类模型。"""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="note_categories",
        verbose_name="所属用户",
    )
    name = models.CharField(max_length=64, verbose_name="分类名称")
    parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="children",
        verbose_name="父分类",
    )
    order = models.IntegerField(default=0, verbose_name="排序权重")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "notes_category"
        verbose_name = "笔记分类"
        verbose_name_plural = "笔记分类"
        ordering: ClassVar[list[str]] = ["order", "id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["owner", "parent", "order"],
                name="idx_cat_owner_parent_ord",
            ),
        ]
        constraints: ClassVar[list[models.UniqueConstraint]] = [
            models.UniqueConstraint(
                fields=["owner", "parent", "name"],
                name="uniq_cat_owner_parent_name",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        """校验分类名称非空、空 owner_id 防御、防环/深度与同级大小写查重。"""
        super().clean()
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValidationError({"name": "分类名称不能为空"})

        # Admin 表单或尚未绑定 owner 的实例先跳过归属与重名查询
        if self.owner_id is None:
            return

        validate_category_parent(self.owner_id, self.pk, self.parent)

        dup_qs = Category.objects.filter(
            owner_id=self.owner_id,
            parent_id=self.parent_id,
            name__iexact=self.name,
        )
        if self.pk is not None:
            dup_qs = dup_qs.exclude(pk=self.pk)
        if dup_qs.exists():
            raise ValidationError({"name": "同级目录下已存在同名分类"})


class Tag(models.Model):
    """笔记标签模型，按所属用户隔离且支持自定义十六进制颜色。"""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="note_tags",
        verbose_name="所属用户",
    )
    name = models.CharField(max_length=50, verbose_name="标签名称")
    color = models.CharField(
        max_length=7,
        default=DEFAULT_TAG_COLOR,
        validators=[HEX_COLOR_VALIDATOR],
        verbose_name="标签颜色",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "notes_tag"
        verbose_name = "笔记标签"
        verbose_name_plural = "笔记标签"
        ordering: ClassVar[list[str]] = ["name", "id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["owner", "name"], name="idx_tag_owner_name"),
        ]
        constraints: ClassVar[list[models.UniqueConstraint]] = [
            models.UniqueConstraint(
                fields=["owner", "name"],
                name="uniq_tag_owner_name",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        """规范化标签名与十六进制颜色，并执行同用户大小写不敏感查重。"""
        super().clean()
        self.name = (self.name or "").strip()
        if not self.name:
            raise ValidationError({"name": "标签名称不能为空"})

        raw_color = (self.color or "").strip() or DEFAULT_TAG_COLOR
        HEX_COLOR_VALIDATOR(raw_color)
        self.color = raw_color.upper()

        if self.owner_id is None:
            return

        dup_qs = Tag.objects.filter(owner_id=self.owner_id, name__iexact=self.name)
        if self.pk is not None:
            dup_qs = dup_qs.exclude(pk=self.pk)
        if dup_qs.exists():
            raise ValidationError({"name": "该标签已存在"})


class Note(models.Model):
    """核心笔记模型，支持软删除、收藏、内容哈希与 AI 索引状态机。"""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notes",
        verbose_name="所属用户",
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="notes",
        verbose_name="所属分类",
    )
    tags = models.ManyToManyField(
        Tag,
        blank=True,
        related_name="notes",
        verbose_name="标签集合",
    )
    title = models.CharField(
        max_length=200,
        default=DEFAULT_NOTE_TITLE,
        blank=True,
        verbose_name="标题",
    )
    content = models.TextField(blank=True, default="", verbose_name="Markdown 正文")
    is_favorite = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="是否收藏",
    )
    is_deleted = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name="是否软删除",
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        default=None,
        verbose_name="软删除时间",
    )
    index_status = models.CharField(
        max_length=20,
        choices=IndexStatus.choices,
        default=IndexStatus.PENDING,
        db_index=True,
        verbose_name="AI 索引状态",
    )
    index_error = models.TextField(blank=True, default="", verbose_name="AI 索引错误信息")
    content_hash = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name="内容哈希",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        db_table = "notes_note"
        verbose_name = "笔记"
        verbose_name_plural = "笔记"
        ordering: ClassVar[list[str]] = ["-updated_at", "-id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["owner", "is_deleted", "-updated_at"],
                name="idx_note_owner_del_upd",
            ),
            models.Index(
                fields=["owner", "is_deleted", "is_favorite", "-updated_at"],
                name="idx_note_owner_del_fav",
            ),
            models.Index(
                fields=["owner", "category", "is_deleted"],
                name="idx_note_owner_cat_del",
            ),
            models.Index(
                fields=["owner", "is_deleted", "index_status"],
                name="idx_note_owner_del_idx",
            ),
        ]

    def __str__(self) -> str:
        return self.title or DEFAULT_NOTE_TITLE

    def save(self, *args, **kwargs) -> None:
        """在新建或标题/正文发生局部/全量保存时自动同步 content_hash 与索引状态。"""
        update_fields = kwargs.get("update_fields")

        if self._state.adding:
            self.title = (self.title or "").strip() or DEFAULT_NOTE_TITLE
            apply_note_content_hash(self, force=True)
        elif update_fields is None:
            self.title = (self.title or "").strip() or DEFAULT_NOTE_TITLE
            apply_note_content_hash(self, force=False)
        else:
            fields_set = set(update_fields)
            if "title" in fields_set:
                self.title = (self.title or "").strip() or DEFAULT_NOTE_TITLE
            if (
                "title" in fields_set or "content" in fields_set
            ) and apply_note_content_hash(self, force=False):
                fields_set.update({"content_hash", "index_status", "index_error"})
                kwargs["update_fields"] = list(fields_set)

        super().save(*args, **kwargs)


class NoteLink(models.Model):
    """笔记双向链接关系模型（支持悬空待建目标 target=None）。"""

    source = models.ForeignKey(
        Note,
        on_delete=models.CASCADE,
        related_name="outgoing_links",
        verbose_name="来源笔记",
    )
    target = models.ForeignKey(
        Note,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        default=None,
        related_name="incoming_links",
        verbose_name="目标笔记",
    )
    target_title = models.CharField(
        max_length=200,
        verbose_name="目标标题",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="创建时间",
    )

    class Meta:
        db_table = "notes_notelink"
        verbose_name = "笔记双链"
        verbose_name_plural = "笔记双链"
        ordering: ClassVar[list[str]] = ["id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["target"], name="idx_notelink_target"),
            models.Index(fields=["target_title"], name="idx_notelink_target_title"),
            models.Index(
                fields=["target", "target_title"],
                name="idx_notelink_tgt_title",
            ),
        ]
        constraints: ClassVar[list[models.UniqueConstraint]] = [
            models.UniqueConstraint(
                fields=["source", "target_title"],
                name="uniq_notelink_source_title",
            ),
        ]

    def __str__(self) -> str:
        return f"#{self.source_id} -> [[{self.target_title}]]"


class NoteVersion(models.Model):
    """笔记历史版本快照模型（单篇笔记内版本号从 1 递增，上限 NOTE_MAX_VERSIONS）。"""

    note = models.ForeignKey(
        Note,
        on_delete=models.CASCADE,
        related_name="versions",
        verbose_name="所属笔记",
    )
    version_number = models.PositiveIntegerField(verbose_name="版本号")
    title = models.CharField(max_length=200, verbose_name="快照标题")
    content = models.TextField(blank=True, default="", verbose_name="快照正文")
    content_hash = models.CharField(max_length=64, verbose_name="内容哈希")
    change_summary = models.CharField(
        max_length=120,
        blank=True,
        default="",
        verbose_name="变更摘要",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        db_table = "notes_noteversion"
        verbose_name = "笔记版本"
        verbose_name_plural = "笔记版本"
        ordering: ClassVar[list[str]] = ["-version_number", "-id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["note", "-version_number"],
                name="idx_noteversion_note_ver",
            ),
        ]
        constraints: ClassVar[list[models.UniqueConstraint]] = [
            models.UniqueConstraint(
                fields=["note", "version_number"],
                name="uniq_noteversion_note_ver",
            ),
        ]

    def __str__(self) -> str:
        return f"Note#{self.note_id} v{self.version_number}"
