"""M2 笔记核心（分类、标签、笔记 CRUD、乐观锁、筛选与新手引导）完整单元测试。"""

from datetime import UTC
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.test import APIClient

from apps.notes.models import (
    DEFAULT_NOTE_TITLE,
    MAX_CATEGORY_DEPTH,
    Category,
    IndexStatus,
    Note,
    Tag,
    compute_note_content_hash,
)
from apps.notes.services.onboarding import create_onboarding_notes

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
def test_notes_endpoints_require_auth():
    """未登录访问笔记模块所有端点应统一返回 401。"""
    client = APIClient()
    for method, url in [
        ("get", "/api/categories/"),
        ("post", "/api/categories/"),
        ("get", "/api/categories/tree/"),
        ("get", "/api/tags/"),
        ("post", "/api/tags/"),
        ("get", "/api/notes/"),
        ("post", "/api/notes/"),
        ("post", "/api/notes/1/favorite/"),
    ]:
        resp = getattr(client, method)(url, {}, format="json")
        assert resp.status_code == 401


@pytest.mark.django_db
def test_category_tree_single_query_and_note_count(django_assert_num_queries):
    """分类树接口应仅用 1 次 SQL 建树，排除软删除与他用户笔记，空树返回 []。"""
    user_a, client_a = _create_authed_client("tree_a")
    user_b, _ = _create_authed_client("tree_b")

    # 空树场景
    empty_resp = client_a.get("/api/categories/tree/")
    assert empty_resp.status_code == 200
    assert empty_resp.json() == []

    root_2 = Category.objects.create(owner=user_a, name="生活", order=2)
    root_1 = Category.objects.create(owner=user_a, name="工作", order=1)
    child_1 = Category.objects.create(owner=user_a, name="后端", parent=root_1, order=1)
    Category.objects.create(owner=user_b, name="B的分类", order=1)

    # 正常未删笔记、软删笔记、以及异常跨用户关联到 root_1 的脏笔记
    Note.objects.create(owner=user_a, category=root_1, title="A1")
    Note.objects.create(owner=user_a, category=root_1, title="A2", is_deleted=True)
    Note.objects.create(owner=user_a, category=child_1, title="A3")
    Note.objects.create(owner=user_b, category=root_1, title="B的越权脏数据")

    # 使用 force_authenticate 剥离 JWT 鉴权用户查询，精确断言树接口仅 1 次 SQL
    forced_client = APIClient()
    forced_client.force_authenticate(user=user_a)
    with django_assert_num_queries(1):
        tree_resp = forced_client.get("/api/categories/tree/")

    assert tree_resp.status_code == 200
    tree = tree_resp.json()
    assert [node["id"] for node in tree] == [root_1.id, root_2.id]
    assert tree[0]["note_count"] == 1
    assert tree[0]["created_at"].endswith("+08:00")
    assert len(tree[0]["children"]) == 1
    assert tree[0]["children"][0]["id"] == child_1.id
    assert tree[0]["children"][0]["note_count"] == 1
    assert tree[1]["note_count"] == 0


@pytest.mark.django_db
def test_category_cycle_depth_limit_and_iexact_uniqueness():
    """校验分类防环、10 层深度上限、同级 iexact 查重与空 owner 防御。"""
    user, client = _create_authed_client("cat_rules")

    # 第 8.6 项：Category.clean() 在 owner_id is None 时不崩溃，空名仍报错
    orphan = Category(name="  无主测试  ")
    orphan.clean()
    assert orphan.name == "无主测试"
    with pytest.raises(DjangoValidationError):
        Category(name="   ").clean()

    # 同级大小写与空白查重（根级 + 子级），不同父级允许同名
    c_work = client.post("/api/categories/", {"name": "Work"}, format="json")
    assert c_work.status_code == 201
    c_work_id = c_work.json()["id"]

    for dup_name in ("work", " WORK "):
        dup_resp = client.post("/api/categories/", {"name": dup_name}, format="json")
        assert dup_resp.status_code == 400

    c_sub = client.post(
        "/api/categories/",
        {"name": "Work", "parent": c_work_id},
        format="json",
    )
    assert c_sub.status_code == 201
    c_sub_id = c_sub.json()["id"]

    c_sub_dup = client.post(
        "/api/categories/",
        {"name": "work", "parent": c_work_id},
        format="json",
    )
    assert c_sub_dup.status_code == 400

    c_grand = client.post(
        "/api/categories/",
        {"name": "Grand", "parent": c_sub_id},
        format="json",
    )
    assert c_grand.status_code == 201
    c_grand_id = c_grand.json()["id"]

    # 防自环与防 2/3 层间接成环
    assert (
        client.patch(
            f"/api/categories/{c_work_id}/",
            {"parent": c_work_id},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.patch(
            f"/api/categories/{c_work_id}/",
            {"parent": c_sub_id},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.patch(
            f"/api/categories/{c_work_id}/",
            {"parent": c_grand_id},
            format="json",
        ).status_code
        == 400
    )

    # 深度上限：构造 1..10 层链条，第 10 层成功，第 11 层 400
    parent_id = None
    chain_ids = []
    for depth in range(1, MAX_CATEGORY_DEPTH + 1):
        resp = client.post(
            "/api/categories/",
            {"name": f"L{depth}", "parent": parent_id},
            format="json",
        )
        assert resp.status_code == 201
        parent_id = resp.json()["id"]
        chain_ids.append(parent_id)

    too_deep = client.post(
        "/api/categories/",
        {"name": "L11", "parent": chain_ids[-1]},
        format="json",
    )
    assert too_deep.status_code == 400

    # 将 2 层子树移入第 9 层应超限 (9 + 2 = 11 -> 400)，移入第 8 层应成功 (8 + 2 = 10 -> 200)
    two_root = client.post("/api/categories/", {"name": "SubRoot"}, format="json").json()["id"]
    client.post(
        "/api/categories/",
        {"name": "SubLeaf", "parent": two_root},
        format="json",
    )
    assert (
        client.patch(
            f"/api/categories/{two_root}/",
            {"parent": chain_ids[8]},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.patch(
            f"/api/categories/{two_root}/",
            {"parent": chain_ids[7]},
            format="json",
        ).status_code
        == 200
    )
    assert Category.objects.filter(owner=user, pk=two_root).exists()


@pytest.mark.django_db
def test_category_delete_block_and_promote_collision():
    """分类删除：默认含子分类 400、叶子置空笔记、promote 提升与重名碰撞回滚。"""
    user, client = _create_authed_client("cat_del")

    # 构建根级 "工作" 与 "项目"，项目下有 "WORK"（casefold 同名）及 "后端"
    cat_work = Category.objects.create(owner=user, name="工作")
    cat_proj = Category.objects.create(owner=user, name="项目")
    cat_sub_work = Category.objects.create(owner=user, name="WORK", parent=cat_proj)
    cat_sub_be = Category.objects.create(owner=user, name="后端", parent=cat_proj)
    cat_collision = Category.objects.create(owner=user, name="work")
    note_in_proj = Note.objects.create(owner=user, category=cat_proj, title="项目笔记")

    # 未传 strategy 删除含子分类节点 -> 400
    block_resp = client.delete(f"/api/categories/{cat_proj.id}/")
    assert block_resp.status_code == 400
    assert "子分类" in block_resp.json()["detail"]

    # 非法 strategy -> 400
    bad_strategy = client.delete(f"/api/categories/{cat_proj.id}/?strategy=cascade")
    assert bad_strategy.status_code == 400

    # promote 遇同级 casefold 碰撞 -> 400 且原子回滚
    collision_resp = client.delete(f"/api/categories/{cat_proj.id}/?strategy=promote")
    assert collision_resp.status_code == 400
    assert Category.objects.filter(pk=cat_proj.id).exists()
    cat_sub_be.refresh_from_db()
    assert cat_sub_be.parent_id == cat_proj.id

    # 移除碰撞兄弟后再 promote -> 204，子分类上移且原分类笔记置空
    del_leaf = client.delete(f"/api/categories/{cat_collision.id}/")
    assert del_leaf.status_code == 204
    promote_resp = client.delete(f"/api/categories/{cat_proj.id}/?strategy=promote")
    assert promote_resp.status_code == 204

    assert not Category.objects.filter(pk=cat_proj.id).exists()
    cat_sub_work.refresh_from_db()
    cat_sub_be.refresh_from_db()
    note_in_proj.refresh_from_db()
    assert cat_sub_work.parent_id is None
    assert cat_sub_be.parent_id is None
    assert note_in_proj.category_id is None
    assert Category.objects.filter(pk=cat_work.id).exists()


@pytest.mark.django_db
def test_filter_invalid_params_and_visited_cycle_guard():
    """过滤器对非法入参返 400、跨用户不泄露、include_children 防脏环死循环。"""
    user_a, client_a = _create_authed_client("filter_a")
    user_b, _ = _create_authed_client("filter_b")

    root_a = Category.objects.create(owner=user_a, name="A根")
    child_a = Category.objects.create(owner=user_a, name="A子", parent=root_a)
    cat_b = Category.objects.create(owner=user_b, name="B根")

    n_unclass = Note.objects.create(owner=user_a, category=None, title="未分类")
    n_child = Note.objects.create(owner=user_a, category=child_a, title="子分类笔记")

    # CategoryFilter 非法与语义入参
    for bad in ("abc", "-1", "1.5", "%2B2"):
        assert client_a.get(f"/api/categories/?parent={bad}").status_code == 400
    for root_kw in ("null", "none", "0", "NULL"):
        resp = client_a.get(f"/api/categories/?parent={root_kw}")
        assert resp.status_code == 200
        assert [c["id"] for c in resp.json()] == [root_a.id]

    # 跨用户 parent 返回 [] 不泄露存在性
    other_parent = client_a.get(f"/api/categories/?parent={cat_b.id}")
    assert other_parent.status_code == 200
    assert other_parent.json() == []

    # NoteFilter 非法入参统一 400
    assert client_a.get("/api/notes/?category=abc").status_code == 400
    assert client_a.get("/api/notes/?tag=abc").status_code == 400
    assert client_a.get("/api/notes/?is_favorite=maybe").status_code == 400

    # 未分类关键字筛选
    for kw in ("unclassified", "null", "0"):
        resp = client_a.get(f"/api/notes/?category={kw}")
        assert resp.status_code == 200
        assert [n["id"] for n in resp.json()["results"]] == [n_unclass.id]

    # 跨用户 category + include_children=true 返回空集
    other_cat_notes = client_a.get(
        f"/api/notes/?category={cat_b.id}&include_children=true"
    )
    assert other_cat_notes.status_code == 200
    assert other_cat_notes.json()["count"] == 0

    # 人为构造脏环 root_a <-> child_a，验证 visited 集合安全终止
    Category.objects.filter(pk=root_a.id).update(parent_id=child_a.id)
    loop_resp = client_a.get(f"/api/notes/?category={root_a.id}&include_children=true")
    assert loop_resp.status_code == 200
    assert [n["id"] for n in loop_resp.json()["results"]] == [n_child.id]


@pytest.mark.django_db
def test_tag_crud_uniqueness_color_and_note_count():
    """标签 CRUD、默认与规范化颜色、iexact 查重、note_count 统计及删除保留笔记。"""
    user_a, client_a = _create_authed_client("tag_a")
    _, client_b = _create_authed_client("tag_b")

    # 创建态无 annotate 应默认返回 note_count == 0，颜色规范化大写
    create_1 = client_a.post(
        "/api/tags/",
        {"name": "  Django  ", "color": "#10b981"},
        format="json",
    )
    assert create_1.status_code == 201
    t1 = create_1.json()
    assert t1["name"] == "Django"
    assert t1["color"] == "#10B981"
    assert t1["note_count"] == 0

    # 省略或空颜色回落默认 #3B82F6
    create_2 = client_a.post("/api/tags/", {"name": "Python", "color": ""}, format="json")
    assert create_2.status_code == 201
    assert create_2.json()["color"] == "#3B82F6"
    t2_id = create_2.json()["id"]

    # 非法颜色与同用户 iexact 重名返 400
    assert (
        client_a.post(
            "/api/tags/", {"name": "BadColor", "color": "red"}, format="json"
        ).status_code
        == 400
    )
    assert (
        client_a.post(
            "/api/tags/", {"name": "django"}, format="json"
        ).status_code
        == 400
    )

    # 跨用户可创建同名标签
    assert client_b.post("/api/tags/", {"name": "Django"}, format="json").status_code == 201

    # 仅改 name 不覆盖自定义颜色
    patch_t1 = client_a.patch(
        f"/api/tags/{t1['id']}/",
        {"name": "Django5"},
        format="json",
    )
    assert patch_t1.status_code == 200
    assert patch_t1.json()["color"] == "#10B981"

    # 绑定活跃笔记与软删笔记，验证 note_count 排除软删
    tag_obj = Tag.objects.get(pk=t1["id"])
    n_alive = Note.objects.create(owner=user_a, title="活跃笔记")
    n_alive.tags.add(tag_obj)
    n_dead = Note.objects.create(owner=user_a, title="已删笔记", is_deleted=True)
    n_dead.tags.add(tag_obj)

    list_resp = client_a.get("/api/tags/?search=jan")
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert len(items) == 1
    assert items[0]["id"] == t1["id"]
    assert items[0]["note_count"] == 1

    # 删除标签仅解绑 M2M，不删除笔记
    assert client_a.delete(f"/api/tags/{t1['id']}/").status_code == 204
    assert Note.objects.filter(pk=n_alive.id, is_deleted=False).exists()
    assert client_a.delete(f"/api/tags/{t2_id}/").status_code == 204


@pytest.mark.django_db
def test_note_create_empty_draft_expected_updated_at_and_readonly_fields():
    """POST 空草稿、误传 expected_updated_at 容错，以及锁定只读系统字段与 owner。"""
    user_a, client_a = _create_authed_client("note_create_a")
    user_b, _ = _create_authed_client("note_create_b")

    # 空体草稿
    empty_resp = client_a.post("/api/notes/", {}, format="json")
    assert empty_resp.status_code == 201
    empty_data = empty_resp.json()
    assert empty_data["title"] == DEFAULT_NOTE_TITLE
    assert empty_data["content"] == ""
    assert empty_data["index_status"] == IndexStatus.PENDING
    assert empty_data["content_hash"] == compute_note_content_hash(DEFAULT_NOTE_TITLE, "")
    assert "owner" not in empty_data

    # POST 误传 expected_updated_at + 企图篡改系统字段 + 空白 title
    tamper_post = client_a.post(
        "/api/notes/",
        {
            "title": "   ",
            "content": "正文内容",
            "expected_updated_at": "2026-12-01T00:00:00Z",
            "is_deleted": True,
            "deleted_at": "2026-12-01T00:00:00Z",
            "index_status": "completed",
            "index_error": "hacked",
            "content_hash": "fake_hash",
            "owner": user_b.id,
        },
        format="json",
    )
    assert tamper_post.status_code == 201
    created = tamper_post.json()
    assert created["title"] == DEFAULT_NOTE_TITLE
    assert created["is_deleted"] is False
    assert created["deleted_at"] is None
    assert created["index_status"] == IndexStatus.PENDING
    assert created["index_error"] == ""
    assert created["content_hash"] == compute_note_content_hash(DEFAULT_NOTE_TITLE, "正文内容")
    assert Note.objects.get(pk=created["id"]).owner_id == user_a.id

    # PATCH 企图篡改只读字段与 owner
    tamper_patch = client_a.patch(
        f"/api/notes/{created['id']}/",
        {
            "is_deleted": True,
            "index_status": "completed",
            "index_error": "hacked",
            "content_hash": "0" * 64,
            "owner": user_b.id,
        },
        format="json",
    )
    assert tamper_patch.status_code == 200
    patched = tamper_patch.json()
    assert patched["is_deleted"] is False
    assert patched["index_status"] == IndexStatus.PENDING
    assert patched["index_error"] == ""
    assert Note.objects.get(pk=created["id"]).owner_id == user_a.id

    # title 超过 200 字符返 400
    long_title = client_a.post("/api/notes/", {"title": "x" * 201}, format="json")
    assert long_title.status_code == 400


@pytest.mark.django_db
def test_note_list_pagination_filter_ordering_and_tag_distinct():
    """笔记分页、120 字符摘要、树级筛选、标签去重、收藏筛选与排序。"""
    user, client = _create_authed_client("note_list")

    root = Category.objects.create(owner=user, name="根")
    sub = Category.objects.create(owner=user, name="子", parent=root)
    tag1 = Tag.objects.create(owner=user, name="T1")
    tag2 = Tag.objects.create(owner=user, name="T2")

    long_content = "第一行   内容\n\n" + ("A" * 150)
    n1 = Note.objects.create(
        owner=user,
        category=root,
        title="B标题",
        content=long_content,
        is_favorite=True,
    )
    n1.tags.set([tag1, tag2])

    n2 = Note.objects.create(
        owner=user,
        category=sub,
        title="A标题",
        content="子分类正文",
        is_favorite=False,
    )
    n2.tags.set([tag1])

    # 分页与 excerpt 长度校验
    page_resp = client.get("/api/notes/?page=1&page_size=1")
    assert page_resp.status_code == 200
    page_data = page_resp.json()
    assert page_data["count"] == 2
    assert page_data["next"] is not None
    assert len(page_data["results"]) == 1

    all_resp = client.get("/api/notes/?ordering=title")
    assert all_resp.status_code == 200
    items = all_resp.json()["results"]
    assert [i["id"] for i in items] == [n2.id, n1.id]
    assert len(items[1]["excerpt"]) == 120
    assert "\n" not in items[1]["excerpt"]

    # include_children 开关对比
    only_root = client.get(f"/api/notes/?category={root.id}&include_children=false")
    assert [i["id"] for i in only_root.json()["results"]] == [n1.id]

    with_children = client.get(f"/api/notes/?category={root.id}&include_children=1")
    assert {i["id"] for i in with_children.json()["results"]} == {n1.id, n2.id}

    # tag 筛选不重复
    by_tag = client.get(f"/api/notes/?tag={tag1.id}")
    assert by_tag.json()["count"] == 2
    assert len(by_tag.json()["results"]) == 2

    # is_favorite 支持 true/false/1/0
    assert client.get("/api/notes/?is_favorite=1").json()["count"] == 1
    assert client.get("/api/notes/?is_favorite=false").json()["count"] == 1


@pytest.mark.django_db
def test_note_optimistic_concurrency_conflict_and_concurrent_soft_delete():
    """乐观锁 409 响应、Z/+08:00 等价时间比对、以及更新遇并发软删除返 404。"""
    user, client = _create_authed_client("note_occ")
    note = Note.objects.create(owner=user, title="初始标题", content="初始内容")
    stale_ts = "2020-01-01T00:00:00Z"

    # 过期时间触发 409 Conflict
    conflict_resp = client.patch(
        f"/api/notes/{note.id}/",
        {"title": "新标题", "expected_updated_at": stale_ts},
        format="json",
    )
    assert conflict_resp.status_code == 409
    body = conflict_resp.json()
    assert body["code"] == "note_version_conflict"
    assert "detail" in body
    assert body["server_updated_at"] == body["server_note"]["updated_at"]
    assert body["server_note"]["title"] == "初始标题"

    # PUT 同样受乐观锁保护
    put_conflict = client.put(
        f"/api/notes/{note.id}/",
        {"title": "PUT标题", "content": "x", "expected_updated_at": stale_ts},
        format="json",
    )
    assert put_conflict.status_code == 409

    # 使用等价的 Z 格式 UTC 时间戳正常更新
    note.refresh_from_db()
    utc_z = note.updated_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    ok_resp = client.patch(
        f"/api/notes/{note.id}/",
        {"title": "UTC匹配更新", "expected_updated_at": utc_z},
        format="json",
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["title"] == "UTC匹配更新"

    # 兼容不传 expected_updated_at 的局部更新
    no_ts_resp = client.patch(
        f"/api/notes/{note.id}/",
        {"content": "无时间戳更新"},
        format="json",
    )
    assert no_ts_resp.status_code == 200

    # 模拟单表 select_for_update() 时目标已被并发软删除 -> 返回 404
    def fake_select_for_update(*args, **kwargs):
        Note.objects.filter(pk=note.id).update(is_deleted=True)
        return Note.objects.all().select_for_update()

    with patch.object(Note.objects, "select_for_update", side_effect=fake_select_for_update):
        deleted_race = client.patch(
            f"/api/notes/{note.id}/",
            {"title": "并发软删冲突"},
            format="json",
        )
    assert deleted_race.status_code == 404


@pytest.mark.django_db
def test_note_favorite_soft_delete_and_update_fields_consistency():
    """收藏切换、软删除及 update_fields 一致性（非正文改动不重置 COMPLETED）。"""
    user, client = _create_authed_client("note_fav")
    cat = Category.objects.create(owner=user, name="工作")
    tag = Tag.objects.create(owner=user, name="重点")
    note = Note.objects.create(owner=user, title="测试笔记", content="line1\nline2")
    old_hash = note.content_hash

    Note.objects.filter(pk=note.id).update(
        index_status=IndexStatus.COMPLETED,
        index_error="",
    )

    # 无参 Toggle -> True
    fav1 = client.post(f"/api/notes/{note.id}/favorite/", {}, format="json")
    assert fav1.status_code == 200
    assert fav1.json()["is_favorite"] is True

    # 传参幂等设置 -> True
    fav2 = client.post(
        f"/api/notes/{note.id}/favorite/",
        {"is_favorite": True},
        format="json",
    )
    assert fav2.status_code == 200
    assert fav2.json()["is_favorite"] is True

    # 非法参数 -> 400
    assert (
        client.post(
            f"/api/notes/{note.id}/favorite/",
            {"is_favorite": "invalid"},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/notes/{note.id}/favorite/",
            {"is_favorite": None},
            format="json",
        ).status_code
        == 400
    )

    # 仅改分类/标签或仅替换 \n -> \r\n，不重置 index_status
    patch_meta = client.patch(
        f"/api/notes/{note.id}/",
        {"category": cat.id, "tags": [tag.id, tag.id], "content": "line1\r\nline2"},
        format="json",
    )
    assert patch_meta.status_code == 200
    assert patch_meta.json()["content_hash"] == old_hash
    assert patch_meta.json()["index_status"] == IndexStatus.COMPLETED
    assert len(patch_meta.json()["tags"]) == 1

    # 模型层 update_fields=["is_favorite", "updated_at"] 保持 COMPLETED
    note.refresh_from_db()
    note.is_favorite = False
    note.save(update_fields=["is_favorite", "updated_at"])
    note.refresh_from_db()
    assert note.index_status == IndexStatus.COMPLETED

    # 模型层 update_fields=["title"] 修改标题，必须同步更新 content_hash 与 index_status
    note.title = "标题已修改"
    note.save(update_fields=["title"])
    note.refresh_from_db()
    assert note.content_hash == compute_note_content_hash("标题已修改", "line1\r\nline2")
    assert note.index_status == IndexStatus.PENDING

    # 软删除：不篡改 content_hash，此后详情/列表/收藏全部 404
    hash_before_del = note.content_hash
    del_resp = client.delete(f"/api/notes/{note.id}/")
    assert del_resp.status_code == 204
    note.refresh_from_db()
    assert note.is_deleted is True
    assert note.deleted_at is not None
    assert note.content_hash == hash_before_del
    assert client.get(f"/api/notes/{note.id}/").status_code == 404
    assert client.patch(f"/api/notes/{note.id}/", {"title": "x"}, format="json").status_code == 404
    assert client.delete(f"/api/notes/{note.id}/").status_code == 404
    assert client.post(f"/api/notes/{note.id}/favorite/", {}, format="json").status_code == 404


@pytest.mark.django_db
def test_cross_user_isolation_and_foreign_key_ownership():
    """跨用户读写删统一返 404，请求体尝试绑定他人外键统一返 400。"""
    user_a, _ = _create_authed_client("iso_a")
    user_b, client_b = _create_authed_client("iso_b")

    cat_a = Category.objects.create(owner=user_a, name="A分类")
    tag_a = Tag.objects.create(owner=user_a, name="A标签")
    tag_b = Tag.objects.create(owner=user_b, name="B标签")
    note_a = Note.objects.create(owner=user_a, category=cat_a, title="A的秘密")

    # 资源越权操作全 404
    for method, url in [
        ("get", f"/api/categories/{cat_a.id}/"),
        ("patch", f"/api/categories/{cat_a.id}/"),
        ("delete", f"/api/categories/{cat_a.id}/"),
        ("get", f"/api/tags/{tag_a.id}/"),
        ("patch", f"/api/tags/{tag_a.id}/"),
        ("delete", f"/api/tags/{tag_a.id}/"),
        ("get", f"/api/notes/{note_a.id}/"),
        ("patch", f"/api/notes/{note_a.id}/"),
        ("delete", f"/api/notes/{note_a.id}/"),
        ("post", f"/api/notes/{note_a.id}/favorite/"),
    ]:
        resp = getattr(client_b, method)(url, {}, format="json")
        assert resp.status_code == 404

    # 外键越权绑定全 400（含混入单个他人 tag）
    assert (
        client_b.post(
            "/api/categories/",
            {"name": "借壳", "parent": cat_a.id},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client_b.post(
            "/api/notes/",
            {"title": "偷分类", "category": cat_a.id},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client_b.post(
            "/api/notes/",
            {"title": "偷标签", "tags": [tag_b.id, tag_a.id]},
            format="json",
        ).status_code
        == 400
    )


@pytest.mark.django_db
def test_register_triggers_onboarding_notes_idempotently():
    """注册应自动生成 2 层分类、3 个标签与 3 篇《上手指南》笔记且支持幂等调用。"""
    client = APIClient()
    resp = client.post(
        "/api/auth/register/",
        {
            "username": "newcomer",
            "password": "StrongPassword123!",
            "password_confirm": "StrongPassword123!",
        },
        format="json",
    )
    assert resp.status_code == 201
    user = User.objects.get(username="newcomer")

    categories = Category.objects.filter(owner=user).order_by("id")
    assert categories.count() == 2
    assert categories[0].name == "入门指南"
    assert categories[0].parent_id is None
    assert categories[1].name == "语法与进阶"
    assert categories[1].parent_id == categories[0].id

    tags = set(Tag.objects.filter(owner=user).values_list("name", flat=True))
    assert tags == {"上手指南", "Markdown", "双链示例"}

    notes = list(Note.objects.filter(owner=user).order_by("id"))
    assert len(notes) == 3
    by_title = {n.title: n for n in notes}
    assert set(by_title.keys()) == {
        "欢迎使用 PKM 个人知识库",
        "Markdown 与公式语法示范",
        "双向链接与知识图谱预告",
    }
    assert by_title["欢迎使用 PKM 个人知识库"].is_favorite is True
    assert by_title["Markdown 与公式语法示范"].is_favorite is False
    assert "$" in by_title["Markdown 与公式语法示范"].content
    assert "$$" in by_title["Markdown 与公式语法示范"].content
    assert "[[Markdown 与公式语法示范]]" in by_title["欢迎使用 PKM 个人知识库"].content
    assert "[[欢迎使用 PKM 个人知识库]]" in by_title["双向链接与知识图谱预告"].content
    for note in notes:
        assert note.content_hash == compute_note_content_hash(note.title, note.content)
        assert note.index_status == IndexStatus.PENDING

    # 幂等重复调用不会新增任何笔记
    second_call = create_onboarding_notes(user)
    assert second_call == []
    assert Note.objects.filter(owner=user).count() == 3


@pytest.mark.django_db
def test_openapi_schema_with_notes_module():
    """匿名访问 /api/schema/ 应返回 200 且包含完整的 notes 模块接口路径。"""
    client = APIClient()
    resp = client.get("/api/schema/?format=json")
    assert resp.status_code == 200
    schema = resp.json()
    paths = schema.get("paths", {})
    assert "/api/categories/" in paths
    assert "/api/categories/tree/" in paths
    assert "/api/tags/" in paths
    assert "/api/notes/" in paths
    assert "/api/notes/{id}/favorite/" in paths
