"""M4 全文搜索、Markdown 双向链接引擎与知识图谱 API 完整单元测试。"""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APIClient

from apps.notes.models import Category, Note, NoteLink, Tag, compute_note_content_hash
from apps.notes.services.links import extract_wiki_link_titles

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
def test_search_links_graph_endpoints_require_auth():
    """T1：未登录访问标题联想、搜索、反链与图谱端点一律返回 401。"""
    client = APIClient()
    for url in (
        "/api/notes/titles/",
        "/api/search/",
        "/api/notes/1/backlinks/",
        "/api/graph/",
    ):
        resp = client.get(url)
        assert resp.status_code == 401


@pytest.mark.django_db
def test_wikilink_parsing_code_exclusion_self_link_and_dedup():
    """T2：校验围栏/行内代码跳过、转义忽略、空白修剪、防自链、超长过滤与大小写去重。"""
    over_limit = "超长标题" * 60
    sample_md = (
        "普通段落引用 [[  目标笔记  ]] 与重复 [[目标笔记]] 以及大小写 [[TARGET]] [[target]]。\n\n"
        "忽略空双链 [[   ]] 与自身标题 [[source note]] / [[Source Note]]，忽略超长 [["
        f"{over_limit}]]。\n\n"
        "行内代码 `[[行内单反引号]]` 与多反引号 `` `[[行内双反引号]]` `` 与 ```[[单行三反引号]]```。\n\n"
        "合并防护：[[左侧 `[[中间代码]]` 右侧]] 与转义 \\[[被转义]] 与反转义 \\`[[有效标题]]\\`。\n\n"
        "```python\n"
        "[[围栏代码块内]]\n"
        "```\n\n"
        "~~~~markdown\n"
        "[[波浪线围栏内]]\n"
        "~~~~\n\n"
        "````\n"
        "```\n"
        "[[嵌套四反引号围栏内]]\n"
        "````\n\n"
        "正常有效 [[真目标]] 与孤立反引号 ` 之后的 [[孤立反引号后]]。\n\n"
        "未闭合反引号 ` 段落\n\n"
        "跨空行新段落 [[跨空行保留]]。\n\n"
        "```text\n"
        "[[未闭合围栏直到文件末尾]]\n"
    )
    extracted = extract_wiki_link_titles(sample_md, exclude_title="source note")
    assert extracted == [
        "目标笔记",
        "TARGET",
        "有效标题",
        "真目标",
        "孤立反引号后",
        "跨空行保留",
    ]

    # 通过 API 落库验证不触发 uniq_notelink_source_title IntegrityError，且仅改标签不破坏链接
    user, client = _create_authed_client("link_parser_user")
    tag = Tag.objects.create(owner=user, name="测试标签")
    target = client.post(
        "/api/notes/",
        {"title": "Target", "content": "target body"},
        format="json",
    )
    assert target.status_code == 201
    target_id = target.json()["id"]

    source_resp = client.post(
        "/api/notes/",
        {
            "title": "Source Note",
            "content": "引用 [[  Target  ]] 与 [[target]] 以及自身 [[SOURCE NOTE]] 与 `[[忽略]]`",
        },
        format="json",
    )
    assert source_resp.status_code == 201
    source_id = source_resp.json()["id"]

    links = list(NoteLink.objects.filter(source_id=source_id).order_by("id"))
    assert len(links) == 1
    assert links[0].target_id == target_id
    assert links[0].target_title == "Target"

    # 仅修改标签，原有 NoteLink 主键与目标保持不变
    old_link_id = links[0].id
    patch_tag = client.patch(
        f"/api/notes/{source_id}/",
        {"tags": [tag.id]},
        format="json",
    )
    assert patch_tag.status_code == 200
    assert list(
        NoteLink.objects.filter(source_id=source_id).values_list("id", "target_id")
    ) == [(old_link_id, target_id)]


@pytest.mark.django_db
def test_wikilink_latest_duplicate_title_and_dangling_autocomplete():
    """T3：同名多篇取最新 updated_at；新建/重命名自动补全同用户悬空链且隔离跨用户。"""
    user_a, client_a = _create_authed_client("dangling_a")
    _user_b, client_b = _create_authed_client("dangling_b")

    # 1. 同用户同名多篇活跃笔记应指向 updated_at 最新者
    dup_old = Note.objects.create(owner=user_a, title="同名主题", content="old")
    dup_new = Note.objects.create(owner=user_a, title="同名主题", content="new")
    now = timezone.now()
    Note.objects.filter(pk=dup_old.pk).update(updated_at=now - timedelta(hours=2))
    Note.objects.filter(pk=dup_new.pk).update(updated_at=now - timedelta(minutes=5))

    src_dup = client_a.post(
        "/api/notes/",
        {"title": "来源笔记", "content": "指向 [[同名主题]]"},
        format="json",
    )
    assert src_dup.status_code == 201
    dup_link = NoteLink.objects.get(source_id=src_dup.json()["id"])
    assert dup_link.target_id == dup_new.id

    # 2. 先建悬空链接 [[待建百科]]
    dangling_src = client_a.post(
        "/api/notes/",
        {"title": "索引页", "content": "期待 [[待建百科]] 与 [[未来条目]]"},
        format="json",
    )
    assert dangling_src.status_code == 201
    src_id = dangling_src.json()["id"]
    link_pending = NoteLink.objects.get(source_id=src_id, target_title="待建百科")
    assert link_pending.target_id is None

    # 3. 用户 B 新建同名笔记不应补全用户 A 的悬空链
    b_note = client_b.post(
        "/api/notes/",
        {"title": "待建百科", "content": "B 的内容"},
        format="json",
    )
    assert b_note.status_code == 201
    link_pending.refresh_from_db()
    assert link_pending.target_id is None

    # 4. 用户 A 新建同名笔记自动补全 target
    a_created = client_a.post(
        "/api/notes/",
        {"title": "待建百科", "content": "A 补全"},
        format="json",
    )
    assert a_created.status_code == 201
    link_pending.refresh_from_db()
    assert link_pending.target_id == a_created.json()["id"]

    # 5. 用户 A 先建草稿再重命名为 "未来条目"（或大小写变体），自动补全；再改名则自动解绑
    draft_resp = client_a.post(
        "/api/notes/",
        {"title": "临时草稿", "content": "正文"},
        format="json",
    )
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()["id"]

    rename_resp = client_a.patch(
        f"/api/notes/{draft_id}/",
        {"title": "未来条目"},
        format="json",
    )
    assert rename_resp.status_code == 200
    link_future = NoteLink.objects.get(source_id=src_id, target_title="未来条目")
    assert link_future.target_id == draft_id

    rename_away = client_a.patch(
        f"/api/notes/{draft_id}/",
        {"title": "其他标题"},
        format="json",
    )
    assert rename_away.status_code == 200
    link_future.refresh_from_db()
    assert link_future.target_id is None


@pytest.mark.django_db
def test_soft_delete_unbinds_backlinks_and_hides_from_graph():
    """T4：软删除目标笔记后解绑入链（target=None）、保留 content_hash 并从反链与图谱隐身。"""
    _user, client = _create_authed_client("soft_del_links")

    note_c = client.post(
        "/api/notes/",
        {"title": "笔记C", "content": "终点"},
        format="json",
    ).json()
    note_b = client.post(
        "/api/notes/",
        {"title": "笔记B", "content": "中间引用 [[笔记C]]"},
        format="json",
    ).json()
    note_a = client.post(
        "/api/notes/",
        {"title": "笔记A", "content": "起点引用 [[笔记B]]"},
        format="json",
    ).json()

    b_obj = Note.objects.get(pk=note_b["id"])
    hash_before = b_obj.content_hash
    assert hash_before == compute_note_content_hash("笔记B", "中间引用 [[笔记C]]")

    # 软删除 B
    del_resp = client.delete(f"/api/notes/{note_b['id']}/")
    assert del_resp.status_code == 204
    b_obj.refresh_from_db()
    assert b_obj.is_deleted is True
    assert b_obj.deleted_at is not None
    assert b_obj.content_hash == hash_before

    # 重复删除同一笔记返回 404
    assert client.delete(f"/api/notes/{note_b['id']}/").status_code == 404

    # A 的 outlinks 中 B 降级为悬空 exists=False
    a_bl = client.get(f"/api/notes/{note_a['id']}/backlinks/")
    assert a_bl.status_code == 200
    assert a_bl.json()["outlinks"] == [
        {"target_id": None, "target_title": "笔记B", "exists": False}
    ]

    # C 的 backlinks 不再出现已软删除的 B
    c_bl = client.get(f"/api/notes/{note_c['id']}/backlinks/")
    assert c_bl.status_code == 200
    assert c_bl.json()["backlinks"] == []

    # 图谱中仅剩 A 与 C，无 B 节点及 A->B/B->C 边
    graph = client.get("/api/graph/").json()
    node_ids = {n["id"] for n in graph["nodes"]}
    assert node_ids == {note_a["id"], note_c["id"]}
    assert graph["links"] == []


@pytest.mark.django_db
def test_onboarding_notes_create_real_links_without_inline_code_noise():
    """T5：注册自动生成 3 篇《上手指南》与 5 条真实双链，不误解析行内代码。"""
    client = APIClient()
    reg = client.post(
        "/api/auth/register/",
        {
            "username": "onboard_graph_user",
            "password": "StrongPassword123!",
            "password_confirm": "StrongPassword123!",
        },
        format="json",
    )
    assert reg.status_code == 201
    access = reg.json()["access"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

    user = User.objects.get(username="onboard_graph_user")
    links = NoteLink.objects.filter(source__owner=user)
    assert links.count() == 5
    assert not links.filter(target__isnull=True).exists()
    assert not links.filter(target_title__in=["笔记标题", "双链"]).exists()

    graph_resp = client.get("/api/graph/")
    assert graph_resp.status_code == 200
    graph = graph_resp.json()
    assert len(graph["nodes"]) == 3
    assert len(graph["links"]) == 5
    degree_by_title = {node["title"]: node["degree"] for node in graph["nodes"]}
    assert degree_by_title["欢迎使用 PKM 个人知识库"] == 4
    assert degree_by_title["Markdown 与公式语法示范"] == 3
    assert degree_by_title["双向链接与知识图谱预告"] == 3


@pytest.mark.django_db
def test_note_titles_autocomplete_filtering_ordering_and_limit():
    """T6：标题联想最多返回 50 条、按 -updated_at/-id 排序、过滤软删除与他人数据且支持 q。"""
    user_a, client_a = _create_authed_client("titles_a")
    user_b, _ = _create_authed_client("titles_b")

    base_time = timezone.now()
    created_ids: list[int] = []
    for idx in range(55):
        note = Note.objects.create(
            owner=user_a,
            title=f"标题条目_{idx:02d}" if idx != 52 else "特殊关键词联想目标",
        )
        Note.objects.filter(pk=note.pk).update(
            updated_at=base_time + timedelta(seconds=idx)
        )
        created_ids.append(note.id)

    Note.objects.create(owner=user_a, title="已删除特殊关键词", is_deleted=True)
    Note.objects.create(owner=user_b, title="他人特殊关键词")

    all_resp = client_a.get("/api/notes/titles/")
    assert all_resp.status_code == 200
    rows = all_resp.json()
    assert isinstance(rows, list)
    assert len(rows) == 50
    # 最新的 50 条（idx 54 down to 5）
    assert [row["id"] for row in rows] == list(reversed(created_ids[5:]))
    assert set(rows[0].keys()) == {"id", "title"}

    q_resp = client_a.get("/api/notes/titles/", {"q": "特殊关键词"})
    assert q_resp.status_code == 200
    assert q_resp.json() == [{"id": created_ids[52], "title": "特殊关键词联想目标"}]


@pytest.mark.django_db
def test_fulltext_search_ranking_and_filters():
    """T7：全文搜索标题权重优先、多词 AND、空 q、多维筛选、分页与非法参数 400。"""
    user, client = _create_authed_client("search_rank_user")
    cat_root = Category.objects.create(owner=user, name="后端")
    cat_child = Category.objects.create(owner=user, name="Django子分类", parent=cat_root)
    tag_py = Tag.objects.create(owner=user, name="Python", color="#10B981")
    tag_db = Tag.objects.create(owner=user, name="数据库", color="#3B82F6")

    # 仅正文多次命中 Django，更新时间更晚
    n_content = Note.objects.create(
        owner=user,
        category=cat_root,
        title="日常随笔",
        content="Django Django Django 乐观锁 原理详解",
        is_favorite=False,
    )
    n_content.tags.add(tag_py, tag_db)

    # 标题命中 Django，正文命中 乐观锁，更新时间更早但仍须排第一
    n_title = Note.objects.create(
        owner=user,
        category=cat_child,
        title="Django 工程实践",
        content="通过 select_for_update 与 乐观锁 防止并发覆盖",
        is_favorite=True,
    )
    n_title.tags.add(tag_py)

    # 仅有 Django，缺少 乐观锁（用于验证多词 AND）
    n_partial = Note.objects.create(
        owner=user,
        category=None,
        title="Django 路由配置",
        content="DefaultRouter 说明",
        is_favorite=False,
    )

    now = timezone.now()
    Note.objects.filter(pk=n_title.pk).update(updated_at=now - timedelta(minutes=10))
    Note.objects.filter(pk=n_content.pk).update(updated_at=now - timedelta(minutes=1))
    Note.objects.filter(pk=n_partial.pk).update(updated_at=now)

    # 1. 多关键词跨 title+content AND 搜索与标题权重排序
    resp = client.get("/api/search/", {"q": "Django 乐观锁"})
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["count"] == 2
    assert [item["id"] for item in payload["results"]] == [n_title.id, n_content.id]
    first = payload["results"][0]
    assert set(first.keys()) == {
        "id",
        "title",
        "title_highlighted",
        "snippet",
        "match_count",
        "category_detail",
        "tags_detail",
        "is_favorite",
        "updated_at",
    }
    assert first["category_detail"] == {"id": cat_child.id, "name": "Django子分类"}
    assert len(first["tags_detail"]) == 1

    # 2. 空/纯空白 q 与分类树、未分类、标签去重、收藏筛选、分页
    empty_q = client.get("/api/search/", {"q": "   ", "page": 1, "page_size": 2})
    assert empty_q.status_code == 200
    assert empty_q.json()["count"] == 3
    assert len(empty_q.json()["results"]) == 2
    assert empty_q.json()["results"][0]["match_count"] == 0

    for unclass_val in ("unclassified", "null", "0"):
        unclass = client.get("/api/search/", {"category": unclass_val})
        assert unclass.status_code == 200
        assert [r["id"] for r in unclass.json()["results"]] == [n_partial.id]

    no_children = client.get(
        "/api/search/", {"category": cat_root.id, "include_children": "false"}
    )
    assert [r["id"] for r in no_children.json()["results"]] == [n_content.id]

    with_children = client.get(
        "/api/search/", {"category": cat_root.id, "include_children": "true"}
    )
    assert {r["id"] for r in with_children.json()["results"]} == {
        n_content.id,
        n_title.id,
    }

    by_tag = client.get("/api/search/", {"tag": tag_py.id, "is_favorite": "true"})
    assert by_tag.status_code == 200
    assert [r["id"] for r in by_tag.json()["results"]] == [n_title.id]

    # 3. 非法查询参数统一返回 400
    for bad_params in (
        {"category": "abc"},
        {"category": "-1"},
        {"include_children": "maybe"},
        {"tag": "abc"},
        {"is_favorite": "maybe"},
    ):
        bad_resp = client.get("/api/search/", bad_params)
        assert bad_resp.status_code == 400


@pytest.mark.django_db
def test_fulltext_search_xss_escaping_and_highlight_edge_cases():
    """T8：XSS 载荷 HTML 转义、实体保护、mark 自包含与重叠词高亮边界验证。"""
    user, client = _create_authed_client("search_xss_user")
    n_xss = Note.objects.create(
        owner=user,
        title='<script>alert(1)</script> & Django mark',
        content='危险载荷 "><img src=x onerror=alert(1)> 以及 python3 与 abcdef 和 lt',
    )
    n_title_only = Note.objects.create(
        owner=user,
        title="仅标题命中关键词",
        content='<img src=x onerror=alert(2)> & <b>raw</b>',
    )

    # 1. 搜索 <script> 与 alert：不得出现未转义脚本标签
    r_script = client.get("/api/search/", {"q": "<script>"})
    assert r_script.status_code == 200
    item_s = r_script.json()["results"][0]
    assert "<script>" not in item_s["title_highlighted"]
    assert "<mark>&lt;script&gt;</mark>" in item_s["title_highlighted"]
    assert "<img" not in item_s["snippet"]
    assert "&lt;img" in item_s["snippet"]

    # 2. 搜索 mark：生成标签不得被自身再次拆包破坏
    r_mark = client.get("/api/search/", {"q": "mark"})
    item_m = r_mark.json()["results"][0]
    assert "<mark>mark</mark>" in item_m["title_highlighted"]
    assert "<<mark>" not in item_m["title_highlighted"]

    # 3. 搜索 lt：不得破坏 &lt; 实体
    r_lt = client.get("/api/search/", {"q": "lt"})
    assert r_lt.json()["count"] == 1
    item_lt = r_lt.json()["results"][0]
    assert "&<mark>lt</mark>;" not in item_lt["title_highlighted"]
    assert "&lt;script&gt;" in item_lt["title_highlighted"]
    assert "<mark>lt</mark>" in item_lt["snippet"]

    # 4. 大小写保留与重叠/子串词合并
    r_overlap = client.get("/api/search/", {"q": "django python python3 abc bcd"})
    assert r_overlap.status_code == 200
    item_o = r_overlap.json()["results"][0]
    assert item_o["id"] == n_xss.id
    assert "<mark>Django</mark>" in item_o["title_highlighted"]
    assert "<mark>python3</mark>" in item_o["snippet"]
    assert "<mark>abcd</mark>" in item_o["snippet"]
    assert "<mark><mark>" not in item_o["snippet"]
    assert item_o["match_count"] >= 3

    # 5. 仅标题命中时 snippet 同样执行 HTML 转义
    r_title_only = client.get("/api/search/", {"q": "仅标题命中关键词"})
    assert r_title_only.status_code == 200
    item_t = r_title_only.json()["results"][0]
    assert item_t["id"] == n_title_only.id
    assert "<img" not in item_t["snippet"]
    assert "<b>" not in item_t["snippet"]
    assert "&lt;img" in item_t["snippet"]


@pytest.mark.django_db
def test_backlinks_excerpt_outlinks_and_404_guards():
    """T9：验证反向链接摘要（跳过代码块）、出链存在性与越权/软删/非法 ID 404 防护。"""
    user_a, client_a = _create_authed_client("bl_a")
    user_b, client_b = _create_authed_client("bl_b")

    target = client_a.post(
        "/api/notes/",
        {"title": "核心概念", "content": "引用 [[已有子笔记]] 与 [[未建条目]]"},
        format="json",
    ).json()
    sub = client_a.post(
        "/api/notes/",
        {"title": "已有子笔记", "content": "子笔记内容"},
        format="json",
    ).json()
    source = client_a.post(
        "/api/notes/",
        {
            "title": "来源笔记",
            "content": (
                "```\n[[核心概念]] 代码内不作为摘要\n```\n\n"
                "这是一段较长的前置正文介绍，用于把上下文窗口向后推移超过四十个字符，"
                "确保正文在这里提及 [[核心概念]] 用于构建图谱。"
            ),
        },
        format="json",
    ).json()
    deleted_note = Note.objects.create(
        owner=user_a, title="已删除笔记", is_deleted=True
    )
    b_note = Note.objects.create(owner=user_b, title="他人笔记")

    bl_resp = client_a.get(f"/api/notes/{target['id']}/backlinks/")
    assert bl_resp.status_code == 200
    data = bl_resp.json()
    assert data["note_id"] == target["id"]
    assert len(data["backlinks"]) == 1
    assert data["backlinks"][0]["id"] == source["id"]
    assert data["backlinks"][0]["title"] == "来源笔记"
    assert "[[核心概念]]" in data["backlinks"][0]["excerpt"]
    assert "代码内不作为摘要" not in data["backlinks"][0]["excerpt"]
    assert data["outlinks"] == [
        {"target_id": sub["id"], "target_title": "已有子笔记", "exists": True},
        {"target_id": None, "target_title": "未建条目", "exists": False},
    ]

    # 非法 ID、不存在 ID、软删除 ID、跨用户 ID 一律 404
    for bad_id in ("abc", 999999, deleted_note.id, b_note.id):
        assert client_a.get(f"/api/notes/{bad_id}/backlinks/").status_code == 404
    assert client_b.get(f"/api/notes/{target['id']}/backlinks/").status_code == 404


@pytest.mark.django_db
def test_knowledge_graph_degrees_dedup_no_self_loop_and_filters():
    """T10：验证图谱 degree、有向去重、自环剔除、孤立节点开关、分类子图与 400 参数校验。"""
    user, client = _create_authed_client("graph_topo_user")
    cat1 = Category.objects.create(owner=user, name="主分类")
    cat2 = Category.objects.create(owner=user, name="副分类")

    n_a = client.post(
        "/api/notes/",
        {"title": "节点A", "category": cat1.id, "content": "连向 [[节点B]] 与 [[节点C]]"},
        format="json",
    ).json()
    n_b = client.post(
        "/api/notes/",
        {"title": "节点B", "category": cat1.id, "content": "回连 [[节点A]]"},
        format="json",
    ).json()
    n_c = client.post(
        "/api/notes/",
        {"title": "节点C", "category": cat2.id, "content": "被 A 引用"},
        format="json",
    ).json()
    n_iso = client.post(
        "/api/notes/",
        {"title": "孤立节点", "category": None, "content": "无任何连接"},
        format="json",
    ).json()

    # 人工注入脏自环与大小写重复边，验证服务层纵深去重防自环
    NoteLink.objects.create(
        source_id=n_a["id"], target_id=n_a["id"], target_title="节点A"
    )
    NoteLink.objects.create(
        source_id=n_a["id"], target_id=n_b["id"], target_title="节点b"
    )

    full_graph = client.get("/api/graph/").json()
    assert len(full_graph["nodes"]) == 4
    assert {(e["source"], e["target"]) for e in full_graph["links"]} == {
        (n_a["id"], n_b["id"]),
        (n_b["id"], n_a["id"]),
        (n_a["id"], n_c["id"]),
    }
    assert len(full_graph["links"]) == 3
    deg = {node["id"]: node["degree"] for node in full_graph["nodes"]}
    assert deg[n_a["id"]] == 3  # A->B, B->A, A->C
    assert deg[n_b["id"]] == 2
    assert deg[n_c["id"]] == 1
    assert deg[n_iso["id"]] == 0

    # include_isolated=false 剔除孤立节点
    no_iso = client.get("/api/graph/", {"include_isolated": "false"}).json()
    assert {n["id"] for n in no_iso["nodes"]} == {n_a["id"], n_b["id"], n_c["id"]}

    # category=cat1.id 仅保留两端都在 cat1 的节点与边（A<->B），剔除 A->C
    cat1_graph = client.get("/api/graph/", {"category": cat1.id}).json()
    assert {n["id"] for n in cat1_graph["nodes"]} == {n_a["id"], n_b["id"]}
    assert {(e["source"], e["target"]) for e in cat1_graph["links"]} == {
        (n_a["id"], n_b["id"]),
        (n_b["id"], n_a["id"]),
    }

    # category=unclassified 仅包含孤立节点
    unclass_graph = client.get("/api/graph/", {"category": "unclassified"}).json()
    assert [n["id"] for n in unclass_graph["nodes"]] == [n_iso["id"]]

    # 非法参数返 400
    for bad in ({"category": "bad"}, {"category": "-3"}, {"include_isolated": "yes"}):
        assert client.get("/api/graph/", bad).status_code == 400


@pytest.mark.django_db
def test_cross_user_isolation_across_search_titles_backlinks_and_graph():
    """T11：跨用户完全隔离——搜索、标题联想、图谱、筛选外键均零泄露，反链越权返 404。"""
    user_a, client_a = _create_authed_client("iso_m4_a")
    _user_b, client_b = _create_authed_client("iso_m4_b")

    cat_a = Category.objects.create(owner=user_a, name="A秘密分类")
    tag_a = Tag.objects.create(owner=user_a, name="A秘密标签")
    note_a1 = client_a.post(
        "/api/notes/",
        {
            "title": "绝密方案",
            "category": cat_a.id,
            "tags": [tag_a.id],
            "content": "关联 [[绝密子项]]",
        },
        format="json",
    ).json()
    note_a2 = client_a.post(
        "/api/notes/",
        {"title": "绝密子项", "category": cat_a.id, "content": "绝密内容"},
        format="json",
    ).json()

    note_b = client_b.post(
        "/api/notes/",
        {"title": "绝密方案", "content": "B 自己的普通内容"},
        format="json",
    ).json()

    # 1. B 搜索、联想、图谱均仅见 B 自己的数据
    b_titles = client_b.get("/api/notes/titles/", {"q": "绝密"}).json()
    assert b_titles == [{"id": note_b["id"], "title": "绝密方案"}]

    b_search = client_b.get("/api/search/", {"q": "绝密"}).json()
    assert [r["id"] for r in b_search["results"]] == [note_b["id"]]

    b_graph = client_b.get("/api/graph/").json()
    assert [n["id"] for n in b_graph["nodes"]] == [note_b["id"]]
    assert b_graph["links"] == []

    # 2. B 传入 A 的分类或标签 ID 不报错也不泄露 A 数据
    assert client_b.get("/api/search/", {"category": cat_a.id}).json()["results"] == []
    assert (
        client_b.get(
            "/api/search/", {"category": cat_a.id, "include_children": "true"}
        ).json()["results"]
        == []
    )
    assert client_b.get("/api/search/", {"tag": tag_a.id}).json()["results"] == []
    assert client_b.get("/api/graph/", {"category": cat_a.id}).json() == {
        "nodes": [],
        "links": [],
    }

    # 3. B 访问 A 的反链返回 404
    assert client_b.get(f"/api/notes/{note_a1['id']}/backlinks/").status_code == 404
    assert client_b.get(f"/api/notes/{note_a2['id']}/backlinks/").status_code == 404


@pytest.mark.django_db
def test_openapi_schema_includes_m4_endpoints_without_errors():
    """T12：OpenAPI Schema 完整包含 M4 四大接口路径且 drf-spectacular 校验无报错。"""
    client = APIClient()
    resp = client.get("/api/schema/?format=json")
    assert resp.status_code == 200
    paths = resp.json().get("paths", {})
    for expected_path in (
        "/api/notes/titles/",
        "/api/search/",
        "/api/notes/{id}/backlinks/",
        "/api/graph/",
    ):
        assert expected_path in paths

    generator = SchemaGenerator()
    schema = generator.get_schema(request=None, public=True)
    assert "/api/search/" in schema["paths"]
    assert "/api/graph/" in schema["paths"]


@pytest.mark.django_db
def test_search_and_graph_int64_overflow_and_many_terms_guards():
    """T13：验证超 64 位有符号整型参数均返 400（防 500 OverflowError）及极多搜索词不崩溃。"""
    user, client = _create_authed_client("int64_guard_user")
    Note.objects.create(owner=user, title="边界测试笔记", content="用于触发数据库真实查询")

    max_int64 = "9223372036854775807"
    overflow_int64 = "9223372036854775808"
    huge_digits = "9" * 5000

    # 超出 64 位有符号整型上限的 category / tag 一律返 400
    for bad_val in (overflow_int64, "9" * 40, huge_digits):
        resp_search_cat = client.get("/api/search/", {"category": bad_val})
        assert resp_search_cat.status_code == 400

        resp_search_tag = client.get("/api/search/", {"tag": bad_val})
        assert resp_search_tag.status_code == 400

        resp_graph_cat = client.get("/api/graph/", {"category": bad_val})
        assert resp_graph_cat.status_code == 400

    # 原有非数字与非正整数 400 校验保持不变
    for bad_legacy in ("abc", "-1", "00"):
        assert client.get("/api/search/", {"category": bad_legacy}).status_code == 400
        assert client.get("/api/search/", {"tag": bad_legacy}).status_code == 400
        assert client.get("/api/graph/", {"category": bad_legacy}).status_code == 400

    # 合法 64 位上限值 9223372036854775807 不触发溢出并正常返 200
    ok_search_cat = client.get("/api/search/", {"category": max_int64})
    assert ok_search_cat.status_code == 200
    assert ok_search_cat.json()["results"] == []

    ok_search_tag = client.get("/api/search/", {"tag": max_int64})
    assert ok_search_tag.status_code == 200
    assert ok_search_tag.json()["results"] == []

    ok_graph_cat = client.get("/api/graph/", {"category": max_int64})
    assert ok_graph_cat.status_code == 200
    assert ok_graph_cat.json() == {"nodes": [], "links": []}

    # 超 4300 位全零或前导零数字串必须在 lstrip("0") 前被拦截并返 400（防 Python int 转换 500）
    for huge_zero_val in ("0" * 4301, "0" * 5000, ("0" * 4300) + "1"):
        assert client.get("/api/search/", {"category": huge_zero_val}).status_code == 400
        assert client.get("/api/search/", {"tag": huge_zero_val}).status_code == 400
        assert client.get("/api/graph/", {"category": huge_zero_val}).status_code == 400

    # 合理长度的前导零有效正整数（如 21 位 "0"*20+"1"）仍应正常放行返 200
    leading_zero_valid = ("0" * 20) + "1"
    lz_search_cat = client.get("/api/search/", {"category": leading_zero_valid})
    assert lz_search_cat.status_code == 200
    assert "results" in lz_search_cat.json()

    lz_search_tag = client.get("/api/search/", {"tag": leading_zero_valid})
    assert lz_search_tag.status_code == 200
    assert "results" in lz_search_tag.json()

    lz_graph_cat = client.get("/api/graph/", {"category": leading_zero_valid})
    assert lz_graph_cat.status_code == 200
    assert set(lz_graph_cat.json().keys()) == {"nodes", "links"}

    # 极多关键词 q 不引发 RecursionError 或 SQLite 表达式树超限 500
    many_terms_q = " ".join(f"kw{i}" for i in range(600))
    many_resp = client.get("/api/search/", {"q": many_terms_q})
    assert many_resp.status_code == 200
    assert many_resp.json()["results"] == []
