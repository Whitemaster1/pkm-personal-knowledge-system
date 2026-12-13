"""已有标签优先的 AI 智能打标与保存自动补全服务。"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
import time
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, OperationalError, transaction

from apps.accounts.models import get_or_create_profile
from apps.ai.services.client import (
    AIConfigurationError,
    AIUpstreamError,
    create_chat_completion,
    is_ai_configured,
    parse_llm_json,
)
from apps.notes.models import HEX_COLOR_VALIDATOR, Note, Tag

logger = logging.getLogger(__name__)

MIN_AUTO_TAG_CONTENT_CHARS = 20
MIN_TAG_SUGGESTIONS = 3
MAX_TAG_SUGGESTIONS = 5
MAX_NEW_TAG_SUGGESTIONS = 2
MAX_TAG_NAME_LENGTH = 50
DEFAULT_TAG_COLOR = "#3B82F6"
NEW_TAG_PALETTE = (
    "#3B82F6",
    "#10B981",
    "#F59E0B",
    "#8B5CF6",
    "#EC4899",
    "#06B6D4",
)

_SQLITE_LOCK_MAX_RETRIES = 5
_SQLITE_LOCK_BASE_DELAY_SECONDS = 0.02


def _run_with_sqlite_lock_retry(fn):
    """遇到 SQLite 瞬时锁表（database table is locked）时执行极短指数退避重试。"""
    for attempt in range(_SQLITE_LOCK_MAX_RETRIES + 1):
        try:
            return fn()
        except OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt >= _SQLITE_LOCK_MAX_RETRIES:
                raise
            time.sleep(_SQLITE_LOCK_BASE_DELAY_SECONDS * (2**attempt))
    return None  # pragma: no cover

_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_FENCE_RE = re.compile(r"(?:```|~~~)[^\n]*")
_MD_HEADING_OR_QUOTE_RE = re.compile(r"(?m)^[ \t]*(?:#{1,6}|>+)[ \t]*")
_MD_LIST_MARKER_RE = re.compile(r"(?m)^[ \t]*(?:[-*+]|\d+\.)[ \t]+")
_MD_INLINE_SYNTAX_RE = re.compile(r"(\[\[|\]\]|[`*_~])")
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def count_effective_content_chars(content: str) -> int:
    """去除 Markdown 语法标记、链接 URL、围栏符号与全部空白后的有效字符数。"""
    text = str(content or "")
    text = _MD_IMAGE_RE.sub(r"\1", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _MD_FENCE_RE.sub(" ", text)
    text = _MD_HEADING_OR_QUOTE_RE.sub("", text)
    text = _MD_LIST_MARKER_RE.sub("", text)
    text = _MD_INLINE_SYNTAX_RE.sub("", text)
    compact = re.sub(r"\s+", "", text)
    return len(compact)


def has_substantial_content(
    content: str, *, min_chars: int = MIN_AUTO_TAG_CONTENT_CHARS
) -> bool:
    """判断笔记正文去除格式与空白后是否达到自动打标最低字数阈值。"""
    return count_effective_content_chars(content) >= min_chars


def _normalize_tag_color(raw_color: Any, fallback_index: int = 0) -> str:
    """校验并规范化十六进制标签颜色（大写），不合法时回落调色板。"""
    candidate = str(raw_color or "").strip()
    if _HEX_COLOR_RE.match(candidate):
        try:
            HEX_COLOR_VALIDATOR(candidate)
            return candidate.upper()
        except DjangoValidationError:
            pass
    return NEW_TAG_PALETTE[fallback_index % len(NEW_TAG_PALETTE)]


def _build_tag_prompt_messages(
    note: Note, existing_tags: list[Tag]
) -> list[dict[str, str]]:
    """构造已有标签优先的打标提示词，向模型完整提供当前用户已有标签。"""
    if existing_tags:
        tag_lines = "\n".join(f"- {tag.name} ({tag.color})" for tag in existing_tags)
    else:
        tag_lines = "（暂无已有标签）"

    system_prompt = (
        "你是个人知识库（PKM）智能标签助手。\n"
        "请根据笔记标题与正文，为用户推荐最合适的标签，并严格遵守以下规则：\n"
        "1. 仅返回合法 JSON 对象，格式为：{\"tags\": [{\"name\": \"标签名\", \"color\": \"#3B82F6\"}]}，"
        "禁止输出任何解释文字、前缀或多余字段。\n"
        "2. 严格优先从【已有标签列表】中挑选匹配的标签，复用时名称必须与已有标签完全一致。\n"
        "3. 仅当已有标签无法覆盖笔记核心主题时，才允许补充至多 2 个新标签。\n"
        "4. 总计推荐 3~5 个标签（若可用候选不足则尽量精简），单个标签名不超过 50 个字符，且不能大小写重复。\n"
        "5. color 必须是 6 位十六进制颜色码（例如 #3B82F6）。"
    )
    user_prompt = (
        f"【已有标签列表】\n{tag_lines}\n\n"
        f"【笔记标题】\n{(note.title or '').strip() or '无标题笔记'}\n\n"
        f"【笔记正文】\n{(note.content or '')[:4000]}"
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _parse_and_normalize_suggestions(
    raw_response: str,
    existing_tags: list[Tag],
) -> list[dict[str, Any]]:
    """解析 LLM 标签响应并强制执行已有优先、最多 2 新标签、iexact 去重与 3~5 条上限。"""
    parsed = parse_llm_json(raw_response)

    raw_items: Any = None
    if isinstance(parsed, dict):
        if isinstance(parsed.get("tags"), list):
            raw_items = parsed["tags"]
        elif isinstance(parsed.get("suggestions"), list):
            raw_items = parsed["suggestions"]
    elif isinstance(parsed, list):
        raw_items = parsed

    if not isinstance(raw_items, list):
        raise AIUpstreamError("AI 返回的标签建议格式无效：缺少 tags 列表")

    existing_by_key: dict[str, Tag] = {}
    for tag in existing_tags:
        key = (tag.name or "").strip().casefold()
        if key and key not in existing_by_key:
            existing_by_key[key] = tag

    seen_keys: set[str] = set()
    matched_existing: list[dict[str, Any]] = []
    new_candidates: list[dict[str, Any]] = []

    for idx, entry in enumerate(raw_items):
        if isinstance(entry, str):
            raw_name = entry
            raw_color = None
        elif isinstance(entry, dict):
            raw_name = entry.get("name") or entry.get("tag") or entry.get("label")
            raw_color = entry.get("color")
        else:
            continue

        if not isinstance(raw_name, str):
            continue
        name = raw_name.strip()
        if not name or "\n" in name or "\r" in name:
            continue
        if len(name) > MAX_TAG_NAME_LENGTH:
            name = name[:MAX_TAG_NAME_LENGTH].strip()
            if not name:
                continue

        key = name.casefold()
        if key in seen_keys:
            continue
        seen_keys.add(key)

        existing = existing_by_key.get(key)
        if existing is not None:
            matched_existing.append(
                {
                    "name": existing.name,
                    "is_existing": True,
                    "tag_id": existing.id,
                    "color": _normalize_tag_color(existing.color, idx),
                }
            )
        elif len(new_candidates) < MAX_NEW_TAG_SUGGESTIONS:
            new_candidates.append(
                {
                    "name": name,
                    "is_existing": False,
                    "tag_id": None,
                    "color": _normalize_tag_color(raw_color, len(new_candidates)),
                }
            )

    # 严格优先已有标签，再按最多 2 个新标签补齐至最多 5 条
    combined = matched_existing + new_candidates
    return combined[:MAX_TAG_SUGGESTIONS]


_TAG_LOCKS_GUARD = threading.Lock()
_TAG_CREATE_LOCKS: dict[tuple[Any, str], list[Any]] = {}


@contextlib.contextmanager
def _acquire_tag_bucket_lock(user_id: Any, folded_name: str):
    """基于 (user_id, casefold) 的进程内引用计数分桶锁，防止不同大小写并发建标竞态且自动回收。"""
    key = (user_id, folded_name)
    with _TAG_LOCKS_GUARD:
        entry = _TAG_CREATE_LOCKS.get(key)
        if entry is None:
            entry = [threading.Lock(), 0]
            _TAG_CREATE_LOCKS[key] = entry
        entry[1] += 1
    lock = entry[0]
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _TAG_LOCKS_GUARD:
            entry[1] -= 1
            if entry[1] <= 0 and _TAG_CREATE_LOCKS.get(key) is entry:
                _TAG_CREATE_LOCKS.pop(key, None)


def _get_or_create_tag_safe(user, *, name: str, color: str) -> Tag:
    """按 (user.id, casefold) 分桶锁 + iexact 查重 + 嵌套 savepoint 并发安全地创建标签。"""
    clean_name = (name or "").strip()[:MAX_TAG_NAME_LENGTH]
    if not clean_name:
        raise ValueError("标签名称不能为空")

    user_id = getattr(user, "pk", None)
    if user_id is None:
        user_id = getattr(user, "id", None)

    with _acquire_tag_bucket_lock(user_id, clean_name.casefold()):
        existing = Tag.objects.filter(owner=user, name__iexact=clean_name).first()
        if existing is not None:
            return existing

        try:
            with transaction.atomic():
                return Tag.objects.create(
                    owner=user,
                    name=clean_name,
                    color=_normalize_tag_color(color),
                )
        except IntegrityError:
            existing = Tag.objects.filter(owner=user, name__iexact=clean_name).first()
            if existing is not None:
                return existing
            raise


def suggest_tags_for_note(
    note: Note,
    *,
    user=None,
    apply: bool = False,
    selected_names: list[str] | None = None,
) -> dict[str, Any]:
    """为指定笔记生成（并可选应用）已有标签优先的标签建议。"""
    resolved_user = user if user is not None else note.owner
    existing_tags = _run_with_sqlite_lock_retry(
        lambda: list(Tag.objects.filter(owner=resolved_user).order_by("name", "id"))
    )
    messages = _build_tag_prompt_messages(note, existing_tags)
    raw_content, _model_name = create_chat_completion(
        messages,
        temperature=0.2,
        user=resolved_user,
    )
    suggestions = _parse_and_normalize_suggestions(raw_content, existing_tags)

    if not apply:
        return {
            "note_id": note.id,
            "applied": False,
            "suggestions": suggestions,
        }

    selected_keys: set[str] | None = None
    if selected_names is not None:
        selected_keys = {
            str(item).strip().casefold()
            for item in selected_names
            if str(item).strip()
        }

    for attempt in range(_SQLITE_LOCK_MAX_RETRIES + 1):
        resolved_tags: list[Tag] = []
        pending_updates: list[tuple[dict[str, Any], Tag]] = []
        try:
            with transaction.atomic():
                for item in suggestions:
                    item_key = item["name"].strip().casefold()
                    if selected_keys is not None and item_key not in selected_keys:
                        continue
                    tag = _get_or_create_tag_safe(
                        resolved_user,
                        name=item["name"],
                        color=item["color"],
                    )
                    pending_updates.append((item, tag))
                    resolved_tags.append(tag)

                if resolved_tags:
                    note.tags.add(*resolved_tags)
            for item, tag in pending_updates:
                item["tag_id"] = tag.id
                item["name"] = tag.name
                item["color"] = _normalize_tag_color(tag.color)
            break
        except OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt >= _SQLITE_LOCK_MAX_RETRIES:
                raise
            time.sleep(_SQLITE_LOCK_BASE_DELAY_SECONDS * (2**attempt))

    return {
        "note_id": note.id,
        "applied": True,
        "suggestions": suggestions,
    }


def auto_tag_note_if_eligible(note_id: int) -> bool:
    """后台/提交后自动打标入口：二次复核全部条件，异常仅记录日志绝不抛出。"""
    try:
        def _load_eligible_note() -> Note | None:
            candidate = (
                Note.objects.select_related("owner")
                .filter(pk=note_id, is_deleted=False)
                .first()
            )
            if candidate is None:
                return None
            if not is_ai_configured(user=candidate.owner):
                return None
            profile = get_or_create_profile(candidate.owner)
            if not profile.auto_tag_on_save:
                return None
            if candidate.tags.exists():
                return None
            if not has_substantial_content(candidate.content):
                return None
            return candidate

        note = _run_with_sqlite_lock_retry(_load_eligible_note)
        if note is None:
            return False

        result = suggest_tags_for_note(note, user=note.owner, apply=True)
        return bool(result.get("suggestions"))
    except (AIConfigurationError, AIUpstreamError) as exc:
        logger.warning("笔记 %s 自动打标跳过/上游异常: %s", note_id, exc)
        return False
    except Exception:
        logger.exception("笔记 %s 自动打标发生未预期异常", note_id)
        return False
