"""M5 回收站与版本历史模块完整自动化测试。"""

import logging
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import resolve
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APIClient

from apps.attachments.models import Attachment
from apps.notes.models import (
    DEFAULT_NOTE_TITLE,
    NOTE_MAX_VERSIONS,
    TRASH_RETENTION_DAYS,
    Category,
    IndexStatus,
    Note,
    NoteLink,
    NoteVersion,
    Tag,
    compute_note_content_hash,
)
from apps.notes.services.links import sync_note_links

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


@pytest.mark.django_db
def test_trash_and_versions_require_auth():
    """未登录访问回收站与版本历史全部 7 个端点均应返回 401。"""
    client = APIClient()
    endpoints = [
        ("get", "/api/trash/"),
        ("post", "/api/trash/1/restore/"),
        ("delete", "/api/trash/1/"),
        ("delete", "/api/trash/empty/"),
        ("get", "/api/notes/1/versions/"),
        ("get", "/api/notes/1/versions/1/"),
        ("post", "/api/notes/1/versions/1/restore/"),
    ]
    for method, url in endpoints:
        resp = getattr(client, method)(url, {}, format="json")
        assert resp.status_code == 401, f"{method.upper()} {url} 应返回 401"


@pytest.mark.django_db
def test_trash_list_pagination_ordering_excerpt_and_days_remaining():
    """回收站列表应支持分页、-deleted_at/-id 倒序、120字摘要及剩余天数边界计算。"""
    user, client = _create_authed_client("trash_list_user")
    other_user, _ = _create_authed_client("trash_list_other")

    cat = Category.objects.create(owner=user, name="工作归档")
    tag = Tag.objects.create(owner=user, name="重要", color="#EF4444")

    fixed_now = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)

    # 活跃笔记与他用户软删除笔记不应出现
    Note.objects.create(owner=user, title="活跃笔记", content="不应出现在回收站")
    Note.objects.create(
        owner=other_user,
        title="他人回收站笔记",
        content="他人内容",
        is_deleted=True,
        deleted_at=fixed_now,
    )

    long_content = "第一行\n\n" + ("字" * 130)
    note_recent = Note.objects.create(
        owner=user,
        title="最新删除",
        content=long_content,
        category=cat,
        is_favorite=True,
        is_deleted=True,
        deleted_at=fixed_now,
    )
    note_recent.tags.add(tag)

    note_same_ts_older_id = Note.objects.create(
        owner=user,
        title="同时间戳先建",
        content="同时间戳测试A",
        is_deleted=True,
        deleted_at=fixed_now - timedelta(days=29, hours=23),
    )
    note_same_ts_newer_id = Note.objects.create(
        owner=user,
        title="同时间戳后建",
        content="同时间戳测试B",
        is_deleted=True,
        deleted_at=fixed_now - timedelta(days=29, hours=23),
    )
    note_exact_30 = Note.objects.create(
        owner=user,
        title="满30天",
        content="满30天测试",
        is_deleted=True,
        deleted_at=fixed_now - timedelta(days=30),
    )
    note_over_30 = Note.objects.create(
        owner=user,
        title="超45天",
        content="超期测试",
        is_deleted=True,
        deleted_at=fixed_now - timedelta(days=45),
    )
    note_null_deleted_at = Note.objects.create(
        owner=user,
        title="无删除时间戳历史数据",
        content="兜底天数",
        is_deleted=True,
        deleted_at=None,
    )

    with patch("apps.notes.views.timezone.now", return_value=fixed_now):
        resp_p1 = client.get("/api/trash/?page=1&page_size=2")
        assert resp_p1.status_code == 200
        body_p1 = resp_p1.json()
        assert body_p1["count"] == 6
        assert body_p1["next"] is not None
        assert len(body_p1["results"]) == 2

        resp_all = client.get("/api/trash/?page_size=20")
        assert resp_all.status_code == 200
        items = resp_all.json()["results"]

    # 注意：Django/SQLite 下 NULL 在 DESC 排序中可能位于前或后，按非空 deleted_at 相对顺序校验
    by_id = {item["id"]: item for item in items}
    assert set(by_id.keys()) == {
        note_recent.id,
        note_same_ts_newer_id.id,
        note_same_ts_older_id.id,
        note_exact_30.id,
        note_over_30.id,
        note_null_deleted_at.id,
    }

    non_null_order = [
        item["id"] for item in items if item["deleted_at"] is not None
    ]
    assert non_null_order == [
        note_recent.id,
        note_same_ts_newer_id.id,
        note_same_ts_older_id.id,
        note_exact_30.id,
        note_over_30.id,
    ]

    recent_item = by_id[note_recent.id]
    assert recent_item["excerpt"] == " ".join(long_content.split())[:120]
    assert len(recent_item["excerpt"]) == 120
    assert recent_item["category_detail"] == {"id": cat.id, "name": "工作归档"}
    assert recent_item["tags_detail"] == [
        {"id": tag.id, "name": "重要", "color": "#EF4444"}
    ]
    assert recent_item["is_favorite"] is True
    assert recent_item["days_remaining"] == TRASH_RETENTION_DAYS

    assert by_id[note_same_ts_newer_id.id]["days_remaining"] == 1
    assert by_id[note_exact_30.id]["days_remaining"] == 0
    assert by_id[note_over_30.id]["days_remaining"] == 0
    assert by_id[note_null_deleted_at.id]["days_remaining"] == TRASH_RETENTION_DAYS


@pytest.mark.django_db
def test_trash_restore_links_graph_and_missing_or_foreign_category():
    """恢复软删除笔记应联动 M4 双链与图谱，且在原分类缺失或属他人时置空分类。"""
    user, client = _create_authed_client("restore_user")
    other_user, _ = _create_authed_client("restore_other")

    own_cat = Category.objects.create(owner=user, name="待删分类")
    foreign_cat = Category.objects.create(owner=other_user, name="他人分类")

    note_source = Note.objects.create(
        owner=user,
        title="来源笔记",
        content="这里引用了 [[目标笔记]]",
    )
    sync_note_links(note_source)

    note_target = Note.objects.create(
        owner=user,
        title="目标笔记",
        content="目标正文引用了 [[期间新建笔记]]",
        category=own_cat,
    )
    Note.objects.filter(pk=note_target.id).update(index_status=IndexStatus.COMPLETED)
    sync_note_links(note_target)
    original_hash = note_target.content_hash

    # 软删除目标笔记：入链应解绑为悬空，图谱边消失
    del_resp = client.delete(f"/api/notes/{note_target.id}/")
    assert del_resp.status_code == 204

    link_after_del = NoteLink.objects.get(
        source=note_source, target_title="目标笔记"
    )
    assert link_after_del.target_id is None

    graph_while_deleted = client.get("/api/graph/").json()
    assert graph_while_deleted["links"] == []

    # 回收站期间：删除原分类，并新建「期间新建笔记」
    own_cat.delete()
    note_during = Note.objects.create(
        owner=user,
        title="期间新建笔记",
        content="在目标笔记进回收站期间创建",
    )
    sync_note_links(note_during)

    # 恢复目标笔记：原分类已不存在 -> category 置空，双链与图谱恢复
    restore_resp = client.post(f"/api/trash/{note_target.id}/restore/")
    assert restore_resp.status_code == 200
    restored_data = restore_resp.json()
    assert restored_data["id"] == note_target.id
    assert restored_data["is_deleted"] is False
    assert restored_data["deleted_at"] is None
    assert restored_data["category"] is None
    assert restored_data["category_detail"] is None
    assert restored_data["content_hash"] == original_hash
    assert restored_data["index_status"] == IndexStatus.COMPLETED

    # 校验反链与出链均已重新接通
    backlinks_resp = client.get(f"/api/notes/{note_target.id}/backlinks/")
    assert backlinks_resp.status_code == 200
    bl_data = backlinks_resp.json()
    assert [b["id"] for b in bl_data["backlinks"]] == [note_source.id]
    assert bl_data["outlinks"] == [
        {
            "target_id": note_during.id,
            "target_title": "期间新建笔记",
            "exists": True,
        }
    ]

    graph_after_restore = client.get("/api/graph/").json()
    assert sorted((edge["source"], edge["target"]) for edge in graph_after_restore["links"]) == sorted(
        [(note_source.id, note_target.id), (note_target.id, note_during.id)]
    )

    # 异常脏数据场景：若软删除笔记绑定了他人分类，恢复时同样应置为 None
    foreign_cat_note = Note.objects.create(
        owner=user,
        title="误绑他人分类笔记",
        content="内容",
        category=foreign_cat,
        is_deleted=True,
        deleted_at=timezone.now(),
    )
    resp_foreign = client.post(f"/api/trash/{foreign_cat_note.id}/restore/")
    assert resp_foreign.status_code == 200
    assert resp_foreign.json()["category"] is None


@pytest.mark.django_db
def test_trash_permanent_delete_cascades_versions_links_and_keeps_attachments(
    settings, tmp_path
):
    """彻底物理删除应级联清理版本与双链，并保留关联附件（note 置空且磁盘文件存在）。"""
    settings.MEDIA_ROOT = str(tmp_path)
    user, client = _create_authed_client("perm_del_user")

    peer = Note.objects.create(
        owner=user,
        title="引用者",
        content="引用 [[待彻底删除]]",
    )
    sync_note_links(peer)

    trashed = Note.objects.create(
        owner=user,
        title="待彻底删除",
        content="指向 [[引用者]]",
    )
    sync_note_links(trashed)

    NoteVersion.objects.create(
        note=trashed,
        version_number=1,
        title="待彻底删除",
        content="旧版内容",
        content_hash=compute_note_content_hash("待彻底删除", "旧版内容"),
        change_summary="初始版本",
    )

    upload = SimpleUploadedFile("demo.txt", b"hello-attachment", content_type="text/plain")
    attachment = Attachment.objects.create(
        owner=user,
        note=trashed,
        file=upload,
        original_name="demo.txt",
        size=len(b"hello-attachment"),
        mime_type="text/plain",
        is_image=False,
    )
    disk_file = Path(attachment.file.path)
    assert disk_file.exists()

    # 先软删除入回收站，再彻底删除
    assert client.delete(f"/api/notes/{trashed.id}/").status_code == 204
    del_resp = client.delete(f"/api/trash/{trashed.id}/")
    assert del_resp.status_code == 204

    assert not Note.objects.filter(pk=trashed.id).exists()
    assert not NoteVersion.objects.filter(note_id=trashed.id).exists()
    assert not NoteLink.objects.filter(source_id=trashed.id).exists()
    assert not NoteLink.objects.filter(target_id=trashed.id).exists()
    # 引用者的悬空链接在软删除时已解绑（target=None），此处若存在则依然保留在引用者名下但 target=None
    attachment.refresh_from_db()
    assert attachment.note_id is None
    assert disk_file.exists()


@pytest.mark.django_db
def test_trash_empty_returns_exact_note_count_and_route_precedence():
    """清空回收站路由不得被 {id} 吞噬，且返回精确笔记篇数而非级联总行数。"""
    match = resolve("/api/trash/empty/")
    assert match.view_name == "trash-empty"

    user, client = _create_authed_client("empty_user")
    other_user, _ = _create_authed_client("empty_other")

    # GET /api/trash/empty/ 应路由到 empty action 并返回 405，而非当作 pk="empty" 返回 404
    assert client.get("/api/trash/empty/").status_code == 405

    tag = Tag.objects.create(owner=user, name="标签A")
    active_note = Note.objects.create(owner=user, title="活跃保留", content="不应被清空")
    other_trashed = Note.objects.create(
        owner=other_user,
        title="他人回收站",
        content="不应被清空",
        is_deleted=True,
        deleted_at=timezone.now(),
    )

    for idx in range(3):
        n = Note.objects.create(
            owner=user,
            title=f"待清空{idx}",
            content=f"内容 {idx} [[活跃保留]]",
            is_deleted=True,
            deleted_at=timezone.now(),
        )
        n.tags.add(tag)
        NoteVersion.objects.create(
            note=n,
            version_number=1,
            title=n.title,
            content=n.content,
            content_hash=n.content_hash,
            change_summary="初始版本",
        )
        NoteVersion.objects.create(
            note=n,
            version_number=2,
            title=n.title,
            content=n.content + " v2",
            content_hash=compute_note_content_hash(n.title, n.content + " v2"),
            change_summary="内容更新",
        )
        NoteLink.objects.create(
            source=n,
            target=active_note,
            target_title="活跃保留",
        )

    resp = client.delete("/api/trash/empty/")
    assert resp.status_code == 200
    assert resp.json() == {"deleted_count": 3}

    assert Note.objects.filter(owner=user, is_deleted=True).count() == 0
    assert Note.objects.filter(pk=active_note.id).exists()
    assert Note.objects.filter(pk=other_trashed.id).exists()

    # 空回收站再次清空应幂等返回 0
    resp_again = client.delete("/api/trash/empty/")
    assert resp_again.status_code == 200
    assert resp_again.json() == {"deleted_count": 0}


@pytest.mark.django_db
def test_purge_trash_command_dry_run_and_cutoff_boundaries(settings, tmp_path):
    """purge_trash 命令应支持 --dry-run 预演、精确截断天数边界及参数校验。"""
    settings.MEDIA_ROOT = str(tmp_path)
    user, _ = _create_authed_client("purge_user")

    fixed_now = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)

    expired_31d = Note.objects.create(
        owner=user,
        title="超期31天",
        content="内容31天",
        is_deleted=True,
        deleted_at=fixed_now - timedelta(days=31),
    )
    NoteVersion.objects.create(
        note=expired_31d,
        version_number=1,
        title=expired_31d.title,
        content=expired_31d.content,
        content_hash=expired_31d.content_hash,
        change_summary="初始版本",
    )
    upload = SimpleUploadedFile("keep.txt", b"keep-me", content_type="text/plain")
    attachment = Attachment.objects.create(
        owner=user,
        note=expired_31d,
        file=upload,
        original_name="keep.txt",
        size=7,
        mime_type="text/plain",
    )

    expired_exact_30d = Note.objects.create(
        owner=user,
        title="恰好30天",
        content="内容30天",
        is_deleted=True,
        deleted_at=fixed_now - timedelta(days=30),
    )
    NoteLink.objects.create(
        source=expired_exact_30d,
        target=None,
        target_title="某目标",
    )

    not_expired = Note.objects.create(
        owner=user,
        title="29天23小时",
        content="未到期",
        is_deleted=True,
        deleted_at=fixed_now - timedelta(days=29, hours=23),
    )
    null_deleted_at = Note.objects.create(
        owner=user,
        title="缺失deleted_at脏数据",
        content="不应被误删",
        is_deleted=True,
        deleted_at=None,
    )
    active_note = Note.objects.create(
        owner=user,
        title="活跃笔记",
        content="正常使用中",
        is_deleted=False,
    )

    with patch("apps.notes.services.trash.timezone.now", return_value=fixed_now):
        dry_out = StringIO()
        call_command("purge_trash", "--days=30", "--dry-run", stdout=dry_out)
        dry_text = dry_out.getvalue()
        assert "[DRY-RUN]" in dry_text
        assert "待清理笔记=2" in dry_text
        assert Note.objects.count() == 5

        exec_out = StringIO()
        call_command("purge_trash", "--days=30", stdout=exec_out)
        exec_text = exec_out.getvalue()
        assert "[EXECUTE]" in exec_text
        assert "已清理笔记=2" in exec_text

    assert not Note.objects.filter(pk__in=[expired_31d.id, expired_exact_30d.id]).exists()
    assert Note.objects.filter(pk=not_expired.id).exists()
    assert Note.objects.filter(pk=null_deleted_at.id).exists()
    assert Note.objects.filter(pk=active_note.id).exists()

    attachment.refresh_from_db()
    assert attachment.note_id is None
    assert Path(attachment.file.path).exists()

    # --days=0 应清理全部带有 deleted_at 的软删除笔记，仍跳过 deleted_at=None 与活跃笔记
    with patch("apps.notes.services.trash.timezone.now", return_value=fixed_now):
        zero_out = StringIO()
        call_command("purge_trash", "--days=0", stdout=zero_out)
        assert "已清理笔记=1" in zero_out.getvalue()

    assert not Note.objects.filter(pk=not_expired.id).exists()
    assert Note.objects.filter(pk=null_deleted_at.id).exists()
    assert Note.objects.filter(pk=active_note.id).exists()

    with pytest.raises(CommandError):
        call_command("purge_trash", "--days=-1")


@pytest.mark.django_db
def test_version_auto_snapshot_dedup_and_50_limit_eviction():
    """内容未变/仅改元信息/409冲突不产生冗余版本；首版按需留档；超50条淘汰最旧且版本号不重用。"""
    user, client = _create_authed_client("ver_limit_user")
    cat = Category.objects.create(owner=user, name="分类A")
    tag = Tag.objects.create(owner=user, name="标签A")

    # 1. 新建空笔记 + 仅改分类/标签/收藏/空白标题/409冲突 均不产生版本
    empty_resp = client.post("/api/notes/", {"title": "", "content": ""}, format="json")
    assert empty_resp.status_code == 201
    empty_note = empty_resp.json()
    assert empty_note["title"] == DEFAULT_NOTE_TITLE

    assert client.patch(
        f"/api/notes/{empty_note['id']}/",
        {"category": cat.id, "tags": [tag.id], "title": "   "},
        format="json",
    ).status_code == 200
    assert client.post(
        f"/api/notes/{empty_note['id']}/favorite/",
        {"is_favorite": True},
        format="json",
    ).status_code == 200
    assert client.patch(
        f"/api/notes/{empty_note['id']}/",
        {
            "title": "应被409拒绝",
            "content": "不应生版",
            "expected_updated_at": "2020-01-01T00:00:00Z",
        },
        format="json",
    ).status_code == 409
    assert client.get(f"/api/notes/{empty_note['id']}/versions/").json() == []

    # 空笔记首次写入实际内容：直接生成 v1，不补留空 v1
    assert client.patch(
        f"/api/notes/{empty_note['id']}/",
        {"title": "首篇正文", "content": "Line 1\nLine 2"},
        format="json",
    ).status_code == 200
    versions_empty = client.get(f"/api/notes/{empty_note['id']}/versions/").json()
    assert len(versions_empty) == 1
    assert versions_empty[0]["version_number"] == 1
    assert versions_empty[0]["change_summary"] == "内容更新"

    # 仅将 \n 改为 \r\n（content_hash 相同）或仅改收藏/分类 -> 不生冗余版本
    assert client.patch(
        f"/api/notes/{empty_note['id']}/",
        {"content": "Line 1\r\nLine 2", "category": None},
        format="json",
    ).status_code == 200
    assert len(client.get(f"/api/notes/{empty_note['id']}/versions/").json()) == 1

    # 2. 有非空初始内容的笔记首次更新时，先补留 v1「初始版本」再写 v2「内容更新」
    init_resp = client.post(
        "/api/notes/",
        {"title": "有内容初始标题", "content": "初始正文"},
        format="json",
    )
    assert init_resp.status_code == 201
    note_id = init_resp.json()["id"]
    assert client.get(f"/api/notes/{note_id}/versions/").json() == []

    # 连续更新 55 次，最终共生成 v1（初始版本）+ v2..v56（内容更新）= 56 个版本，保留最新 50 条
    for step in range(1, 56):
        patch_resp = client.patch(
            f"/api/notes/{note_id}/",
            {"content": f"第 {step} 次修订正文"},
            format="json",
        )
        assert patch_resp.status_code == 200

    ver_list_resp = client.get(f"/api/notes/{note_id}/versions/")
    assert ver_list_resp.status_code == 200
    versions = ver_list_resp.json()
    # 不分页直接返回列表
    assert isinstance(versions, list)
    assert len(versions) == NOTE_MAX_VERSIONS
    assert versions[0]["version_number"] == 56
    assert versions[-1]["version_number"] == 7
    assert [v["version_number"] for v in versions] == list(range(56, 6, -1))


@pytest.mark.django_db
def test_version_detail_diff_and_reversible_restore_with_links():
    """版本详情应输出精确 difflib 行级对比，可逆回滚应自动备份并联动 M4 双链。"""
    user, client = _create_authed_client("diff_restore_user")

    source_old = Note.objects.create(
        owner=user,
        title="旧引用源",
        content="关联 [[旧标题]]",
    )
    sync_note_links(source_old)

    source_new = Note.objects.create(
        owner=user,
        title="新引用源",
        content="关联 [[新标题]]",
    )
    sync_note_links(source_new)

    target_extra = Note.objects.create(
        owner=user,
        title="额外目标",
        content="被新版本引用",
    )
    sync_note_links(target_extra)

    note_resp = client.post(
        "/api/notes/",
        {"title": "旧标题", "content": "第一行\n第二行旧\n第三行删除"},
        format="json",
    )
    assert note_resp.status_code == 201
    note_id = note_resp.json()["id"]

    # 更新为新标题与新正文（触发 v1 初始版本 + v2 内容更新）
    update_resp = client.patch(
        f"/api/notes/{note_id}/",
        {
            "title": "新标题",
            "content": "第一行\n第二行新\n第四行新增 [[额外目标]]",
        },
        format="json",
    )
    assert update_resp.status_code == 200

    versions = client.get(f"/api/notes/{note_id}/versions/").json()
    assert [v["version_number"] for v in versions] == [2, 1]
    assert versions[0]["change_summary"] == "内容更新"
    assert versions[1]["change_summary"] == "初始版本"
    v1_id = versions[1]["id"]
    v2_id = versions[0]["id"]

    # 获取 v1 详情与行级 Diff（old=v1, new=当前最新正文）
    detail_resp = client.get(f"/api/notes/{note_id}/versions/{v1_id}/")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == v1_id
    assert detail["note_id"] == note_id
    assert detail["version_number"] == 1
    assert detail["title"] == "旧标题"
    assert detail["content"] == "第一行\n第二行旧\n第三行删除"
    assert detail["current_title"] == "新标题"
    assert detail["diff_stats"] == {"added": 2, "removed": 2}
    assert detail["diff_lines"] == [
        {"type": "equal", "text": "第一行", "old_line": 1, "new_line": 1},
        {"type": "delete", "text": "第二行旧", "old_line": 2, "new_line": None},
        {"type": "delete", "text": "第三行删除", "old_line": 3, "new_line": None},
        {
            "type": "insert",
            "text": "第二行新",
            "old_line": None,
            "new_line": 2,
        },
        {
            "type": "insert",
            "text": "第四行新增 [[额外目标]]",
            "old_line": None,
            "new_line": 3,
        },
    ]

    # 1) 从一致状态回滚到 v1：不产生冗余「回滚前自动备份」，写入「从版本 v1 恢复」，并联动双链
    restore_v1 = client.post(f"/api/notes/{note_id}/versions/{v1_id}/restore/")
    assert restore_v1.status_code == 200
    r1_data = restore_v1.json()
    assert r1_data["title"] == "旧标题"
    assert r1_data["content"] == "第一行\n第二行旧\n第三行删除"
    assert r1_data["content_hash"] == compute_note_content_hash(
        "旧标题", "第一行\n第二行旧\n第三行删除"
    )
    assert r1_data["index_status"] == IndexStatus.PENDING

    versions_after_r1 = client.get(f"/api/notes/{note_id}/versions/").json()
    assert [v["version_number"] for v in versions_after_r1] == [3, 2, 1]
    assert versions_after_r1[0]["change_summary"] == "从版本 v1 恢复"

    # 校验双链联动：旧引用源重新指向本笔记，新引用源解绑，本笔记指向额外目标的出链已清除
    assert (
        NoteLink.objects.get(source=source_old, target_title="旧标题").target_id
        == note_id
    )
    assert (
        NoteLink.objects.get(source=source_new, target_title="新标题").target_id
        is None
    )
    assert not NoteLink.objects.filter(source_id=note_id).exists()

    # 2) 若当前笔记内容未留档即发生变更（如直接落库状态），回滚前自动保存「回滚前自动备份」再恢复
    note_obj = Note.objects.get(pk=note_id)
    note_obj.content = "未留档的临时正文"
    note_obj.save()

    restore_v2 = client.post(f"/api/notes/{note_id}/versions/{v2_id}/restore/")
    assert restore_v2.status_code == 200
    assert restore_v2.json()["title"] == "新标题"
    assert "[[额外目标]]" in restore_v2.json()["content"]
    assert (
        NoteLink.objects.get(source=source_new, target_title="新标题").target_id
        == note_id
    )
    assert (
        NoteLink.objects.get(source=source_old, target_title="旧标题").target_id
        is None
    )

    versions_after_r2 = client.get(f"/api/notes/{note_id}/versions/").json()
    assert [v["version_number"] for v in versions_after_r2] == [5, 4, 3, 2, 1]
    assert versions_after_r2[0]["change_summary"] == "从版本 v2 恢复"
    assert versions_after_r2[1]["change_summary"] == "回滚前自动备份"

    # 回滚到「回滚前自动备份」(v4，标题为「旧标题」) 可逆取回未留档正文，并重新接回旧入链、解绑新入链
    backup_vid = versions_after_r2[1]["id"]
    restore_backup = client.post(
        f"/api/notes/{note_id}/versions/{backup_vid}/restore/"
    )
    assert restore_backup.status_code == 200
    assert restore_backup.json()["title"] == "旧标题"
    assert restore_backup.json()["content"] == "未留档的临时正文"
    assert (
        NoteLink.objects.get(source=source_old, target_title="旧标题").target_id
        == note_id
    )
    assert (
        NoteLink.objects.get(source=source_new, target_title="新标题").target_id
        is None
    )


@pytest.mark.django_db
def test_cross_user_isolation_and_deleted_state_guards_return_404():
    """跨用户越权、软删除/活跃状态互斥、非法 ID 与跨笔记串用版本 ID 均应统一返回 404。"""
    user_a, client_a = _create_authed_client("iso_user_a")
    _user_b, client_b = _create_authed_client("iso_user_b")

    note_a = Note.objects.create(owner=user_a, title="A的笔记", content="初始")
    assert client_a.patch(
        f"/api/notes/{note_a.id}/",
        {"content": "A的新内容"},
        format="json",
    ).status_code == 200
    ver_a_id = client_a.get(f"/api/notes/{note_a.id}/versions/").json()[0]["id"]

    note_a2 = Note.objects.create(owner=user_a, title="A的另一篇", content="初始2")
    assert client_a.patch(
        f"/api/notes/{note_a2.id}/",
        {"content": "A2新内容"},
        format="json",
    ).status_code == 200
    ver_a2_id = client_a.get(f"/api/notes/{note_a2.id}/versions/").json()[0]["id"]

    trashed_a = Note.objects.create(
        owner=user_a,
        title="A的回收站笔记",
        content="已删内容",
        is_deleted=True,
        deleted_at=timezone.now(),
    )
    ver_trashed_a = NoteVersion.objects.create(
        note=trashed_a,
        version_number=1,
        title="A的回收站笔记",
        content="已删内容",
        content_hash=trashed_a.content_hash,
        change_summary="初始版本",
    )

    # 跨用户访问 A 的活跃笔记版本或回收站均返 404
    assert client_b.get(f"/api/notes/{note_a.id}/versions/").status_code == 404
    assert (
        client_b.get(f"/api/notes/{note_a.id}/versions/{ver_a_id}/").status_code
        == 404
    )
    assert (
        client_b.post(
            f"/api/notes/{note_a.id}/versions/{ver_a_id}/restore/"
        ).status_code
        == 404
    )
    assert client_b.post(f"/api/trash/{trashed_a.id}/restore/").status_code == 404
    assert client_b.delete(f"/api/trash/{trashed_a.id}/").status_code == 404
    assert client_b.delete("/api/trash/empty/").json() == {"deleted_count": 0}
    assert Note.objects.filter(pk=trashed_a.id, is_deleted=True).exists()

    # 未删除笔记调用回收站接口 -> 404
    assert client_a.post(f"/api/trash/{note_a.id}/restore/").status_code == 404
    assert client_a.delete(f"/api/trash/{note_a.id}/").status_code == 404

    # 已软删除笔记调用版本接口 -> 404
    assert client_a.get(f"/api/notes/{trashed_a.id}/versions/").status_code == 404
    assert (
        client_a.get(
            f"/api/notes/{trashed_a.id}/versions/{ver_trashed_a.id}/"
        ).status_code
        == 404
    )
    assert (
        client_a.post(
            f"/api/notes/{trashed_a.id}/versions/{ver_trashed_a.id}/restore/"
        ).status_code
        == 404
    )

    # 跨笔记串用 version_id 与非法/不存在 ID -> 404
    assert (
        client_a.get(f"/api/notes/{note_a.id}/versions/{ver_a2_id}/").status_code
        == 404
    )
    assert (
        client_a.post(
            f"/api/notes/{note_a.id}/versions/{ver_a2_id}/restore/"
        ).status_code
        == 404
    )
    assert client_a.post("/api/trash/abc/restore/").status_code == 404
    assert client_a.delete("/api/trash/999999/").status_code == 404
    assert client_a.get("/api/notes/abc/versions/").status_code == 404
    assert client_a.get("/api/notes/999999/versions/").status_code == 404


@pytest.mark.django_db
def test_openapi_schema_includes_trash_and_versions_without_warnings(caplog):
    """OpenAPI Schema 应零警告包含回收站与版本历史全部 7 个接口与精确整数路径参数。"""
    client = APIClient()
    with caplog.at_level(logging.WARNING, logger="drf_spectacular"):
        resp = client.get("/api/schema/?format=json")
    assert resp.status_code == 200
    assert caplog.records == [], [r.getMessage() for r in caplog.records]

    schema = SchemaGenerator().get_schema(request=None, public=True)
    paths = schema["paths"]

    expected_methods = {
        "/api/trash/": {"get"},
        "/api/trash/empty/": {"delete"},
        "/api/trash/{id}/": {"delete"},
        "/api/trash/{id}/restore/": {"post"},
        "/api/notes/{id}/versions/": {"get"},
        "/api/notes/{id}/versions/{vid}/": {"get"},
        "/api/notes/{id}/versions/{vid}/restore/": {"post"},
    }
    for path_key, methods in expected_methods.items():
        assert path_key in paths, f"缺少 OpenAPI 路径: {path_key}"
        assert set(paths[path_key].keys()) & methods == methods

    # 校验路径参数类型均为 integer
    for param in paths["/api/trash/{id}/restore/"]["post"].get("parameters", []):
        if param.get("in") == "path" and param.get("name") == "id":
            assert param["schema"]["type"] == "integer"

    ver_detail_params = {
        p["name"]: p["schema"]["type"]
        for p in paths["/api/notes/{id}/versions/{vid}/"]["get"].get(
            "parameters", []
        )
        if p.get("in") == "path"
    }
    assert ver_detail_params == {"id": "integer", "vid": "integer"}


@pytest.mark.django_db
def test_version_backup_and_update_guard_against_stale_content_hash_and_pk_overflow():
    """绕过 save() 导致 content_hash 陈旧时，回滚自动备份、内容更新与超大整数 pk 均应安全可靠。"""
    user, client = _create_authed_client("stale_hash_user")
    note = Note.objects.create(owner=user, title="初始标题", content="初始内容 v1")

    # 生成 v1 与 v2
    assert (
        client.patch(
            f"/api/notes/{note.id}/",
            {"content": "第二版内容 v2"},
            format="json",
        ).status_code
        == 200
    )
    versions = client.get(f"/api/notes/{note.id}/versions/").json()
    v1_id = next(v["id"] for v in versions if v["version_number"] == 1)

    # 模拟绕过 save() 的数据库直改（content_hash 保持为 v2 的旧值）
    Note.objects.filter(pk=note.pk).update(content="直改未更新哈希")

    # 回滚到 v1 前，仍应为 "直改未更新哈希" 生成自动备份快照，确保可逆
    restore_resp = client.post(f"/api/notes/{note.id}/versions/{v1_id}/restore/")
    assert restore_resp.status_code == 200
    assert restore_resp.json()["content"] == "初始内容 v1"

    after_restore = client.get(f"/api/notes/{note.id}/versions/").json()
    backup_item = next(
        (v for v in after_restore if v["change_summary"] == "回滚前自动备份"),
        None,
    )
    assert backup_item is not None
    backup_detail = client.get(
        f"/api/notes/{note.id}/versions/{backup_item['id']}/"
    ).json()
    assert backup_detail["content"] == "直改未更新哈希"

    # 再次制造陈旧哈希后执行常规 PATCH，也应准确检测到内容变动并生成快照
    Note.objects.filter(pk=note.pk).update(content="再次直改未更新哈希")
    before_count = NoteVersion.objects.filter(note=note).count()
    patch_resp = client.patch(
        f"/api/notes/{note.id}/",
        {"content": "初始内容 v1"},
        format="json",
    )
    assert patch_resp.status_code == 200
    assert NoteVersion.objects.filter(note=note).count() == before_count + 1

    # 超 64 位整数 pk 访问回收站与版本接口应安全返回 404 而非 500
    assert (
        client.post("/api/trash/99999999999999999999999/restore/").status_code == 404
    )
    assert client.delete("/api/trash/99999999999999999999999/").status_code == 404
    assert (
        client.get("/api/notes/99999999999999999999999/versions/").status_code == 404
    )
    assert (
        client.get(
            f"/api/notes/{note.id}/versions/99999999999999999999999/"
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/notes/{note.id}/versions/99999999999999999999999/restore/"
        ).status_code
        == 404
    )
