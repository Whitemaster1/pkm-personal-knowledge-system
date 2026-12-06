"""M6 公开分享、MD/ZIP 导出与 .md/.zip/.pdf 批量导入完整自动化测试。"""

import io
import logging
import zipfile
from datetime import timedelta
from urllib.parse import unquote

import pytest
import yaml
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from pypdf import PdfWriter
from rest_framework.test import APIClient

from apps.accounts.models import UserProfile
from apps.notes.models import Category, Note, NoteLink, Tag, compute_note_content_hash
from apps.sharing.models import NoteShare

User = get_user_model()


def _create_authed_client(
    username: str,
    *,
    password: str = "StrongPass123!",
    email: str = "",
    nickname: str = "",
) -> tuple:
    """创建测试用户并返回 (user, 已携带 JWT Bearer 的 APIClient)。"""
    user = User.objects.create_user(username=username, password=password, email=email)
    if nickname:
        UserProfile.objects.update_or_create(user=user, defaults={"nickname": nickname})
    client = APIClient()
    login_resp = client.post(
        "/api/auth/login/",
        {"username": username, "password": password},
        format="json",
    )
    assert login_resp.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_resp.json()['access']}")
    return user, client


def _make_text_pdf(text: str) -> bytes:
    """构造可被 pypdf 提取纯文本的极简合法单页 PDF 字节流。"""
    stream_bytes = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        (
            b"4 0 obj\n<< /Length "
            + str(len(stream_bytes)).encode("ascii")
            + b" >>\nstream\n"
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(buf)


def _make_blank_pdf() -> bytes:
    """构造无任何可选文本的空白/纯扫描模拟 PDF。"""
    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(buf)
    return buf.getvalue()


@pytest.mark.django_db
def test_share_export_import_auth_isolation_and_int64_pk():
    """验证未登录 401、禁止 POST /api/shares/、跨用户/软删除 404 隔离与超 64 位 pk 防御。"""
    user_a, client_a = _create_authed_client("share_iso_a")
    user_b, _ = _create_authed_client("share_iso_b")

    note_a = Note.objects.create(owner=user_a, title="A 的活跃笔记", content="正文 A")
    trashed_a = Note.objects.create(
        owner=user_a,
        title="A 的回收站笔记",
        content="已删除",
        is_deleted=True,
        deleted_at=timezone.now(),
    )
    note_b = Note.objects.create(owner=user_b, title="B 的活跃笔记", content="正文 B")
    share_b = NoteShare.objects.create(owner=user_b, note=note_b)
    trashed_share_a = NoteShare.objects.create(owner=user_a, note=trashed_a)

    anon = APIClient()
    for method, url in (
        ("post", f"/api/notes/{note_a.id}/share/"),
        ("get", "/api/shares/"),
        ("patch", f"/api/shares/{share_b.id}/"),
        ("delete", f"/api/shares/{share_b.id}/"),
        ("get", f"/api/notes/{note_a.id}/export/md/"),
        ("get", "/api/export/zip/"),
        ("post", "/api/notes/import/"),
    ):
        assert getattr(anon, method)(url).status_code == 401

    # 禁止直接 POST /api/shares/ 绕过笔记归属校验
    assert (
        client_a.post("/api/shares/", {"note": note_a.id}, format="json").status_code
        == 405
    )

    # 跨用户与已软删除笔记统一返回 404
    assert client_a.post(f"/api/notes/{note_b.id}/share/", {}, format="json").status_code == 404
    assert client_a.post(f"/api/notes/{trashed_a.id}/share/", {}, format="json").status_code == 404
    assert client_a.get(f"/api/notes/{note_b.id}/export/md/").status_code == 404
    assert client_a.get(f"/api/notes/{trashed_a.id}/export/md/").status_code == 404

    assert client_a.get(f"/api/shares/{share_b.id}/").status_code == 404
    assert client_a.patch(f"/api/shares/{share_b.id}/", {"is_active": False}, format="json").status_code == 404
    assert client_a.delete(f"/api/shares/{share_b.id}/").status_code == 404
    assert client_a.patch(f"/api/shares/{trashed_share_a.id}/", {"is_active": False}, format="json").status_code == 404
    assert client_a.delete(f"/api/shares/{trashed_share_a.id}/").status_code == 404

    # 非法或超 64 位整数 pk 统一返 404 而非 500
    overflow_pk = "99999999999999999999999"
    for bad_pk in ("0", "abc", overflow_pk):
        assert client_a.post(f"/api/notes/{bad_pk}/share/", {}, format="json").status_code == 404
        assert client_a.get(f"/api/notes/{bad_pk}/export/md/").status_code == 404
        assert client_a.patch(f"/api/shares/{bad_pk}/", {}, format="json").status_code == 404
        assert client_a.delete(f"/api/shares/{bad_pk}/").status_code == 404


@pytest.mark.django_db
def test_share_crud_password_tristate_and_list_ordering():
    """验证公开分享创建/复用更新、密码三态语义、倒序列表与物理删除重建令牌。"""
    user, client = _create_authed_client("share_crud_user")
    note1 = Note.objects.create(owner=user, title="笔记一", content="内容 1")
    note2 = Note.objects.create(owner=user, title="笔记二", content="内容 2")
    trashed = Note.objects.create(
        owner=user,
        title="已删除笔记",
        content="不应出现在列表",
        is_deleted=True,
        deleted_at=timezone.now(),
    )
    NoteShare.objects.create(owner=user, note=trashed)

    # 新建返 201，密码哈希存库且保留空白字符（不 trim）
    create_resp = client.post(
        f"/api/notes/{note1.id}/share/",
        {"password": "  Secret 123  ", "is_active": True},
        format="json",
    )
    assert create_resp.status_code == 201
    data1 = create_resp.json()
    assert data1["note_id"] == note1.id
    assert data1["note_title"] == "笔记一"
    assert data1["share_path"] == f"/share/{data1['token']}"
    assert data1["has_password"] is True
    assert data1["is_active"] is True
    assert data1["is_expired"] is False
    assert data1["view_count"] == 0

    share1 = NoteShare.objects.get(pk=data1["id"])
    assert share1.password_hash != "  Secret 123  "
    assert check_password("  Secret 123  ", share1.password_hash)

    # 再次 POST 同一笔记返 200 复用，传 password=None 保持密码不变
    upsert_resp = client.post(
        f"/api/notes/{note1.id}/share/",
        {"password": None, "is_active": False},
        format="json",
    )
    assert upsert_resp.status_code == 200
    assert upsert_resp.json()["token"] == data1["token"]
    assert upsert_resp.json()["has_password"] is True
    assert upsert_resp.json()["is_active"] is False

    # PATCH 省略 password 也保持原密码不变
    patch_keep = client.patch(
        f"/api/shares/{share1.id}/",
        {"is_active": True},
        format="json",
    )
    assert patch_keep.status_code == 200
    assert patch_keep.json()["has_password"] is True
    assert patch_keep.json()["is_active"] is True

    # PATCH 传 "" 清除密码
    patch_clear = client.patch(
        f"/api/shares/{share1.id}/",
        {"password": ""},
        format="json",
    )
    assert patch_clear.status_code == 200
    assert patch_clear.json()["has_password"] is False
    share1.refresh_from_db()
    assert share1.password_hash == ""

    # 创建第二条分享，校验 GET /api/shares/ 不分页、过滤软删除、按 -created_at,-id 倒序
    create_resp2 = client.post(f"/api/notes/{note2.id}/share/", {}, format="json")
    assert create_resp2.status_code == 201
    list_resp = client.get("/api/shares/")
    assert list_resp.status_code == 200
    list_data = list_resp.json()
    assert isinstance(list_data, list)
    assert [item["note_id"] for item in list_data] == [note2.id, note1.id]

    # DELETE 物理删除后重新创建应生成新 token
    del_resp = client.delete(f"/api/shares/{share1.id}/")
    assert del_resp.status_code == 204
    recreate_resp = client.post(f"/api/notes/{note1.id}/share/", {}, format="json")
    assert recreate_resp.status_code == 201
    assert recreate_resp.json()["token"] != data1["token"]


@pytest.mark.django_db
def test_public_share_access_security_password_expiry_and_xss():
    """验证匿名访问（免疫失效 JWT）、过期 410 先于密码 403、view_count 递增、不泄邮箱与 XSS 过滤。"""
    user, client = _create_authed_client(
        "public_author",
        email="secret_author@example.com",
        nickname="知识库作者",
    )
    tag = Tag.objects.create(owner=user, name="安全", color="#10B981")
    cat = Category.objects.create(owner=user, name="公开专栏")
    md_content = (
        "# 公开标题\n\n"
        "站内图片：![图](/media/attachments/2026/12/a.png)\n\n"
        "站内链接：[附件](/media/attachments/2026/12/doc.pdf)\n\n"
        "外链：[官网](https://example.com)\n\n"
        "危险链接：[js](javascript:alert(1)) [vb](vbscript:1) [data](data:text/html,evil)\n\n"
        "<script>alert(1)</script>\n\n"
        "<iframe src='https://evil.com'>iframe载荷</iframe>\n\n"
        "<svg onload='alert(2)'><script>alert(3)</script></svg>\n\n"
        "<style>body{display:none}</style>\n\n"
        "<form action='https://evil.com'><button>提交</button></form>\n\n"
        "<img src='/media/attachments/2026/12/b.png' onerror='alert(4)' style='color:red' />\n\n"
        "```html\n<script>alert('in_code_block')</script>\n```\n"
    )
    note = Note.objects.create(
        owner=user,
        category=cat,
        title="公开安全测试",
        content=md_content,
    )
    note.tags.add(tag)

    share_resp = client.post(f"/api/notes/{note.id}/share/", {}, format="json")
    assert share_resp.status_code == 201
    token = share_resp.json()["token"]
    share_id = share_resp.json()["id"]

    # 携带失效 JWT 访问匿名接口不应被 401 拦截
    stale_anon = APIClient()
    stale_anon.credentials(HTTP_AUTHORIZATION="Bearer invalid.expired.jwt")

    r1 = stale_anon.get(f"/api/share/{token}/")
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["requires_password"] is False
    assert body1["title"] == "公开安全测试"
    assert body1["author_name"] == "知识库作者"
    assert "secret_author@example.com" not in str(body1)
    assert body1["category_name"] == "公开专栏"
    assert body1["tags"] == [{"name": "安全", "color": "#10B981"}]
    assert body1["view_count"] == 1

    # 严格 XSS 断言：危险标签与载荷、on*、style、危险协议全清除；站内相对路径与代码块保留
    rendered = body1["rendered_html"]
    assert "<script" not in rendered.lower()
    assert "alert(1)" not in rendered
    assert "alert(2)" not in rendered
    assert "alert(3)" not in rendered
    assert "<iframe" not in rendered.lower()
    assert "<svg" not in rendered.lower()
    assert "<style" not in rendered.lower()
    assert "<form" not in rendered.lower()
    assert "onerror" not in rendered.lower()
    assert "style=" not in rendered.lower()
    assert "javascript:" not in rendered.lower()
    assert "vbscript:" not in rendered.lower()
    assert "data:text/html" not in rendered.lower()
    assert "/media/attachments/2026/12/a.png" in rendered
    assert "/media/attachments/2026/12/doc.pdf" in rendered
    assert "/media/attachments/2026/12/b.png" in rendered
    assert "https://example.com" in rendered
    assert "&lt;script&gt;alert('in_code_block')&lt;/script&gt;" in rendered

    # 二次访问 view_count 原子递增为 2
    r2 = stale_anon.get(f"/api/share/{token}/")
    assert r2.status_code == 200
    assert r2.json()["view_count"] == 2

    # 开启密码保护：GET 不泄露正文且不加 view_count；POST 错误返 403；正确返 200 且递增
    assert (
        client.patch(
            f"/api/shares/{share_id}/",
            {"password": "OpenSesame"},
            format="json",
        ).status_code
        == 200
    )
    gate_get = stale_anon.get(f"/api/share/{token}/")
    assert gate_get.status_code == 200
    gate_data = gate_get.json()
    assert gate_data == {
        "requires_password": True,
        "title": "公开安全测试",
        "expires_at": None,
        "author_name": "知识库作者",
    }
    assert NoteShare.objects.get(pk=share_id).view_count == 2

    wrong_post = stale_anon.post(
        f"/api/share/{token}/",
        {"password": "WrongPassword"},
        format="json",
    )
    assert wrong_post.status_code == 403
    assert wrong_post.json()["code"] == "invalid_share_password"
    assert NoteShare.objects.get(pk=share_id).view_count == 2

    ok_post = stale_anon.post(
        f"/api/share/{token}/",
        {"password": "OpenSesame"},
        format="json",
    )
    assert ok_post.status_code == 200
    assert ok_post.json()["requires_password"] is False
    assert ok_post.json()["view_count"] == 3

    # 过期检查必须在密码检查之前：同时设过期后，GET/POST 均返 410
    past_iso = (timezone.now() - timedelta(minutes=5)).isoformat()
    assert (
        client.patch(
            f"/api/shares/{share_id}/",
            {"expires_at": past_iso},
            format="json",
        ).status_code
        == 200
    )
    exp_get = stale_anon.get(f"/api/share/{token}/")
    assert exp_get.status_code == 410
    assert exp_get.json()["code"] == "share_expired"
    exp_post = stale_anon.post(
        f"/api/share/{token}/",
        {"password": "WrongPassword"},
        format="json",
    )
    assert exp_post.status_code == 410
    assert exp_post.json()["code"] == "share_expired"

    # 关闭分享 / 软删除笔记 / 不存在 token 统一返 404
    assert (
        client.patch(
            f"/api/shares/{share_id}/",
            {"is_active": False, "expires_at": None},
            format="json",
        ).status_code
        == 200
    )
    assert stale_anon.get(f"/api/share/{token}/").status_code == 404

    assert (
        client.patch(
            f"/api/shares/{share_id}/",
            {"is_active": True},
            format="json",
        ).status_code
        == 200
    )
    assert client.delete(f"/api/notes/{note.id}/").status_code == 204
    assert stale_anon.get(f"/api/share/{token}/").status_code == 404
    assert stale_anon.get("/api/share/non-existent-token-xyz/").status_code == 404


@pytest.mark.django_db
def test_export_single_md_and_category_tree_zip():
    """验证单篇 .md Frontmatter/RFC 5987 响应头，以及分类树 .zip 导出、重名去重与防穿越。"""
    user_a, client_a = _create_authed_client("export_user_a")
    user_b, _ = _create_authed_client("export_user_b")

    root_cat = Category.objects.create(owner=user_a, name="技术/笔记:测试")
    child_cat = Category.objects.create(owner=user_a, name="..", parent=root_cat)
    empty_cat = Category.objects.create(owner=user_a, name="空分类")
    other_cat = Category.objects.create(owner=user_b, name="B 的分类")

    t1 = Tag.objects.create(owner=user_a, name="Django")
    t2 = Tag.objects.create(owner=user_a, name="架构")

    note_md = Note.objects.create(
        owner=user_a,
        category=root_cat,
        title='中文标题:导出/测试"引号',
        content="正文第一行\n\n## 小节",
    )
    note_md.tags.add(t1, t2)

    # 同分类不区分大小写重名笔记
    Note.objects.create(owner=user_a, category=child_cat, title="Readme", content="r1")
    Note.objects.create(owner=user_a, category=child_cat, title="readme", content="r2")
    Note.objects.create(owner=user_a, category=child_cat, title="README", content="r3")

    # 未分类与软删除笔记
    Note.objects.create(owner=user_a, category=None, title="游离笔记", content="未分类正文")
    Note.objects.create(
        owner=user_a,
        category=root_cat,
        title="软删除笔记",
        content="不应导出",
        is_deleted=True,
        deleted_at=timezone.now(),
    )

    # 1. 单篇 Markdown 导出
    md_resp = client_a.get(f"/api/notes/{note_md.id}/export/md/")
    assert md_resp.status_code == 200
    assert md_resp["Content-Type"].startswith("text/markdown")
    cd = md_resp["Content-Disposition"]
    assert "attachment;" in cd
    assert "filename*=" in cd
    assert "\r" not in cd and "\n" not in cd
    utf8_part = cd.split("filename*=UTF-8''", 1)[1]
    assert "/" not in unquote(utf8_part)

    raw_md = md_resp.content.decode("utf-8")
    assert raw_md.startswith("---\n")
    _, fm_yaml, body = raw_md.split("---\n", 2)
    parsed_fm = yaml.safe_load(fm_yaml)
    assert parsed_fm["title"] == '中文标题:导出/测试"引号'
    assert parsed_fm["category"] == "技术/笔记:测试"
    assert set(parsed_fm["tags"]) == {"Django", "架构"}
    assert "created_at" in parsed_fm and "updated_at" in parsed_fm
    assert "正文第一行" in body

    # 2. 全量 ZIP 导出：校验目录树、空分类、未分类、重名去重、防穿越
    zip_resp = client_a.get("/api/export/zip/")
    assert zip_resp.status_code == 200
    assert zip_resp["Content-Type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
        names = zf.namelist()
        # 不得出现任何 .. 或前导 / 或软删除笔记
        for entry in names:
            assert not entry.startswith("/")
            assert ".." not in entry.split("/")
            assert "软删除笔记" not in entry

        file_names = [n for n in names if not n.endswith("/")]
        assert len(file_names) == 5
        assert any(n.startswith("未分类/") and n.endswith("游离笔记.md") for n in file_names)
        assert f"{empty_cat.name}/" in names

        # 确认 3 篇大小写重名笔记全部落盘并自动追加 (1) / (2)
        child_files = sorted(
            n for n in file_names if n.startswith("技术_笔记_测试/未命名分类/")
        )
        assert len(child_files) == 3
        assert any("(1).md" in n for n in child_files)
        assert any("(2).md" in n for n in child_files)

    # 3. 按分类 + include_children 筛选、unclassified、他人分类与非法参数
    only_root = client_a.get(f"/api/export/zip/?category={root_cat.id}&include_children=false")
    assert only_root.status_code == 200
    with zipfile.ZipFile(io.BytesIO(only_root.content), "r") as zf:
        assert len([n for n in zf.namelist() if not n.endswith("/")]) == 1

    with_children = client_a.get(f"/api/export/zip/?category={root_cat.id}&include_children=true")
    assert with_children.status_code == 200
    with zipfile.ZipFile(io.BytesIO(with_children.content), "r") as zf:
        assert len([n for n in zf.namelist() if not n.endswith("/")]) == 4

    unclassified = client_a.get("/api/export/zip/?category=unclassified")
    assert unclassified.status_code == 200
    with zipfile.ZipFile(io.BytesIO(unclassified.content), "r") as zf:
        assert [n for n in zf.namelist() if not n.endswith("/")] == ["未分类/游离笔记.md"]

    other_zip = client_a.get(f"/api/export/zip/?category={other_cat.id}")
    assert other_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(other_zip.content), "r") as zf:
        assert zf.namelist() == []

    for bad_query in (
        "?category=abc",
        "?category=-1",
        "?category=99999999999999999999999",
        "?include_children=maybe",
    ):
        assert client_a.get(f"/api/export/zip/{bad_query}").status_code == 400


@pytest.mark.django_db
def test_import_md_zip_pdf_with_links_graph_and_security_rollback(settings):
    """验证 .md/.zip/.pdf 批量导入、双链/图谱联动、扫描 PDF 跳过及 Zip Bomb/穿越原子回滚。"""
    user_a, client_a = _create_authed_client("import_user_a")
    user_b, _ = _create_authed_client("import_user_b")

    existing_tag = Tag.objects.create(owner=user_a, name="Python", color="#3B82F6")
    base_cat = Category.objects.create(owner=user_a, name="导入根")
    other_cat = Category.objects.create(owner=user_b, name="他人根")

    # 预先创建一篇带悬空双链的笔记，验证导入目标笔记后自动补全悬空链接
    dangling_source = Note.objects.create(
        owner=user_a,
        title="既有悬空来源",
        content="等待接入 [[目标双链笔记]]",
    )
    from apps.notes.services.links import sync_note_links

    sync_note_links(dangling_source)
    assert NoteLink.objects.filter(source=dangling_source, target__isnull=True).count() == 1

    # 1. 请求级非法：空上传 / 空文件 / 不支持扩展名 / 超 10MB / 他人分类 -> 400
    assert client_a.post("/api/notes/import/", {}, format="multipart").status_code == 400
    assert (
        client_a.post(
            "/api/notes/import/",
            {"file": SimpleUploadedFile("empty.md", b"", content_type="text/markdown")},
            format="multipart",
        ).status_code
        == 400
    )
    assert (
        client_a.post(
            "/api/notes/import/",
            {"files": SimpleUploadedFile("bad.exe", b"mz", content_type="application/octet-stream")},
            format="multipart",
        ).status_code
        == 400
    )
    assert (
        client_a.post(
            "/api/notes/import/",
            {
                "files": SimpleUploadedFile("ok.md", b"# Hi", content_type="text/markdown"),
                "category": other_cat.id,
            },
            format="multipart",
        ).status_code
        == 400
    )
    oversized = b"x" * (settings.MAX_ATTACHMENT_SIZE + 1)
    assert (
        client_a.post(
            "/api/notes/import/",
            {"file": SimpleUploadedFile("huge.md", oversized, content_type="text/markdown")},
            format="multipart",
        ).status_code
        == 400
    )

    # 2. 单纯上传空白/纯扫描 PDF -> 200 OK 且不建笔记，返回友好 skipped 与 errors
    blank_pdf_resp = client_a.post(
        "/api/notes/import/",
        {"file": SimpleUploadedFile("scan_only.pdf", _make_blank_pdf(), content_type="application/pdf")},
        format="multipart",
    )
    assert blank_pdf_resp.status_code == 200
    blank_data = blank_pdf_resp.json()
    assert blank_data["imported_count"] == 0
    assert blank_data["skipped_count"] == 1
    assert blank_data["notes"] == []
    assert blank_data["errors"][0]["file"] == "scan_only.pdf"
    assert "扫描" in blank_data["errors"][0]["reason"]

    # 3. 混合批量导入：.md (Frontmatter + BOM + iexact Tag) + .pdf (可提取文本) + .zip (嵌套目录 + __MACOSX + CP437 GBK + 相互双链)
    md_bytes = (
        "\ufeff---\n"
        "title: 目标双链笔记\n"
        "tags:\n"
        "  - python\n"
        "  - 新标签\n"
        "---\n\n"
        "关联到 [[ZIP 内子笔记]]"
    ).encode("utf-8")

    pdf_bytes = _make_text_pdf("Imported PDF Content")

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("__MACOSX/._ghost.md", b"ignored")
        zf.writestr(".DS_Store", b"ignored")
        zf.writestr("sub/.hidden.md", b"ignored")
        zf.writestr("Backend/SubDir/inner.md", "---\ntitle: ZIP 内子笔记\n---\n\n引用 [[目标双链笔记]]")

    # 额外构造一个未设 UTF-8 标志位的 CP437->GBK 中文目录 ZIP 包
    gbk_path_bytes = "中文目录/中文笔记.md".encode("gbk")
    gbk_placeholder = b"Z" * len(gbk_path_bytes)
    gbk_zip_buf = io.BytesIO()
    with zipfile.ZipFile(gbk_zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(gbk_placeholder.decode("ascii"), b"# GBK Content")
    gbk_zip_raw = gbk_zip_buf.getvalue().replace(gbk_placeholder, gbk_path_bytes)

    mix_resp = client_a.post(
        "/api/notes/import/",
        {
            "files": [
                SimpleUploadedFile("a.md", md_bytes, content_type="text/markdown"),
                SimpleUploadedFile("doc.pdf", pdf_bytes, content_type="application/pdf"),
                SimpleUploadedFile("scan.pdf", _make_blank_pdf(), content_type="application/pdf"),
                SimpleUploadedFile("bundle.zip", zip_buf.getvalue(), content_type="application/zip"),
                SimpleUploadedFile("gbk_bundle.zip", gbk_zip_raw, content_type="application/zip"),
            ],
            "category": base_cat.id,
        },
        format="multipart",
    )
    assert mix_resp.status_code == 201
    mix_data = mix_resp.json()
    assert mix_data["imported_count"] == 4
    assert mix_data["skipped_count"] == 1
    assert len(mix_data["notes"]) == 4

    # 校验标签 iexact 复用、分类树映射、content_hash 与双链/图谱联动
    target_note = Note.objects.get(owner=user_a, title="目标双链笔记")
    assert target_note.category_id == base_cat.id
    assert target_note.content_hash == compute_note_content_hash(
        target_note.title, target_note.content
    )
    tag_ids = set(target_note.tags.values_list("id", flat=True))
    assert existing_tag.id in tag_ids
    assert Tag.objects.filter(owner=user_a, name__iexact="python").count() == 1
    assert Category.objects.filter(owner=user_a, parent=base_cat, name="中文目录").exists()
    assert Note.objects.filter(owner=user_a, title="中文笔记").exists()

    # 既有悬空链接已补全，且同批导入互链已反映到知识图谱
    dangling_link = NoteLink.objects.get(source=dangling_source)
    assert dangling_link.target_id == target_note.id
    zip_inner = Note.objects.get(owner=user_a, title="ZIP 内子笔记")
    assert NoteLink.objects.filter(source=target_note, target=zip_inner).exists()
    assert NoteLink.objects.filter(source=zip_inner, target=target_note).exists()

    graph_resp = client_a.get("/api/graph/")
    assert graph_resp.status_code == 200
    edges = {(e["source"], e["target"]) for e in graph_resp.json()["links"]}
    assert (dangling_source.id, target_note.id) in edges
    assert (target_note.id, zip_inner.id) in edges
    assert (zip_inner.id, target_note.id) in edges

    # 4. 安全拦截 + 事务原子回滚（同批含合法 md 与恶意 zip，失败时合法 md 也不得落库）
    notes_before = Note.objects.filter(owner=user_a).count()
    cats_before = Category.objects.filter(owner=user_a).count()

    # 4a. 坏 ZIP
    assert (
        client_a.post(
            "/api/notes/import/",
            {
                "files": [
                    SimpleUploadedFile("rollback1.md", b"# Rollback", content_type="text/markdown"),
                    SimpleUploadedFile("corrupt.zip", b"not-a-zip", content_type="application/zip"),
                ]
            },
            format="multipart",
        ).status_code
        == 400
    )

    # 4b. .. 路径穿越 & 绝对路径 & symlink
    for malicious_name, is_symlink in (
        ("sub/../../evil.md", False),
        ("/etc/passwd.md", False),
        ("C:\\evil.md", False),
        ("link.md", True),
    ):
        mal_buf = io.BytesIO()
        with zipfile.ZipFile(mal_buf, "w") as zf:
            zinfo = zipfile.ZipInfo(malicious_name)
            if is_symlink:
                zinfo.external_attr = (0o120777 << 16)
            zf.writestr(zinfo, b"evil")
        assert (
            client_a.post(
                "/api/notes/import/",
                {
                    "files": [
                        SimpleUploadedFile("rollback2.md", b"# Rollback", content_type="text/markdown"),
                        SimpleUploadedFile("evil.zip", mal_buf.getvalue(), content_type="application/zip"),
                    ]
                },
                format="multipart",
            ).status_code
            == 400
        )

    # 4c. 超过 200 条目限制
    many_buf = io.BytesIO()
    with zipfile.ZipFile(many_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(201):
            zf.writestr(f"n_{i}.md", b"hi")
    assert (
        client_a.post(
            "/api/notes/import/",
            {"file": SimpleUploadedFile("many.zip", many_buf.getvalue(), content_type="application/zip")},
            format="multipart",
        ).status_code
        == 400
    )

    # 4d. Zip Bomb：31MB 高压缩比全零字节流（压缩包仅数十 KB 但解压超过 30MB 硬限制）
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.md", b"\x00" * (31 * 1024 * 1024))
    assert len(bomb_buf.getvalue()) < settings.MAX_ATTACHMENT_SIZE
    assert (
        client_a.post(
            "/api/notes/import/",
            {"file": SimpleUploadedFile("bomb.zip", bomb_buf.getvalue(), content_type="application/zip")},
            format="multipart",
        ).status_code
        == 400
    )

    # 4e. 分类树超出 10 层限制
    deep_buf = io.BytesIO()
    with zipfile.ZipFile(deep_buf, "w") as zf:
        deep_path = "/".join(f"L{i}" for i in range(1, 11)) + "/too_deep.md"
        zf.writestr(deep_path, b"deep")
    assert (
        client_a.post(
            "/api/notes/import/",
            {
                "files": [
                    SimpleUploadedFile("rollback3.md", b"# Rollback", content_type="text/markdown"),
                    SimpleUploadedFile("deep.zip", deep_buf.getvalue(), content_type="application/zip"),
                ],
                "category": base_cat.id,
            },
            format="multipart",
        ).status_code
        == 400
    )

    # 确认上述所有 400 错误均完整回滚，未产生任何残余笔记与分类
    assert Note.objects.filter(owner=user_a).count() == notes_before
    assert Category.objects.filter(owner=user_a).count() == cats_before

    # 5. 验证单文件字段 `file` 与逗号分隔 tags，以及导出 ZIP 往返重新导入
    single_md = b"---\ntitle: \xe5\x8d\x95\xe6\x96\x87\xe4\xbb\xb6\xe5\xaf\xbc\xe5\x85\xa5\ntags: Go, Rust\n---\n\nSingle file body"
    single_resp = client_a.post(
        "/api/notes/import/",
        {"file": SimpleUploadedFile("single.md", single_md, content_type="text/markdown")},
        format="multipart",
    )
    assert single_resp.status_code == 201
    single_note = Note.objects.get(pk=single_resp.json()["notes"][0]["id"])
    assert {t.name for t in single_note.tags.all()} == {"Go", "Rust"}

    # 导出 ZIP 并导入到用户 B 验证往返兼容
    _, client_b = _create_authed_client("import_roundtrip_b")
    exported_zip = client_a.get("/api/export/zip/").content
    roundtrip_resp = client_b.post(
        "/api/notes/import/",
        {"file": SimpleUploadedFile("export.zip", exported_zip, content_type="application/zip")},
        format="multipart",
    )
    assert roundtrip_resp.status_code == 201
    assert roundtrip_resp.json()["imported_count"] >= 4


@pytest.mark.django_db
def test_zip_bomb_actual_stream_counter_rejects_forged_file_size(monkeypatch):
    """即使 ZipInfo.file_size 被伪造为极小值，实际解压流超过阈值仍应被硬计数器拦截并回滚。"""
    from apps.sharing.services import importer

    user, client = _create_authed_client("zip_stream_guard_user")
    # 将阈值设为 1024 字节，构造 2048 字节真实内容且伪造 ZipInfo.file_size = 10
    monkeypatch.setattr(importer, "MAX_ZIP_UNCOMPRESSED_BYTES", 1024)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("payload.md", b"A" * 2048)

    class _ForgedZipFile(zipfile.ZipFile):
        def infolist(self):
            infos = super().infolist()
            for info in infos:
                info.file_size = 10
            return infos

    monkeypatch.setattr(importer.zipfile, "ZipFile", _ForgedZipFile)

    resp = client.post(
        "/api/notes/import/",
        {
            "files": [
                SimpleUploadedFile("valid.md", b"# Should Rollback", content_type="text/markdown"),
                SimpleUploadedFile("forged.zip", buf.getvalue(), content_type="application/zip"),
            ]
        },
        format="multipart",
    )
    assert resp.status_code == 400
    assert Note.objects.filter(owner=user).count() == 0


@pytest.mark.django_db
def test_openapi_schema_includes_sharing_without_warnings(caplog):
    """OpenAPI Schema 应零警告包含 M6 全部分享、导出与批量导入路径及正确参数类型。"""
    client = APIClient()
    with caplog.at_level(logging.WARNING, logger="drf_spectacular"):
        resp = client.get("/api/schema/?format=json")
    assert resp.status_code == 200
    assert caplog.records == [], [r.getMessage() for r in caplog.records]

    schema = SchemaGenerator().get_schema(request=None, public=True)
    paths = schema["paths"]

    expected_methods = {
        "/api/notes/{id}/share/": {"post"},
        "/api/shares/": {"get"},
        "/api/shares/{id}/": {"get", "patch", "delete"},
        "/api/share/{token}/": {"get", "post"},
        "/api/notes/{id}/export/md/": {"get"},
        "/api/export/zip/": {"get"},
        "/api/notes/import/": {"post"},
    }
    for path_key, methods in expected_methods.items():
        assert path_key in paths, f"缺少 OpenAPI 路径: {path_key}"
        assert set(paths[path_key].keys()) & methods == methods

    # 确认禁止 POST /api/shares/
    assert "post" not in paths["/api/shares/"]

    # 确认 {id} 路径参数正确推导为 integer
    for path_key, method in (
        ("/api/notes/{id}/share/", "post"),
        ("/api/notes/{id}/export/md/", "get"),
        ("/api/shares/{id}/", "patch"),
    ):
        params = paths[path_key][method].get("parameters", [])
        id_param = next(p for p in params if p["name"] == "id")
        assert id_param["schema"]["type"] == "integer"


@pytest.mark.django_db
def test_render_safe_markdown_unclosed_dangerous_tags_and_backslash_urls():
    """回归：未闭合/自闭合危险标签不吞没后续正文，反斜杠协议相对外链必须拦截且站内相对路径正常保留。"""
    from apps.sharing.services.share import render_safe_markdown

    # 1. 未闭合危险标签仅剥离标签本身，保留后续正文
    r_script = render_safe_markdown("<script>alert(1)\n\n# 正常标题\n\n正常正文")
    assert "<script" not in r_script.lower()
    assert "正常标题" in r_script
    assert "正常正文" in r_script

    r_svg = render_safe_markdown("<svg onload=alert(1)>\n\n正常段落")
    assert "<svg" not in r_svg.lower()
    assert "onload" not in r_svg.lower()
    assert "<p>正常段落</p>" in r_svg

    r_style = render_safe_markdown("<style>body{color:red}\n\n正文")
    assert "<style" not in r_style.lower()
    assert "正文" in r_style

    r_iframe = render_safe_markdown("前文\n\n<iframe src=x>\n\n后文内容")
    assert "<iframe" not in r_iframe.lower()
    assert "<p>前文</p>" in r_iframe
    assert "后文内容" in r_iframe

    r_self_closing = render_safe_markdown("<svg onload=alert(1) />\n\n自闭合后正文")
    assert "<svg" not in r_self_closing.lower()
    assert "onload" not in r_self_closing.lower()
    assert "自闭合后正文" in r_self_closing

    # 2. 成对闭合标签仍完整剥离内部载荷，混排未闭合标签亦不丢后文
    r_mixed = render_safe_markdown(
        "<script>alert(1)</script><p>中间</p><script>unclosed\n\n尾部正文"
    )
    assert "<script" not in r_mixed.lower()
    assert "alert(1)" not in r_mixed
    assert "<p>中间</p>" in r_mixed
    assert "尾部正文" in r_mixed

    r_nested_unclosed = render_safe_markdown("<svg>前文<script>alert(9)</script>后文")
    assert "<svg" not in r_nested_unclosed.lower()
    assert "<script" not in r_nested_unclosed.lower()
    assert "alert(9)" not in r_nested_unclosed
    assert "前文" in r_nested_unclosed
    assert "后文" in r_nested_unclosed

    # 3. 嵌套拼接 / mXSS / 代码块保留回归
    r_nested_script = render_safe_markdown("<scr<script>ipt>alert(1)</script>")
    assert "<script" not in r_nested_script.lower()
    assert "alert(1)" not in r_nested_script

    r_mxss = render_safe_markdown(
        '<math><mtext><table><mglyph><style><!--</style><img title="--&gt;&lt;img src=1 onerror=alert(1)&gt;">'
    )
    assert "<math" not in r_mxss.lower()
    assert "<style" not in r_mxss.lower()
    assert "onerror" not in r_mxss.lower()

    r_code = render_safe_markdown(
        "`<script>alert(1)</script>`\n\n```html\n<script>alert(2)</script>\n```"
    )
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r_code
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in r_code

    # 4. 反斜杠协议相对外链拦截 & 合法 URL 保留
    r_urls = render_safe_markdown(
        '<a href="/\\evil.com">s1</a> '
        '<a href="\\\\evil.com">s2</a> '
        '<a href="\\/evil.com">s3</a> '
        '<a href="\\evil.com">s4</a> '
        '<a href="//evil.com">s5</a> '
        '<a href="/media/attachments/2026/12/a.png">ok1</a> '
        '<a href="#anchor">ok2</a> '
        '<a href="https://example.com">ok3</a> '
        '<a href="mailto:hi@example.com">ok4</a>'
    )
    assert "evil.com" not in r_urls
    assert 'href="/media/attachments/2026/12/a.png"' in r_urls
    assert 'href="#anchor"' in r_urls
    assert 'href="https://example.com"' in r_urls
    assert 'href="mailto:hi@example.com"' in r_urls


@pytest.mark.django_db
def test_zip_import_utf8_no_flag_gbk_0x5c_and_category_trim():
    """回归：无 0x800 UTF-8 中文 ZIP、含 0x5C 低字节 GBK 路径、空字节/反斜杠拦截及超长分类截断去尾空格。"""
    user, client = _create_authed_client("zip_encoding_reg_user")

    def _build_raw_flag0_zip(entries: list[tuple[bytes, bytes]]) -> bytes:
        placeholders: list[tuple[bytes, bytes]] = []
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, (raw_path_bytes, content_bytes) in enumerate(entries):
                ph = f"PH_{idx}_".encode("ascii") + b"X" * (len(raw_path_bytes) - len(f"PH_{idx}_"))
                assert len(ph) == len(raw_path_bytes)
                placeholders.append((ph, raw_path_bytes))
                zf.writestr(ph.decode("ascii"), content_bytes)
        raw_zip = buf.getvalue()
        for ph, raw_path_bytes in placeholders:
            assert raw_zip.count(ph) >= 2
            raw_zip = raw_zip.replace(ph, raw_path_bytes)
        return raw_zip

    # 1. 无 0x800 标志 UTF-8 中文路径 + 含 0x5C 低字节 GBK 路径 + 64 字符截断边界空格分类名
    utf8_no_flag_zip = _build_raw_flag0_zip(
        [
            ("测试文档/纯UTF8无标志.md".encode(), b"# UTF8 No Flag"),
        ]
    )
    gbk_0x5c_zip = _build_raw_flag0_zip(
        [
            ("乗目录/乗笔记.md".encode("gbk"), b"# GBK 0x5C Content"),
        ]
    )
    long_dir = ("a" * 63) + " extra_tail"
    trim_cat_zip_buf = io.BytesIO()
    with zipfile.ZipFile(trim_cat_zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{long_dir}/截断空格笔记.md", b"# Trimmed Category")

    resp = client.post(
        "/api/notes/import/",
        {
            "files": [
                SimpleUploadedFile("utf8_no_flag.zip", utf8_no_flag_zip, content_type="application/zip"),
                SimpleUploadedFile("gbk_0x5c.zip", gbk_0x5c_zip, content_type="application/zip"),
                SimpleUploadedFile("trim_cat.zip", trim_cat_zip_buf.getvalue(), content_type="application/zip"),
            ]
        },
        format="multipart",
    )
    assert resp.status_code == 201
    assert resp.json()["imported_count"] == 3

    utf8_cat = Category.objects.get(owner=user, name="测试文档")
    assert Note.objects.filter(owner=user, category=utf8_cat, title="纯UTF8无标志").exists()

    gbk_cat = Category.objects.get(owner=user, name="乗目录")
    assert Note.objects.filter(owner=user, category=gbk_cat, title="乗笔记").exists()

    trimmed_cat = Category.objects.get(owner=user, name="a" * 63)
    assert Note.objects.filter(owner=user, category=trimmed_cat, title="截断空格笔记").exists()

    # 2. 含空字节与反斜杠穿越的 ZIP 仍必须严格拦截并回滚
    notes_before = Note.objects.filter(owner=user).count()
    for bad_bytes in (
        b"evil.md\x00.txt",
        b"sub\\..\\..\\evil.md",
        b"\\abs_evil.md",
    ):
        bad_zip = _build_raw_flag0_zip([(bad_bytes, b"# Bad")])
        bad_resp = client.post(
            "/api/notes/import/",
            {
                "files": [
                    SimpleUploadedFile("ok_should_rollback.md", b"# Rollback", content_type="text/markdown"),
                    SimpleUploadedFile("bad_path.zip", bad_zip, content_type="application/zip"),
                ]
            },
            format="multipart",
        )
        assert bad_resp.status_code == 400
    assert Note.objects.filter(owner=user).count() == notes_before


@pytest.mark.django_db
def test_render_safe_markdown_entity_url_bypass_and_cdata_lookahead():
    """回归：HTML 实体编码的协议相对/危险协议 URL 拦截，以及前未闭合+后成对 script/style 不吞正文。"""
    from apps.sharing.services.share import render_safe_markdown

    # 1. HTML 实体编码的反斜杠、协议相对、控制字符与危险协议 URL 必须剥离 href/src
    attack_md = (
        '<a href="/&#x5c;evil.com">e1</a> '
        '<a href="/&#92;evil.com">e2</a> '
        '<a href="&#x2f;&#x2f;evil.com">e3</a> '
        '<a href="/&#x09;\\evil.com">e4</a> '
        '<a href="&#x01;//evil.com">e5</a> '
        '<a href=" &#x5c;evil.com">e6</a> '
        '<a href="&#x5c;&#x5c;evil.com">e7</a> '
        '<a href="&#x0b;//evil.com">e8</a> '
        '<a href="&#xa0;//evil.com">e9</a> '
        '<a href="&#x6a;avascript:alert(1)">e10</a> '
        '<a href="file:///etc/passwd">e11</a> '
        '<img src="/&#x5c;evil.com/x.png" alt="bad"> '
        "[md](/&#x5c;evil.com) "
        "[md2](&#x2f;&#x2f;evil.com) "
        '<a href="/%5Cevil.com">ok_pct</a> '
        '<a href="/media/attachments/2026/12/a.png">ok_media</a> '
        '<a href="sub/a.png">ok_rel</a> '
        '<a href="#section">ok_hash</a> '
        '<a href="https://example.com/a?x=1&y=2">ok_https</a> '
        '<a href="mailto:test@example.com">ok_mail</a>'
    )
    rendered = render_safe_markdown(attack_md)
    assert 'href="/&#x5c;evil.com"' not in rendered
    assert 'href="/&#92;evil.com"' not in rendered
    assert 'href="&#x2f;&#x2f;evil.com"' not in rendered
    assert 'href="/&#x09;\\evil.com"' not in rendered
    assert 'href="&#x01;//evil.com"' not in rendered
    assert 'href=" &#x5c;evil.com"' not in rendered
    assert 'href="&#x5c;&#x5c;evil.com"' not in rendered
    assert 'href="&#x0b;//evil.com"' not in rendered
    assert 'href="&#xa0;//evil.com"' not in rendered
    assert "javascript:" not in rendered.lower()
    assert "file:///" not in rendered.lower()
    assert 'src="/&#x5c;evil.com/x.png"' not in rendered
    assert "<a>md</a>" in rendered
    assert "<a>md2</a>" in rendered
    assert 'href="/%5Cevil.com"' in rendered
    assert 'evil.com' not in rendered.replace('href="/%5Cevil.com"', "")
    assert 'href="/media/attachments/2026/12/a.png"' in rendered
    assert 'href="sub/a.png"' in rendered
    assert 'href="#section"' in rendered
    assert 'href="https://example.com/a?x=1&amp;y=2"' in rendered
    assert 'href="mailto:test@example.com"' in rendered

    # 2. 前有未闭合 <script>/<style> 且后文存在成对块时，不吞没中间标题/正文与尾部正文
    r_script_pair = render_safe_markdown(
        "<script>alert(1)\n\n# 正常标题\n\n重要正文段落\n\n<script>alert(2)</script>\n\n尾部正文"
    )
    assert "<script" not in r_script_pair.lower()
    assert "alert(2)" not in r_script_pair
    assert "# 正常标题" in r_script_pair
    assert "重要正文段落" in r_script_pair
    assert "尾部正文" in r_script_pair

    r_style_pair = render_safe_markdown(
        "<style>body{color:red}\n\n重要正文段落\n\n<style>p{color:blue}</style>\n\n尾部正文"
    )
    assert "<style" not in r_style_pair.lower()
    assert "color:blue" not in r_style_pair
    assert "重要正文段落" in r_style_pair
    assert "尾部正文" in r_style_pair

    # 3. 嵌套与变体结束标签依然 100% 剥离
    for xss_input, forbidden_text in (
        ("<scr<script>ipt>alert(1)</script>", "alert(1)"),
        ("<script>a<script>b</script>后文", "b"),
        ("<script>alert(1)</script >后文", "alert(1)"),
        ("<script>alert(1)</SCRIPT\t>后文", "alert(1)"),
    ):
        cleaned = render_safe_markdown(xss_input)
        assert "<script" not in cleaned.lower()
        assert forbidden_text not in cleaned


@pytest.mark.django_db
def test_public_share_endpoint_blocks_entity_encoded_urls_and_preserves_body():
    """端到端验证 GET /api/share/{token}/ 拦截 HTML 实体编码外链且不因未闭合+成对 script 吞正文。"""
    user, client = _create_authed_client("share_r3_regression")
    content = (
        "<script>alert(1)\n\n"
        "# 正常标题\n\n"
        "重要正文段落\n\n"
        "<script>alert(2)</script>\n\n"
        '<a href="/&#x5c;evil.com">e1</a> '
        '<a href="/&#92;evil.com">e2</a> '
        '<a href="&#x2f;&#x2f;evil.com">e3</a> '
        '<a href="/&#x09;\\evil.com">e4</a> '
        '<a href="&#x01;//evil.com">e5</a> '
        '<img src="/&#x5c;evil.com/x.png" alt="bad"> '
        "[md](/&#x5c;evil.com) "
        '<a href="/media/attachments/2026/12/a.png">safe</a> '
        '<a href="/%5Cevil.com">safe_pct</a>\n\n'
        "尾部正文"
    )
    note = Note.objects.create(owner=user, title="实体绕过回归", content=content)
    share_resp = client.post(f"/api/notes/{note.id}/share/", {}, format="json")
    assert share_resp.status_code == 201
    token = share_resp.json()["token"]

    pub_resp = APIClient().get(f"/api/share/{token}/")
    assert pub_resp.status_code == 200
    assert pub_resp.headers.get("Cache-Control") == "no-store"
    rendered = pub_resp.json()["rendered_html"]

    assert "<script" not in rendered.lower()
    assert "alert(2)" not in rendered
    assert "正常标题" in rendered
    assert "重要正文段落" in rendered
    assert "尾部正文" in rendered
    assert "<a>md</a>" in rendered
    assert '<img alt="bad">' in rendered
    assert 'href="/&#x5c;evil.com"' not in rendered
    assert 'href="/&#92;evil.com"' not in rendered
    assert 'href="&#x2f;&#x2f;evil.com"' not in rendered
    assert 'href="/&#x09;\\evil.com"' not in rendered
    assert 'href="&#x01;//evil.com"' not in rendered
    assert 'href="/media/attachments/2026/12/a.png"' in rendered
    assert 'href="/%5Cevil.com"' in rendered
    assert "evil.com" not in rendered.replace('href="/%5Cevil.com"', "")

    # 验证 410 Gone 亦返回 Cache-Control: no-store，避免浏览器启发式缓存 410 导致延长有效期后无法恢复
    client.post(
        f"/api/notes/{note.id}/share/",
        {"expires_at": (timezone.now() - timedelta(hours=1)).isoformat()},
        format="json",
    )
    expired_resp = APIClient().get(f"/api/share/{token}/")
    assert expired_resp.status_code == 410
    assert expired_resp.headers.get("Cache-Control") == "no-store"


@pytest.mark.django_db
def test_public_share_cache_control_no_store_across_all_statuses():
    """回归：PublicShareAccessView 所有成功与异常路径（200/400/403/404/410 及 OPTIONS）均返回 Cache-Control: no-store。"""
    user, client = _create_authed_client("share_cc_all_statuses")
    note = Note.objects.create(owner=user, title="缓存头全路径测试", content="正文内容")
    share_resp = client.post(f"/api/notes/{note.id}/share/", {}, format="json")
    assert share_resp.status_code == 201
    share_id = share_resp.json()["id"]
    token = share_resp.json()["token"]
    url = f"/api/share/{token}/"

    anon = APIClient()

    # 1. 无密码：GET 200 与 OPTIONS 200
    plain_get = anon.get(url)
    assert plain_get.status_code == 200
    assert plain_get.headers.get("Cache-Control") == "no-store"

    plain_options = anon.options(url)
    assert plain_options.status_code == 200
    assert plain_options.headers.get("Cache-Control") == "no-store"

    # 2. 设密码：GET 门禁 200、POST 解锁 200、POST 错密/空密 403、POST 非法类型密码 400
    assert (
        client.patch(
            f"/api/shares/{share_id}/",
            {"password": "Pass123"},
            format="json",
        ).status_code
        == 200
    )

    gate_get = anon.get(url)
    assert gate_get.status_code == 200
    assert gate_get.headers.get("Cache-Control") == "no-store"

    unlock_post = anon.post(url, {"password": "Pass123"}, format="json")
    assert unlock_post.status_code == 200
    assert unlock_post.headers.get("Cache-Control") == "no-store"

    wrong_post = anon.post(url, {"password": "Wrong"}, format="json")
    assert wrong_post.status_code == 403
    assert wrong_post.headers.get("Cache-Control") == "no-store"

    empty_post = anon.post(url, {"password": ""}, format="json")
    assert empty_post.status_code == 403
    assert empty_post.headers.get("Cache-Control") == "no-store"

    bad_type_post = anon.post(url, {"password": ["not-a-string"]}, format="json")
    assert bad_type_post.status_code == 400
    assert bad_type_post.headers.get("Cache-Control") == "no-store"

    # 3. 过期：GET/POST 410
    assert (
        client.patch(
            f"/api/shares/{share_id}/",
            {"expires_at": (timezone.now() - timedelta(minutes=10)).isoformat()},
            format="json",
        ).status_code
        == 200
    )
    for exp_resp in (
        anon.get(url),
        anon.post(url, {"password": "Pass123"}, format="json"),
    ):
        assert exp_resp.status_code == 410
        assert exp_resp.headers.get("Cache-Control") == "no-store"

    # 4. 停用（is_active=False）：GET/POST 404
    assert (
        client.patch(
            f"/api/shares/{share_id}/",
            {"is_active": False, "expires_at": None},
            format="json",
        ).status_code
        == 200
    )
    for inactive_resp in (
        anon.get(url),
        anon.post(url, {"password": "Pass123"}, format="json"),
    ):
        assert inactive_resp.status_code == 404
        assert inactive_resp.headers.get("Cache-Control") == "no-store"

    # 5. 软删除关联笔记：GET/POST 404
    assert (
        client.patch(
            f"/api/shares/{share_id}/",
            {"is_active": True},
            format="json",
        ).status_code
        == 200
    )
    assert client.delete(f"/api/notes/{note.id}/").status_code == 204
    for deleted_resp in (
        anon.get(url),
        anon.post(url, {"password": "Pass123"}, format="json"),
    ):
        assert deleted_resp.status_code == 404
        assert deleted_resp.headers.get("Cache-Control") == "no-store"

    # 6. 不存在 token：GET/POST 404 与 OPTIONS 200
    missing_url = "/api/share/non-existent-cache-control-token/"
    for missing_resp in (
        anon.get(missing_url),
        anon.post(missing_url, {"password": "any"}, format="json"),
    ):
        assert missing_resp.status_code == 404
        assert missing_resp.headers.get("Cache-Control") == "no-store"

    missing_options = anon.options(missing_url)
    assert missing_options.status_code == 200
    assert missing_options.headers.get("Cache-Control") == "no-store"
