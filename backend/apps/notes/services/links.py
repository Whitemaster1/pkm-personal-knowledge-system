"""Markdown 双向链接解析、同步、悬空补全与软删除解绑服务。"""

import re

from django.db import transaction
from django.db.models import Q

from apps.notes.models import Note, NoteLink

MAX_WIKILINK_TITLE_LENGTH = 200
_QUERY_CHUNK_SIZE = 100

FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
WIKILINK_RE = re.compile(r"\[\[((?:(?!\[\[|\]\]|\r|\n).)+)\]\]")


def _strip_fenced_blocks(text: str) -> str:
    """按 CommonMark 围栏状态机遮蔽 fenced code block，保持字符长度与换行不变。"""
    lines = text.split("\n")
    result: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in lines:
        if not in_fence:
            match = FENCE_OPEN_RE.match(line)
            if match:
                seq, info = match.group(1), match.group(2)
                # 反引号围栏若 info string 内仍包含反引号（如 ```[[fake]]```），实为行内代码而非围栏
                if not (seq[0] == "`" and "`" in info):
                    in_fence = True
                    fence_char = seq[0]
                    fence_len = len(seq)
                    result.append(" " * len(line))
                    continue
            result.append(line)
        else:
            stripped = line.strip(" \t")
            if len(stripped) >= fence_len and set(stripped) == {fence_char}:
                in_fence = False
            result.append(" " * len(line))

    return "\n".join(result)


def _strip_inline_code(text: str) -> str:
    """按段落边界与反引号定界符长度精确遮蔽行内代码，保持字符偏移量完全一致。"""
    chunks = re.split(r"(\n[ \t]*\n)", text)
    output: list[str] = []

    for idx, chunk in enumerate(chunks):
        if idx % 2 == 1:
            output.append(chunk)
            continue

        n = len(chunk)
        i = 0
        buf: list[str] = []

        while i < n:
            ch = chunk[i]
            if ch == "\\" and i + 1 < n:
                nxt = chunk[i + 1]
                if nxt in ("\\", "`"):
                    buf.append("  ")
                    i += 2
                    continue
                if nxt == "[":
                    buf.append("\n\n")
                    i += 2
                    continue

            if ch == "`":
                tick_len = 1
                while i + tick_len < n and chunk[i + tick_len] == "`":
                    tick_len += 1

                j = i + tick_len
                close_end = -1
                while j < n:
                    if chunk[j] == "`":
                        run_len = 1
                        while j + run_len < n and chunk[j + run_len] == "`":
                            run_len += 1
                        if run_len == tick_len:
                            close_end = j + run_len
                            break
                        j += run_len
                    else:
                        j += 1

                if close_end != -1:
                    # 用换行符等长占位，避免 [[a `b` c]] 被误拼接为有效双链
                    buf.append("\n" * (close_end - i))
                    i = close_end
                else:
                    buf.append(chunk[i : i + tick_len])
                    i += tick_len
                continue

            buf.append(ch)
            i += 1

        output.append("".join(buf))

    return "".join(output)


def _mask_markdown_code(normalized_text: str) -> str:
    """遮蔽 Markdown 中的围栏代码块与行内代码，返回等长字符串。"""
    return _strip_inline_code(_strip_fenced_blocks(normalized_text))


def extract_wiki_link_titles(
    content: str,
    *,
    exclude_title: str | None = None,
) -> list[str]:
    """提取 Markdown 正文中的有效 [[标题]] 列表（跳过代码块、去重、防自链与超长保护）。"""
    if not content:
        return []

    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    masked = _mask_markdown_code(normalized)

    self_key = (exclude_title or "").strip().casefold()
    seen: set[str] = set()
    titles: list[str] = []

    for match in WIKILINK_RE.finditer(masked):
        cleaned = match.group(1).strip()
        if not cleaned or len(cleaned) > MAX_WIKILINK_TITLE_LENGTH:
            continue
        key = cleaned.casefold()
        if self_key and key == self_key:
            continue
        if key in seen:
            continue
        seen.add(key)
        titles.append(cleaned)

    return titles


def extract_wiki_link_excerpt(content: str, target_title: str) -> str:
    """在跳过代码块的前提下定位首个匹配 [[target_title]] 的上下文摘要。"""
    normalized = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    target_key = (target_title or "").strip().casefold()

    if normalized and target_key:
        masked = _mask_markdown_code(normalized)
        for match in WIKILINK_RE.finditer(masked):
            if match.group(1).strip().casefold() == target_key:
                win_start = max(0, match.start() - 40)
                win_end = min(len(normalized), match.end() + 60)
                snippet = " ".join(normalized[win_start:win_end].split())
                if win_start > 0:
                    snippet = f"...{snippet}"
                if win_end < len(normalized):
                    snippet = f"{snippet}..."
                return snippet

    plain = " ".join(normalized.split())
    return f"{plain[:120]}..." if len(plain) > 120 else plain


def sync_note_links(note: Note) -> list[NoteLink]:
    """在事务行锁内全量同步单篇笔记的出链，仅关联同 owner 未软删除的最新目标笔记。"""
    if note.pk is None or note.is_deleted:
        return []

    with transaction.atomic():
        # 仅锁定来源笔记单行，避免对目标笔记加锁造成 AB-BA 互链死锁
        locked_note = Note.objects.select_for_update().filter(pk=note.pk).first()
        if locked_note is None or locked_note.is_deleted:
            return []

        titles = extract_wiki_link_titles(
            locked_note.content,
            exclude_title=locked_note.title,
        )
        NoteLink.objects.filter(source_id=locked_note.pk).delete()
        if not titles:
            return []

        target_map: dict[str, int] = {}
        for offset in range(0, len(titles), _QUERY_CHUNK_SIZE):
            chunk = titles[offset : offset + _QUERY_CHUNK_SIZE]
            chunk_query = Q()
            for title in chunk:
                chunk_query |= Q(title__iexact=title)

            rows = (
                Note.objects.filter(
                    owner_id=locked_note.owner_id,
                    is_deleted=False,
                )
                .exclude(pk=locked_note.pk)
                .filter(chunk_query)
                .order_by("-updated_at", "-id")
                .values_list("id", "title")
            )
            for nid, ntitle in rows:
                key = (ntitle or "").strip().casefold()
                if key and key not in target_map:
                    target_map[key] = nid

        links = [
            NoteLink(
                source_id=locked_note.pk,
                target_id=target_map.get(title.casefold()),
                target_title=title,
            )
            for title in titles
        ]
        return NoteLink.objects.bulk_create(links)


def resolve_dangling_links(note: Note) -> int:
    """笔记新建、重命名或恢复时，自动补全同用户下匹配该标题的悬空双链。"""
    clean_title = (note.title or "").strip()
    if (
        note.pk is None
        or note.is_deleted
        or not clean_title
        or len(clean_title) > MAX_WIKILINK_TITLE_LENGTH
    ):
        return 0

    with transaction.atomic():
        return (
            NoteLink.objects.filter(
                source__owner_id=note.owner_id,
                target__isnull=True,
                target_title__iexact=clean_title,
            )
            .exclude(source_id=note.pk)
            .update(target_id=note.pk)
        )


def unbind_target_links(note: Note) -> int:
    """笔记软删除时解绑指向它的所有入链（置 target=None，保留 target_title 以便恢复）。"""
    if note.pk is None:
        return 0

    with transaction.atomic():
        return NoteLink.objects.filter(target_id=note.pk).update(target=None)


def unbind_mismatched_target_links(note: Note) -> int:
    """笔记改名时解绑不再与新标题大小写匹配的旧入链。"""
    if note.pk is None:
        return 0

    clean_title = (note.title or "").strip()
    with transaction.atomic():
        qs = NoteLink.objects.filter(target_id=note.pk)
        if clean_title:
            qs = qs.exclude(target_title__iexact=clean_title)
        return qs.update(target=None)
