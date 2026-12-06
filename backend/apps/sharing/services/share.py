"""公开分享管理、密码保护、原子浏览计数与 Markdown XSS 白名单清洗服务。"""

import html
import re
from html.parser import HTMLParser

import bleach
import markdown
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.db.models import F
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.notes.models import Note
from apps.sharing.models import NoteShare, generate_share_token

UNSET = object()
_MAX_SQLITE_INT64 = 9_223_372_036_854_775_807

# 危险容器标签：连同内部文本与子树一并剥离，防止 <script>alert(1)</script> 残留载荷
_DANGEROUS_CONTAINER_TAGS = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "svg",
        "math",
        "applet",
        "xmp",
        "noscript",
        "template",
    }
)
_DANGEROUS_VOID_TAGS = frozenset({"embed", "base", "link", "meta"})

_ALLOWED_HTML_TAGS = [
    "p",
    "br",
    "hr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "blockquote",
    "pre",
    "code",
    "ul",
    "ol",
    "li",
    "dl",
    "dt",
    "dd",
    "strong",
    "b",
    "em",
    "i",
    "del",
    "s",
    "ins",
    "mark",
    "sup",
    "sub",
    "a",
    "img",
    "table",
    "thead",
    "tbody",
    "tfoot",
    "tr",
    "th",
    "td",
    "div",
    "span",
    "abbr",
]
_ALLOWED_PROTOCOLS = ["http", "https", "mailto"]
_SAFE_SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*):")
_CTRL_AND_SPACE_RE = re.compile(r"[\x00-\x20\x7f-\x9f]+")


def parse_int64_pk(*raw_values: int | str | None) -> tuple[int, ...]:
    """校验并解析 64 位有符号正整数路径参数，非法或越界统一抛 Http404。"""
    parsed: list[int] = []
    for raw in raw_values:
        if isinstance(raw, bool) or raw is None:
            raise Http404
        if isinstance(raw, str):
            text = raw.strip()
            if not text.isascii() or not text.isdigit() or len(text) > 20:
                raise Http404
            val = int(text)
        elif isinstance(raw, int):
            val = raw
        else:
            raise Http404
        if val < 1 or val > _MAX_SQLITE_INT64:
            raise Http404
        parsed.append(val)
    return tuple(parsed)


class _DangerousTagStripper(HTMLParser):
    """在 bleach.clean 前剥离 script/style/iframe/svg 等危险标签及其内部载荷。

    对成对闭合的危险容器块完整剥离标签与内部载荷；对未闭合的孤立危险开标签，
    仅剥离该开标签本身并保留其后正常内容，避免误吞后续 Markdown 正文。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._root_chunks: list[str] = []
        # 栈元素为 (tag_name, inner_chunks)：仅当遇到对应闭合标签时才丢弃整帧，
        # 若直至 EOF 仍未闭合，则按序回吐 inner_chunks（不包含危险开标签自身）。
        self._skip_stack: list[tuple[str, list[str]]] = []
        self._last_tag_start: int = 0

    def _current_target(self) -> list[str]:
        if self._skip_stack:
            return self._skip_stack[-1][1]
        return self._root_chunks

    def parse_starttag(self, i: int) -> int:
        self._last_tag_start = i
        return super().parse_starttag(i)

    def set_cdata_mode(self, elem: str) -> None:
        starttag_text = self.get_starttag_text() or ""
        search_from = self._last_tag_start + len(starttag_text)
        remaining = self.rawdata[search_from:]
        tag_pattern = re.escape(elem.lower())
        next_match = re.search(
            rf"<(?P<is_close>/\s*)?{tag_pattern}(?:[\s/>]|$)",
            remaining,
            re.IGNORECASE,
        )
        # 若闭合标签之前先出现另一个同类开标签，说明当前开标签可能未闭合，
        # 不进入 CDATA 模式而交由帧栈回吐机制保留中间正文并剥离后续闭合块。
        if next_match and next_match.group("is_close"):
            super().set_cdata_mode(elem)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in _DANGEROUS_CONTAINER_TAGS:
            self._skip_stack.append((lowered, []))
            return
        if lowered in _DANGEROUS_VOID_TAGS:
            return
        self._current_target().append(self.get_starttag_text() or f"<{tag}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in _DANGEROUS_CONTAINER_TAGS or lowered in _DANGEROUS_VOID_TAGS:
            return
        self._current_target().append(self.get_starttag_text() or f"<{tag} />")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if self._skip_stack:
            if any(frame_tag == lowered for frame_tag, _ in self._skip_stack):
                while self._skip_stack:
                    popped_tag, _ = self._skip_stack.pop()
                    if popped_tag == lowered:
                        break
                return
            if lowered in _DANGEROUS_VOID_TAGS or lowered in _DANGEROUS_CONTAINER_TAGS:
                return
            self._current_target().append(f"</{tag}>")
            return
        if lowered in _DANGEROUS_VOID_TAGS or lowered in _DANGEROUS_CONTAINER_TAGS:
            return
        self._root_chunks.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self._current_target().append(data)

    def handle_entityref(self, name: str) -> None:
        self._current_target().append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._current_target().append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        # 注释统一丢弃
        return

    def close(self) -> None:
        super().close()
        if self._skip_stack:
            for _, inner_chunks in self._skip_stack:
                self._root_chunks.extend(inner_chunks)
            self._skip_stack.clear()

    def get_html(self) -> str:
        return "".join(self._root_chunks)


def _check_single_url_candidate(candidate: str) -> bool:
    """对单个 URL 字符串执行空白/控制字符剥离与安全协议/相对路径校验。"""
    compact = _CTRL_AND_SPACE_RE.sub("", candidate).strip()
    if not compact:
        return False
    # 拦截所有反斜杠开头以及 WHATWG URL 规范下等效为协议相对外链的 //、/\、\/ 前缀
    if compact.startswith("\\") or compact[:2].replace("\\", "/") == "//":
        return False
    if compact.startswith(("/", "#")):
        return True
    match = _SAFE_SCHEME_RE.match(compact)
    if match:
        return match.group(1).lower() in _ALLOWED_PROTOCOLS
    return True


def _is_safe_url(value: str) -> bool:
    """校验 URL 属性值：先执行 HTML 实体解码，仅放行 http/https/mailto 与安全站内相对路径。"""
    if value is None:
        return False
    decoded = html.unescape(value)
    return _check_single_url_candidate(value) and _check_single_url_candidate(decoded)


def _filter_html_attribute(tag: str, name: str, value: str) -> bool:
    """bleach 精确属性白名单过滤器，拦截 on*、style 与危险 URL 协议。"""
    attr_name = name.lower()
    if attr_name.startswith("on") or attr_name in {"style", "srcdoc", "formaction"}:
        return False

    if tag == "a":
        if attr_name == "href":
            return _is_safe_url(value)
        return attr_name in {"title", "rel"}

    if tag == "img":
        if attr_name == "src":
            return _is_safe_url(value)
        if attr_name in {"width", "height"}:
            return value.strip().isdigit()
        return attr_name in {"alt", "title"}

    if tag in {"code", "pre", "div", "span"}:
        return attr_name == "class"

    if tag == "ol":
        return attr_name in {"class", "start"} and (
            attr_name != "start" or value.strip().isdigit()
        )

    if tag == "li":
        return attr_name in {"class", "value"} and (
            attr_name != "value" or value.strip().isdigit()
        )

    if tag in {"th", "td"}:
        if attr_name in {"colspan", "rowspan"}:
            return value.strip().isdigit()
        if attr_name == "align":
            return value.strip().lower() in {"left", "center", "right", "justify"}
        return False

    if tag == "abbr":
        return attr_name == "title"

    return False


def render_safe_markdown(content: str) -> str:
    """将 Markdown 正文渲染为经严格白名单过滤的安全 HTML。"""
    raw_html = markdown.markdown(
        content or "",
        extensions=[
            "fenced_code",
            "tables",
            "footnotes",
            "def_list",
            "abbr",
            "sane_lists",
            "nl2br",
        ],
    )
    stripper = _DangerousTagStripper()
    stripper.feed(raw_html)
    stripper.close()
    pre_cleaned = stripper.get_html()

    return bleach.clean(
        pre_cleaned,
        tags=_ALLOWED_HTML_TAGS,
        attributes=_filter_html_attribute,
        protocols=_ALLOWED_PROTOCOLS,
        strip=True,
        strip_comments=True,
    )


def _apply_share_fields(
    share: NoteShare,
    *,
    is_active=UNSET,
    expires_at=UNSET,
    password=UNSET,
) -> None:
    """应用公开分享的通用更新字段（含 password 三态语义）。"""
    if is_active is not UNSET and is_active is not None:
        share.is_active = bool(is_active)
    if expires_at is not UNSET:
        share.expires_at = expires_at
    if password is not UNSET and password is not None:
        if password == "":
            share.password_hash = ""
        else:
            share.password_hash = make_password(password)


def upsert_note_share(
    user,
    note_id: int,
    *,
    is_active=UNSET,
    expires_at=UNSET,
    password=UNSET,
) -> tuple[NoteShare, bool]:
    """为当前用户的活跃笔记创建或更新公开分享配置，返回 (share, created)。"""
    (parsed_note_id,) = parse_int64_pk(note_id)
    note = get_object_or_404(Note, pk=parsed_note_id, owner=user, is_deleted=False)

    with transaction.atomic():
        share = (
            NoteShare.objects.select_for_update()
            .filter(owner=user, note=note)
            .first()
        )
        if share is not None:
            _apply_share_fields(
                share,
                is_active=is_active,
                expires_at=expires_at,
                password=password,
            )
            share.save()
            return share, False

        token = generate_share_token()
        while NoteShare.objects.filter(token=token).exists():
            token = generate_share_token()

        share = NoteShare(
            owner=user,
            note=note,
            token=token,
            is_active=True if is_active is UNSET or is_active is None else bool(is_active),
            expires_at=None if expires_at is UNSET else expires_at,
        )
        _apply_share_fields(share, password=password)
        share.save()
        return share, True


def update_note_share(
    share: NoteShare,
    *,
    is_active=UNSET,
    expires_at=UNSET,
    password=UNSET,
) -> NoteShare:
    """更新既有分享记录的配置并返回最新对象。"""
    _apply_share_fields(
        share,
        is_active=is_active,
        expires_at=expires_at,
        password=password,
    )
    share.save()
    return share


def _resolve_author_name(owner) -> str:
    """安全解析作者显示名称（nickname 优先，回退 username），绝不暴露邮箱且不写库。"""
    nickname = (
        UserProfile.objects.filter(user_id=owner.pk)
        .values_list("nickname", flat=True)
        .first()
    )
    cleaned = (nickname or "").strip()
    return cleaned or owner.username


def access_public_share(
    token: str,
    *,
    is_post: bool = False,
    password: str | None = None,
) -> tuple[int, dict]:
    """校验公开分享链接、处理过期/密码门禁、原子递增浏览数并返回响应状态码与载荷。"""
    share = (
        NoteShare.objects.select_related("note", "note__category", "owner")
        .prefetch_related("note__tags")
        .filter(token=token)
        .first()
    )
    if share is None or not share.is_active or share.note.is_deleted:
        raise Http404

    # 过期检查必须在密码检查之前执行
    if share.expires_at is not None and timezone.now() >= share.expires_at:
        return 410, {
            "detail": "该分享链接已过期",
            "code": "share_expired",
        }

    author_name = _resolve_author_name(share.owner)

    if share.password_hash:
        if not is_post:
            return 200, {
                "requires_password": True,
                "title": share.note.title,
                "expires_at": share.expires_at,
                "author_name": author_name,
            }
        if not password or not check_password(password, share.password_hash):
            return 403, {
                "detail": "访问密码错误",
                "code": "invalid_share_password",
            }

    NoteShare.objects.filter(pk=share.pk).update(view_count=F("view_count") + 1)
    share.refresh_from_db(fields=["view_count"])

    note = share.note
    rendered_html = render_safe_markdown(note.content)
    return 200, {
        "requires_password": False,
        "title": note.title,
        "content": note.content,
        "rendered_html": rendered_html,
        "author_name": author_name,
        "category_name": note.category.name if note.category is not None else None,
        "tags": [
            {"name": tag.name, "color": tag.color}
            for tag in note.tags.all()
        ],
        "updated_at": note.updated_at,
        "expires_at": share.expires_at,
        "view_count": share.view_count,
    }
