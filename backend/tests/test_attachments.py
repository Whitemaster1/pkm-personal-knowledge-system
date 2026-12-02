"""M3 附件管理（上传安全校验、筛选、权限隔离、物理删除清理与 Schema）完整单元测试。"""

import io
import logging
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from PIL import Image
from rest_framework.test import APIClient

from apps.attachments.models import Attachment
from apps.attachments.views import AttachmentViewSet
from apps.notes.models import Note

User = get_user_model()


def _create_authed_client(username: str, password: str = "StrongPass123!") -> tuple:
    """创建测试用户并返回 (user, 已携带 JWT Bearer 的 APIClient)。"""
    user = User.objects.create_user(username=username, password=password)
    client = APIClient()
    login_resp = client.post(
        "/api/auth/login/",
        {"username": username, "password": password},
        format="json",
    )
    assert login_resp.status_code == 200
    access = login_resp.json()["access"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    return user, client


def _make_image_bytes(image_format: str = "PNG", size: tuple[int, int] = (16, 16)) -> bytes:
    """使用 Pillow 在内存中生成真实图片字节。"""
    buf = io.BytesIO()
    color = (59, 130, 246)
    img = Image.new("RGB", size, color=color)
    img.save(buf, format=image_format)
    return buf.getvalue()


def _disk_path_from_url(media_root: Path, url: str) -> Path:
    """由附件返回的相对 URL（/media/...）映射隔离目录中的物理文件路径。"""
    assert url.startswith("/media/")
    rel = url.removeprefix("/media/")
    return media_root / rel


@pytest.mark.django_db
def test_attachments_require_auth():
    """未登录访问附件模块所有端点应统一返回 401。"""
    client = APIClient()
    assert client.get("/api/attachments/").status_code == 401
    assert client.post("/api/attachments/", {}, format="multipart").status_code == 401
    assert client.get("/api/attachments/1/").status_code == 401
    assert client.delete("/api/attachments/1/").status_code == 401


@pytest.mark.django_db
def test_upload_valid_image_and_document_with_media_isolation(tmp_path, settings):
    """验证合法图片/文档上传、Windows 路径清洗、字节一致（seek(0)）、伪造 MIME 防护与 405。"""
    settings.MEDIA_ROOT = str(tmp_path)
    user, client = _create_authed_client("att_upload_user")
    note = Note.objects.create(owner=user, title="测试笔记")

    # 1. 上传真实 PNG，故意附带 Windows fakepath 与伪造 content_type="text/html"
    png_bytes = _make_image_bytes("PNG", (24, 24))
    fake_path_png = SimpleUploadedFile(
        r"C:\fakepath\截 图_photo.png",
        png_bytes,
        content_type="text/html",
    )
    img_resp = client.post(
        "/api/attachments/",
        {"file": fake_path_png, "note": note.id},
        format="multipart",
    )
    assert img_resp.status_code == 201
    img_data = img_resp.json()
    assert img_data["is_image"] is True
    assert img_data["original_name"] == "截 图_photo.png"
    assert img_data["note"] == note.id
    assert img_data["size"] == len(png_bytes)
    assert img_data["mime_type"] == "image/png"
    assert img_data["url"].startswith(f"/media/attachments/{user.id}/")
    assert "://" not in img_data["url"]

    disk_png = _disk_path_from_url(tmp_path, img_data["url"])
    assert disk_png.exists()
    assert disk_png.read_bytes() == png_bytes

    # 2. 上传真实 JPEG、GIF 与 WEBP
    for fmt, ext, expected_mime in [
        ("JPEG", ".jpg", "image/jpeg"),
        ("GIF", ".gif", "image/gif"),
        ("WEBP", ".webp", "image/webp"),
    ]:
        raw = _make_image_bytes(fmt)
        up = SimpleUploadedFile(f"pic{ext}", raw, content_type="application/octet-stream")
        resp = client.post("/api/attachments/", {"file": up}, format="multipart")
        assert resp.status_code == 201
        body = resp.json()
        assert body["is_image"] is True
        assert body["mime_type"] == expected_mime
        assert body["note"] is None
        assert _disk_path_from_url(tmp_path, body["url"]).read_bytes() == raw

    # 3. 上传超长文件名（>255 字符）应保留扩展名并截断至 255
    long_name = ("a" * 280) + ".png"
    long_resp = client.post(
        "/api/attachments/",
        {"file": SimpleUploadedFile(long_name, png_bytes, content_type="image/png")},
        format="multipart",
    )
    assert long_resp.status_code == 201
    assert len(long_resp.json()["original_name"]) == 255
    assert long_resp.json()["original_name"].endswith(".png")

    # 4. 上传合法文档（传 note="" 与省略 note 均应正常创建未关联附件，且防 text/html 伪造）
    md_bytes = b"# Markdown Title\n\nHello PKM."
    md_file = SimpleUploadedFile("readme.md", md_bytes, content_type="text/html")
    md_resp = client.post(
        "/api/attachments/",
        {"file": md_file, "note": ""},
        format="multipart",
    )
    assert md_resp.status_code == 201
    md_data = md_resp.json()
    assert md_data["is_image"] is False
    assert md_data["note"] is None
    assert md_data["mime_type"] != "text/html"
    assert _disk_path_from_url(tmp_path, md_data["url"]).read_bytes() == md_bytes

    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
    pdf_file = SimpleUploadedFile("doc.pdf", pdf_bytes, content_type="application/pdf")
    pdf_resp = client.post(
        "/api/attachments/",
        {"file": pdf_file, "note": note.id},
        format="multipart",
    )
    assert pdf_resp.status_code == 201
    assert pdf_resp.json()["is_image"] is False
    assert pdf_resp.json()["mime_type"] == "application/pdf"

    # 5. 附件不支持 PATCH / PUT 更新（应返回 405）
    att_id = img_data["id"]
    assert (
        client.patch(
            f"/api/attachments/{att_id}/",
            {"note": note.id},
            format="multipart",
        ).status_code
        == 405
    )
    assert (
        client.put(
            f"/api/attachments/{att_id}/",
            {"note": note.id},
            format="multipart",
        ).status_code
        == 405
    )


@pytest.mark.django_db
def test_upload_rejects_fake_image_disallowed_ext_and_oversize(tmp_path, settings):
    """伪造图片、异种图片改后缀、图片炸弹、禁传扩展名、0 字节与超限均返回 400 且无残留。"""
    settings.MEDIA_ROOT = str(tmp_path)
    _, client = _create_authed_client("att_reject_user")

    # 1. 伪造图片（文本内容冒充 .png）
    fake_png = SimpleUploadedFile("evil.png", b"not an image", content_type="image/png")
    assert client.post("/api/attachments/", {"file": fake_png}, format="multipart").status_code == 400

    # 2. 异种格式（BMP 图片改名为 .png）与白名单内跨格式改名伪装（GIF->.png / JPEG->.webp）
    bmp_bytes = _make_image_bytes("BMP")
    fake_bmp = SimpleUploadedFile("bmp_as_png.png", bmp_bytes, content_type="image/png")
    assert client.post("/api/attachments/", {"file": fake_bmp}, format="multipart").status_code == 400

    gif_bytes = _make_image_bytes("GIF")
    fake_gif_as_png = SimpleUploadedFile("cross_gif.png", gif_bytes, content_type="image/png")
    assert client.post("/api/attachments/", {"file": fake_gif_as_png}, format="multipart").status_code == 400

    jpeg_bytes = _make_image_bytes("JPEG")
    fake_jpeg_as_webp = SimpleUploadedFile("cross_jpeg.webp", jpeg_bytes, content_type="image/webp")
    assert client.post("/api/attachments/", {"file": fake_jpeg_as_webp}, format="multipart").status_code == 400

    # 3. 合法 PNG 头/IHDR 但 IDAT 或尾部 chunk CRC 损坏的 PNG 应返回 400 而非 500
    real_png = _make_image_bytes("PNG")
    idat_idx = real_png.find(b"IDAT")
    assert idat_idx != -1
    # 篡改 IDAT chunk 数据区首字节，使其 CRC 校验失败
    corrupt_idat_png = bytearray(real_png)
    corrupt_idat_png[idat_idx + 4] ^= 0xFF
    bad_idat_file = SimpleUploadedFile("bad_idat.png", bytes(corrupt_idat_png), content_type="image/png")
    assert client.post("/api/attachments/", {"file": bad_idat_file}, format="multipart").status_code == 400

    bad_tail_png = real_png[:-8] + b"BADBYTES"
    bad_tail_file = SimpleUploadedFile("bad_tail.png", bad_tail_png, content_type="image/png")
    assert client.post("/api/attachments/", {"file": bad_tail_file}, format="multipart").status_code == 400

    # 4. 模拟图片解压炸弹异常（DecompressionBombError）应返回 400 而非 500
    bomb_file = SimpleUploadedFile("bomb.png", real_png, content_type="image/png")
    with patch("apps.attachments.serializers.Image.open", side_effect=Image.DecompressionBombError("too big")):
        bomb_resp = client.post("/api/attachments/", {"file": bomb_file}, format="multipart")
    assert bomb_resp.status_code == 400

    # 5. 禁止上传危险/脚本/无扩展名文件
    dangerous_files = [
        ("xss.svg", b'<svg onload="alert(1)"><script>alert(1)</script></svg>', "image/svg+xml"),
        ("page.html", b"<html><script>alert(1)</script></html>", "text/html"),
        ("app.js", b"console.log(1);", "application/javascript"),
        ("run.py", b"print('hi')", "text/x-python"),
        ("no_extension", b"plain bytes", "application/octet-stream"),
        (".png", real_png, "image/png"),
    ]
    for fname, content, ctype in dangerous_files:
        f = SimpleUploadedFile(fname, content, content_type=ctype)
        resp = client.post("/api/attachments/", {"file": f}, format="multipart")
        assert resp.status_code == 400, f"预期拦截 {fname} 但返回 {resp.status_code}"

    # 6. 0 字节空文件拦截
    for fname, ctype in [("empty.txt", "text/plain"), ("empty.png", "image/png")]:
        empty_file = SimpleUploadedFile(fname, b"", content_type=ctype)
        assert client.post("/api/attachments/", {"file": empty_file}, format="multipart").status_code == 400

    # 7. 超过 MAX_ATTACHMENT_SIZE 上限拦截
    settings.MAX_ATTACHMENT_SIZE = 1024
    oversized = SimpleUploadedFile("big.txt", b"x" * 1025, content_type="text/plain")
    assert client.post("/api/attachments/", {"file": oversized}, format="multipart").status_code == 400

    # 验证所有失败请求均未产生数据库记录或物理磁盘残留
    assert Attachment.objects.count() == 0
    leftover_files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert leftover_files == []


@pytest.mark.django_db
def test_attachment_list_pagination_filtering_and_invalid_params(tmp_path, settings):
    """验证分页、note/is_image 筛选、排序及非法筛选参数严格返回 400。"""
    settings.MEDIA_ROOT = str(tmp_path)
    user, client = _create_authed_client("att_filter_user")
    note1 = Note.objects.create(owner=user, title="笔记1")
    note2 = Note.objects.create(owner=user, title="笔记2")

    png_bytes = _make_image_bytes("PNG")
    # 上传 3 个附件：img1(note1), doc1(note2), doc_unclassified(None)
    r_img = client.post(
        "/api/attachments/",
        {"file": SimpleUploadedFile("a.png", png_bytes, content_type="image/png"), "note": note1.id},
        format="multipart",
    )
    assert r_img.status_code == 201
    att_img_id = r_img.json()["id"]

    r_doc = client.post(
        "/api/attachments/",
        {"file": SimpleUploadedFile("b.md", b"# doc1", content_type="text/markdown"), "note": note2.id},
        format="multipart",
    )
    assert r_doc.status_code == 201
    att_doc_id = r_doc.json()["id"]

    r_unclass = client.post(
        "/api/attachments/",
        {"file": SimpleUploadedFile("c.txt", b"hello world!", content_type="text/plain")},
        format="multipart",
    )
    assert r_unclass.status_code == 201
    att_unclass_id = r_unclass.json()["id"]

    # 分页结构
    page_resp = client.get("/api/attachments/?page=1&page_size=2")
    assert page_resp.status_code == 200
    page_data = page_resp.json()
    assert page_data["count"] == 3
    assert page_data["next"] is not None
    assert page_data["previous"] is None
    assert len(page_data["results"]) == 2

    # 按 note ID 筛选
    by_note = client.get(f"/api/attachments/?note={note1.id}")
    assert by_note.status_code == 200
    assert [i["id"] for i in by_note.json()["results"]] == [att_img_id]

    # 按未关联关键字筛选
    for kw in ("null", "none", "0", "unclassified"):
        unclass_resp = client.get(f"/api/attachments/?note={kw}")
        assert unclass_resp.status_code == 200
        assert [i["id"] for i in unclass_resp.json()["results"]] == [att_unclass_id]

    # 按 is_image 筛选（支持 true/false/1/0）
    assert {
        i["id"] for i in client.get("/api/attachments/?is_image=true").json()["results"]
    } == {att_img_id}
    assert {
        i["id"] for i in client.get("/api/attachments/?is_image=1").json()["results"]
    } == {att_img_id}
    assert {
        i["id"] for i in client.get("/api/attachments/?is_image=false").json()["results"]
    } == {att_doc_id, att_unclass_id}
    assert {
        i["id"] for i in client.get("/api/attachments/?is_image=0").json()["results"]
    } == {att_doc_id, att_unclass_id}

    # 按白名单字段排序
    ordered = client.get("/api/attachments/?ordering=original_name")
    assert ordered.status_code == 200
    assert [i["id"] for i in ordered.json()["results"]] == [
        att_img_id,
        att_doc_id,
        att_unclass_id,
    ]

    # 非法参数严格返回 400
    for bad_query in (
        "note=abc",
        "note=-1",
        "note=%2B2",
        "note=1.5",
        "note=1_0",
        "note=9223372036854775808",
        "note=99999999999999999999999999999",
        "is_image=maybe",
    ):
        bad_resp = client.get(f"/api/attachments/?{bad_query}")
        assert bad_resp.status_code == 400, f"预期 {bad_query} 返回 400，实际 {bad_resp.status_code}"


@pytest.mark.django_db
def test_attachment_cross_user_isolation_and_soft_deleted_note_guard(tmp_path, settings):
    """跨用户读写删返回 404、筛选不泄露、绑定他人笔记或软删笔记返回 400。"""
    settings.MEDIA_ROOT = str(tmp_path)
    user_a, client_a = _create_authed_client("att_iso_a")
    _, client_b = _create_authed_client("att_iso_b")

    note_a_active = Note.objects.create(owner=user_a, title="A活跃笔记")
    note_a_deleted = Note.objects.create(owner=user_a, title="A已软删", is_deleted=True)

    png_bytes = _make_image_bytes("PNG")
    upload_a = client_a.post(
        "/api/attachments/",
        {
            "file": SimpleUploadedFile("secret.png", png_bytes, content_type="image/png"),
            "note": note_a_active.id,
        },
        format="multipart",
    )
    assert upload_a.status_code == 201
    att_a_id = upload_a.json()["id"]

    # 用户 B 列表为空且按 A 的 note 查询不泄露
    assert client_b.get("/api/attachments/").json()["count"] == 0
    assert client_b.get(f"/api/attachments/?note={note_a_active.id}").json()["count"] == 0

    # 用户 B 读取或删除 A 的附件均返 404
    assert client_b.get(f"/api/attachments/{att_a_id}/").status_code == 404
    assert client_b.delete(f"/api/attachments/{att_a_id}/").status_code == 404
    assert Attachment.objects.filter(pk=att_a_id).exists()

    # 用户 B 尝试绑定用户 A 的笔记上传 -> 400
    bind_other_resp = client_b.post(
        "/api/attachments/",
        {
            "file": SimpleUploadedFile("steal.png", png_bytes, content_type="image/png"),
            "note": note_a_active.id,
        },
        format="multipart",
    )
    assert bind_other_resp.status_code == 400

    # 用户 A 尝试绑定自己已软删除的笔记上传 -> 400
    bind_deleted_resp = client_a.post(
        "/api/attachments/",
        {
            "file": SimpleUploadedFile("dead.png", png_bytes, content_type="image/png"),
            "note": note_a_deleted.id,
        },
        format="multipart",
    )
    assert bind_deleted_resp.status_code == 400


@pytest.mark.django_db(transaction=True)
def test_delete_attachment_cleans_physical_file_on_commit(tmp_path, settings):
    """验证删除附件在事务提交后才通过 on_commit 清理物理文件，回滚时不误删。"""
    settings.MEDIA_ROOT = str(tmp_path)
    _, client = _create_authed_client("att_delete_user")

    png_bytes = _make_image_bytes("PNG")
    upload_resp = client.post(
        "/api/attachments/",
        {"file": SimpleUploadedFile("to_delete.png", png_bytes, content_type="image/png")},
        format="multipart",
    )
    assert upload_resp.status_code == 201
    att_data = upload_resp.json()
    att_id = att_data["id"]
    disk_path = _disk_path_from_url(tmp_path, att_data["url"])
    assert disk_path.exists() is True

    # 场景 1：事务回滚时，on_commit 不会触发，磁盘物理文件保留
    att_obj = Attachment.objects.get(pk=att_id)
    with pytest.raises(RuntimeError), transaction.atomic():
        AttachmentViewSet().perform_destroy(att_obj)
        raise RuntimeError("模拟后续步骤失败回滚")

    assert Attachment.objects.filter(pk=att_id).exists() is True
    assert disk_path.exists() is True

    # 场景 2：正常 DELETE 提交事务后，数据库记录删除且磁盘物理文件同步清理
    del_resp = client.delete(f"/api/attachments/{att_id}/")
    assert del_resp.status_code == 204
    assert Attachment.objects.filter(pk=att_id).exists() is False
    assert disk_path.exists() is False


@pytest.mark.django_db
def test_openapi_schema_includes_attachments_without_warnings(caplog):
    """匿名访问 /api/schema/?format=json 应返回 200、含附件路径且无 spectacular 警告。"""
    client = APIClient()
    with caplog.at_level(logging.WARNING, logger="drf_spectacular"):
        resp = client.get("/api/schema/?format=json")

    assert resp.status_code == 200
    assert caplog.records == []
    schema = resp.json()
    paths = schema.get("paths", {})
    assert "/api/attachments/" in paths
    assert "/api/attachments/{id}/" in paths

    # 确认 {id} 参数已被正确推导为 integer 而非退化为 string
    detail_params = paths["/api/attachments/{id}/"]["get"]["parameters"]
    id_param = next(p for p in detail_params if p["name"] == "id")
    assert id_param["schema"]["type"] == "integer"
