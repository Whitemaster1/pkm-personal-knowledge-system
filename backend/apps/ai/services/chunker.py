"""Markdown 结构分块器（标题面包屑、段落边界与代码块/块级公式原子保护）。"""

from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_MAX_CHARS = 700
DEFAULT_OVERLAP_CHARS = 100

_FENCE_OPEN_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
_ATX_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})(?:\s+(.*?))?\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？.!?\n])\s*")


@dataclass(frozen=True, slots=True)
class NoteChunk:
    """单篇笔记切分后的结构化文本分块。"""

    chunk_index: int
    section_path: str
    content: str
    embed_text: str


@dataclass(frozen=True, slots=True)
class _Unit:
    text: str
    is_atomic: bool
    kind: str  # "paragraph" | "code" | "math" | "heading" | "overlap"


@dataclass(slots=True)
class _Section:
    section_path: str
    heading_line: str
    units: list[_Unit]


def _extract_overlap(text: str, overlap_chars: int) -> str:
    """从非原子文本末尾截取平滑重叠窗口，尽量对齐到空白或标点之后。"""
    if overlap_chars <= 0 or not text:
        return ""
    if len(text) <= overlap_chars:
        return text.strip()

    tail = text[-overlap_chars:]
    # 尝试从前 40% 内找到第一个分隔符，避免把词句从中间截断
    search_limit = max(1, len(tail) // 2)
    for idx in range(search_limit):
        if tail[idx] in " \t\n，。；：、,.!?;:":
            candidate = tail[idx + 1 :].strip()
            if candidate:
                return candidate
    return tail.strip()


def _split_long_paragraph(text: str, max_chars: int) -> list[_Unit]:
    """按句末标点与长度上限切分超长普通段落。"""
    if len(text) <= max_chars:
        return [_Unit(text=text, is_atomic=False, kind="paragraph")]

    parts = [p for p in _SENTENCE_SPLIT_RE.split(text) if p]
    if len(parts) <= 1:
        parts = text.splitlines() or [text]

    sub_units: list[_Unit] = []
    buffer = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(part) > max_chars:
            if buffer:
                sub_units.append(_Unit(text=buffer, is_atomic=False, kind="paragraph"))
                buffer = ""
            for start in range(0, len(part), max_chars):
                piece = part[start : start + max_chars].strip()
                if piece:
                    sub_units.append(_Unit(text=piece, is_atomic=False, kind="paragraph"))
            continue

        candidate = f"{buffer} {part}".strip() if buffer else part
        if len(candidate) <= max_chars:
            buffer = candidate
        else:
            if buffer:
                sub_units.append(_Unit(text=buffer, is_atomic=False, kind="paragraph"))
            buffer = part

    if buffer:
        sub_units.append(_Unit(text=buffer, is_atomic=False, kind="paragraph"))

    return sub_units


def _parse_sections(text: str) -> list[_Section]:
    """使用三态行解析器拆分章节，严格保护 fenced code block 与 $$ 块级公式。"""
    lines = text.split("\n")
    state = "normal"  # "normal" | "fenced_code" | "block_math"
    fence_char = ""
    fence_len = 0
    block_lines: list[str] = []
    para_lines: list[str] = []

    heading_stack: list[tuple[int, str]] = []
    current_section = _Section(section_path="", heading_line="", units=[])
    sections: list[_Section] = []

    def _flush_paragraph() -> None:
        if para_lines:
            joined = "\n".join(para_lines).strip()
            para_lines.clear()
            if joined:
                current_section.units.append(
                    _Unit(text=joined, is_atomic=False, kind="paragraph")
                )

    def _finalize_section() -> None:
        _flush_paragraph()
        if current_section.units or current_section.heading_line:
            if not current_section.units and current_section.heading_line:
                current_section.units.append(
                    _Unit(
                        text=current_section.heading_line,
                        is_atomic=False,
                        kind="heading",
                    )
                )
            sections.append(current_section)

    for line in lines:
        if state == "fenced_code":
            block_lines.append(line)
            close_pattern = rf"^\s{{0,3}}{re.escape(fence_char)}{{{fence_len},}}\s*$"
            if re.match(close_pattern, line):
                current_section.units.append(
                    _Unit(text="\n".join(block_lines), is_atomic=True, kind="code")
                )
                block_lines.clear()
                state = "normal"
            continue

        if state == "block_math":
            block_lines.append(line)
            if "$$" in line:
                current_section.units.append(
                    _Unit(text="\n".join(block_lines), is_atomic=True, kind="math")
                )
                block_lines.clear()
                state = "normal"
            continue

        # normal 状态：优先检查 fenced code block 开启
        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            info = fence_match.group(2)
            if not (marker[0] == "`" and "`" in info):
                _flush_paragraph()
                state = "fenced_code"
                fence_char = marker[0]
                fence_len = len(marker)
                block_lines = [line]
                continue

        # normal 状态：检查块级公式 $$...$$
        stripped = line.strip()
        if stripped.startswith("$$"):
            _flush_paragraph()
            if "$$" in stripped[2:]:
                current_section.units.append(
                    _Unit(text=line, is_atomic=True, kind="math")
                )
            else:
                state = "block_math"
                block_lines = [line]
            continue

        # normal 状态：检查 ATX 标题（# ~ ######）
        heading_match = _ATX_HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            raw_title = (heading_match.group(2) or "").strip()
            clean_heading = re.sub(r"(?:^|\s+)#+\s*$", "", raw_title).strip()
            if clean_heading:
                _finalize_section()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, clean_heading))
                section_path = " > ".join(item[1] for item in heading_stack)
                current_section = _Section(
                    section_path=section_path,
                    heading_line=line.strip(),
                    units=[],
                )
                continue

        # 普通空行与正文行
        if not stripped:
            _flush_paragraph()
        else:
            para_lines.append(line)

    # EOF 收尾（兼容未闭合围栏或公式）
    if state == "fenced_code" and block_lines:
        current_section.units.append(
            _Unit(text="\n".join(block_lines), is_atomic=True, kind="code")
        )
    elif state == "block_math" and block_lines:
        current_section.units.append(
            _Unit(text="\n".join(block_lines), is_atomic=True, kind="math")
        )
    _finalize_section()

    return sections


def _pack_section_units(
    units: list[_Unit],
    *,
    max_chars: int,
    overlap_chars: int,
) -> list[str]:
    """在单 section 内按长度打包单元，并仅在非原子边界应用平滑重叠。"""
    expanded: list[_Unit] = []
    for unit in units:
        if unit.is_atomic or len(unit.text) <= max_chars:
            expanded.append(unit)
        else:
            expanded.extend(_split_long_paragraph(unit.text, max_chars))

    if not expanded:
        return []

    packed: list[str] = []
    current: list[_Unit] = []
    current_len = 0

    for unit in expanded:
        if not current:
            current = [unit]
            current_len = len(unit.text)
            continue

        candidate_len = current_len + 2 + len(unit.text)
        if candidate_len <= max_chars:
            current.append(unit)
            current_len = candidate_len
            continue

        packed.append("\n\n".join(u.text for u in current))

        # 仅当上一块末尾为非原子单元且新单元也为非原子单元时注入重叠，避免污染代码块/公式
        last_unit = current[-1]
        if (
            overlap_chars > 0
            and not last_unit.is_atomic
            and not unit.is_atomic
        ):
            overlap = _extract_overlap(last_unit.text, overlap_chars)
            if overlap and len(overlap) + 2 + len(unit.text) <= max_chars:
                overlap_unit = _Unit(text=overlap, is_atomic=False, kind="overlap")
                current = [overlap_unit, unit]
                current_len = len(overlap) + 2 + len(unit.text)
                continue

        current = [unit]
        current_len = len(unit.text)

    if current:
        packed.append("\n\n".join(u.text for u in current))

    return packed


def chunk_markdown(
    content: str,
    *,
    title: str = "",
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap_chars: int = DEFAULT_OVERLAP_CHARS,
) -> list[NoteChunk]:
    """将 Markdown 正文按标题与段落结构分块，原子保护代码块与 $$ 块级公式。"""
    normalized = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    clean_title = (title or "").strip()
    if not normalized.strip():
        return []

    safe_max = max(50, int(max_chars))
    safe_overlap = max(0, min(int(overlap_chars), safe_max // 2))

    sections = _parse_sections(normalized)
    chunks: list[NoteChunk] = []
    idx = 0
    for sec in sections:
        contents = _pack_section_units(
            sec.units,
            max_chars=safe_max,
            overlap_chars=safe_overlap,
        )
        for body in contents:
            clean_body = body.strip()
            if not clean_body:
                continue
            embed_parts = [p for p in (clean_title, sec.section_path, clean_body) if p]
            chunks.append(
                NoteChunk(
                    chunk_index=idx,
                    section_path=sec.section_path,
                    content=clean_body,
                    embed_text="\n".join(embed_parts),
                )
            )
            idx += 1

    return chunks


def chunk_note_for_index(*, title: str, content: str) -> list[NoteChunk]:
    """索引与检索共用的标准分块入口，保证 (note_id, chunk_index) 一致。"""
    return chunk_markdown(
        content,
        title=title,
        max_chars=DEFAULT_MAX_CHARS,
        overlap_chars=DEFAULT_OVERLAP_CHARS,
    )
