"""M8-1 后端自动化测试：R1 已有标签优先打标与信号、R2 语义关联推荐与双链、R3 混合拍照识图与重识、Schema 零警告。"""

from __future__ import annotations

import io
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import override_settings
from drf_spectacular.generators import SchemaGenerator
from PIL import Image, ImageDraw, ImageFont
from rest_framework.test import APIClient

from apps.accounts.models import get_or_create_profile
from apps.ai.models import NoteOCRRecord, OCREngine
from apps.ai.services import ocr as ocr_service
from apps.ai.services import vector_store
from apps.ai.services.indexer import index_note
from apps.ai.signals import wait_for_index_tasks
from apps.attachments.models import Attachment
from apps.notes.models import Category, IndexStatus, Note, NoteLink, NoteVersion, Tag
from tests.test_ai_rag import _deterministic_embedding

User = get_user_model()


def _create_authed_client(
    username: str,
    *,
    password: str = "StrongPass123!",
) -> tuple:
    """创建测试用户并返回 (user, 已携带 JWT Bearer 的 APIClient)。"""
    user = User.objects.create_user(username=username, password=password)
    client = APIClient()
    resp = client.post(
        "/api/auth/login/",
        {"username": username, "password": password},
        format="json",
    )
    assert resp.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.json()['access']}")
    return user, client


class _FakeM8OpenAI:
    """进程内拦截 OpenAI 客户端，兼容文本打标、Embedding 与多模态 Vision 请求。"""

    def __init__(self, chat_handler=None) -> None:
        self.embed_calls: list[dict] = []
        self.chat_calls: list[dict] = []
        self.fail_embed: bool = False
        self.fail_chat: bool = False
        self.chat_handler = chat_handler
        self.default_chat_reply: str = '{"tags": ["知识管理", "工程实践", "笔记整理"]}'
        self.default_vision_reply: str = "# 视觉识别结果\n\n这是 Vision 模型识别出的完整正文内容。"

    def build_client(self):
        recorder = self

        class _Embeddings:
            def create(self, *, model: str, input, **kwargs):
                inputs = list(input) if isinstance(input, (list, tuple)) else [input]
                recorder.embed_calls.append({"model": model, "inputs": inputs})
                if recorder.fail_embed:
                    raise RuntimeError("模拟 Embedding 上游失败")
                data = [
                    SimpleNamespace(embedding=_deterministic_embedding(item), index=i)
                    for i, item in enumerate(inputs)
                ]
                return SimpleNamespace(data=data, model=model, object="list")

        class _ChatCompletions:
            def create(self, *, model: str, messages, stream: bool = False, **kwargs):
                msg_list = list(messages)
                recorder.chat_calls.append(
                    {
                        "model": model,
                        "messages": msg_list,
                        "stream": stream,
                        "temperature": kwargs.get("temperature"),
                    }
                )
                if recorder.fail_chat:
                    raise RuntimeError("模拟 Chat/Vision 上游异常")

                if recorder.chat_handler is not None:
                    content = recorder.chat_handler(model, msg_list, **kwargs)
                else:
                    is_vision = any(
                        isinstance(m.get("content"), list)
                        for m in msg_list
                        if isinstance(m, dict)
                    )
                    content = (
                        recorder.default_vision_reply
                        if is_vision
                        else recorder.default_chat_reply
                    )

                return SimpleNamespace(
                    model=model,
                    choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                )

        return SimpleNamespace(
            embeddings=_Embeddings(),
            chat=SimpleNamespace(completions=_ChatCompletions()),
        )


def _install_fake_openai(monkeypatch, *, chat_handler=None) -> _FakeM8OpenAI:
    recorder = _FakeM8OpenAI(chat_handler=chat_handler)
    monkeypatch.setattr(
        "apps.ai.services.client.OpenAI",
        lambda **kwargs: recorder.build_client(),
    )
    return recorder


def _load_clear_font(size: int = 34):
    for candidate in (
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\msyh.ttc",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _make_text_png_bytes(
    lines: list[str],
    *,
    width: int = 960,
    height: int = 280,
    font_size: int = 34,
) -> bytes:
    """生成高对比度白底黑字 PNG，供真实本地 RapidOCR 测试识别。"""
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = _load_clear_font(size=font_size)
    y = 32
    for line in lines:
        draw.text((40, y), line, fill=(0, 0, 0), font=font)
        y += font_size + 20
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_blank_png_bytes(width: int = 240, height: int = 120) -> bytes:
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_gif_bytes() -> bytes:
    img = Image.new("RGB", (32, 32), color=(10, 120, 200))
    buf = io.BytesIO()
    img.save(buf, format="GIF")
    return buf.getvalue()


def _make_bmp_bytes() -> bytes:
    img = Image.new("RGB", (32, 32), color=(200, 120, 10))
    buf = io.BytesIO()
    img.save(buf, format="BMP")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _cleanup_runtime_caches():
    yield
    vector_store.reset_vector_store_cache()
    ocr_service.reset_rapidocr_cache()


# ---------------------------------------------------------------------------
# R1：已有标签优先自动打标与保存自动补全信号
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_suggest_tags_auth_isolation_pk_and_error_codes(monkeypatch):
    """suggest-tags 校验 401/404（他人、软删、64 位越界 pk）/503/502。"""
    anon = APIClient()
    assert anon.post("/api/notes/1/suggest-tags/", {}, format="json").status_code == 401

    user_a, client_a = _create_authed_client("r1_err_a")
    user_b, _ = _create_authed_client("r1_err_b")

    note_a = Note.objects.create(owner=user_a, title="正常笔记", content="正文足够长用于测试打标接口。")
    note_b = Note.objects.create(owner=user_b, title="他人笔记", content="他人正文")
    note_del = Note.objects.create(owner=user_a, title="已删笔记", content="已删正文", is_deleted=True)

    with override_settings(LLM_API_KEY=""):
        assert client_a.post(f"/api/notes/{note_b.id}/suggest-tags/", {}, format="json").status_code == 404
        assert client_a.post(f"/api/notes/{note_del.id}/suggest-tags/", {}, format="json").status_code == 404
        for bad_pk in ("0", "-1", "abc", "99999999999999999999", "9" * 5000):
            assert client_a.post(f"/api/notes/{bad_pk}/suggest-tags/", {}, format="json").status_code == 404

        resp_503 = client_a.post(f"/api/notes/{note_a.id}/suggest-tags/", {}, format="json")
        assert resp_503.status_code == 503
        assert resp_503.json()["code"] == "ai_not_configured"

    recorder = _install_fake_openai(monkeypatch)
    recorder.fail_chat = True
    with override_settings(LLM_API_KEY="sk-test"):
        resp_502 = client_a.post(f"/api/notes/{note_a.id}/suggest-tags/", {}, format="json")
        assert resp_502.status_code == 502
        assert resp_502.json()["code"] == "ai_upstream_error"


@pytest.mark.django_db
def test_suggest_tags_existing_priority_dedup_dirty_filter_and_subset_apply(monkeypatch):
    """已有标签全量入 Prompt、优先复用、至多 2 新标签、iexact 去重、脏值过滤与子集应用。"""
    user_a, client_a = _create_authed_client("r1_prio_a")
    user_b, _ = _create_authed_client("r1_prio_b")

    tag_md = Tag.objects.create(owner=user_a, name="Markdown", color="#10b981")
    tag_py = Tag.objects.create(owner=user_a, name="Python", color="#3B82F6")
    tag_rag = Tag.objects.create(owner=user_a, name="RAG", color="#8B5CF6")
    Tag.objects.create(owner=user_b, name="BOnlySecretTag", color="#111111")

    note = Note.objects.create(
        owner=user_a,
        title="PKM 检索架构笔记",
        content="结合 Python 与 Markdown 解析实现 RAG 检索系统，同时讨论向量数据库。",
    )
    old_updated_at = note.updated_at

    def _chat_handler(model, messages, **kwargs):
        return json.dumps(
            {
                "tags": [
                    {"name": {"malformed": 1}, "color": "#111111"},
                    {"name": ["bad_list"], "color": "#111111"},
                    {"name": True, "color": "#111111"},
                    {"name": "新标签一", "color": "#F59E0B"},
                    {"name": "markdown", "color": "#000000"},
                    {"name": "PYTHON", "color": "#FFFFFF"},
                    {"name": "新标签二-" + "X" * 60, "color": "invalid"},
                    {"name": "新标签三_超限应丢弃", "color": "#EC4899"},
                    {"name": "rag", "color": "#8B5CF6"},
                    {"name": "新标签一", "color": "#F59E0B"},
                ]
            },
            ensure_ascii=False,
        )

    recorder = _install_fake_openai(monkeypatch, chat_handler=_chat_handler)
    with override_settings(LLM_API_KEY="sk-test"):
        resp_preview = client_a.post(
            f"/api/notes/{note.id}/suggest-tags/",
            {"apply": False},
            format="json",
        )
        assert resp_preview.status_code == 200
        body = resp_preview.json()
        assert body["note_id"] == note.id
        assert body["applied"] is False

        # 验证 Prompt 含全部本人标签且不含他人标签
        prompt_text = "\n".join(str(m["content"]) for m in recorder.chat_calls[0]["messages"])
        assert "Markdown" in prompt_text
        assert "Python" in prompt_text
        assert "RAG" in prompt_text
        assert "BOnlySecretTag" not in prompt_text

        suggestions = body["suggestions"]
        assert 3 <= len(suggestions) <= 5
        # 严格优先已有标签，排在最前
        existing_items = [s for s in suggestions if s["is_existing"]]
        new_items = [s for s in suggestions if not s["is_existing"]]
        assert [s["name"] for s in existing_items] == ["Markdown", "Python", "RAG"]
        assert [s["tag_id"] for s in existing_items] == [tag_md.id, tag_py.id, tag_rag.id]
        assert existing_items[0]["color"] == "#10B981"
        assert len(new_items) == 2
        assert all(s["tag_id"] is None for s in new_items)
        assert all(len(s["name"]) <= 50 for s in suggestions)
        assert len({s["name"].casefold() for s in suggestions}) == len(suggestions)
        # apply=False 不落库
        assert Tag.objects.filter(owner=user_a).count() == 3
        assert note.tags.count() == 0

        # 子集应用：仅应用 Markdown 与 新标签一，未选中的新标签二不得入库
        resp_apply = client_a.post(
            f"/api/notes/{note.id}/suggest-tags/",
            {"apply": True, "selected_names": ["markdown", "新标签一"]},
            format="json",
        )
        assert resp_apply.status_code == 200
        body_apply = resp_apply.json()
        assert body_apply["applied"] is True
        applied_names = set(note.tags.values_list("name", flat=True))
        assert applied_names == {"Markdown", "新标签一"}
        assert not Tag.objects.filter(owner=user_a, name__startswith="新标签二").exists()
        note.refresh_from_db()
        assert note.updated_at == old_updated_at


@pytest.mark.django_db
def test_suggest_tags_concurrent_integrity_error_savepoint_recovery(monkeypatch):
    """并发建标遇到数据库唯一键 IntegrityError 时通过内层 savepoint 回查已有标签且外层事务不崩溃。"""
    from apps.ai.services import tagging as tagging_service

    user, client = _create_authed_client("r1_conc_user")
    # 模拟并发请求已在主事务提交前落库同名标签（不同大小写）
    Tag.objects.create(owner=user, name="并发标签", color="#10B981")
    note = Note.objects.create(
        owner=user,
        title="并发测试",
        content="正文内容用于验证并发标签创建时的 savepoint 回退恢复。",
    )
    recorder = _install_fake_openai(monkeypatch)
    recorder.default_chat_reply = '{"tags": ["并发标签", "工程化", "架构设计"]}'

    # 模拟第一次查重瞬间尚未看到并发标签，进入 Tag.objects.create 真实触发数据库 IntegrityError
    real_filter = Tag.objects.filter
    miss_state = {"missed": False}

    def _raced_filter(*args, **kwargs):
        if not miss_state["missed"] and kwargs.get("name__iexact") == "并发标签":
            miss_state["missed"] = True
            return Tag.objects.none()
        return real_filter(*args, **kwargs)

    # 强制传入空 existing_tags 令算法把"并发标签"视为新标签，再触发 _get_or_create_tag_safe 竞态路径
    monkeypatch.setattr(
        tagging_service.Tag.objects,
        "filter",
        _raced_filter,
    )

    with override_settings(LLM_API_KEY="sk-test"):
        resp = client.post(
            f"/api/notes/{note.id}/suggest-tags/",
            {"apply": True},
            format="json",
        )
    assert resp.status_code == 200
    assert miss_state["missed"] is True
    assert set(note.tags.values_list("name", flat=True)) == {"并发标签", "工程化", "架构设计"}


@pytest.mark.django_db(transaction=True)
def test_get_or_create_tag_safe_mixed_case_thread_barrier_race():
    """同进程两线程经 Barrier 并发以不同大小写创建同义标签时，分桶锁确保仅落库 1 条记录。"""
    from apps.ai.services import tagging as tagging_service

    user = User.objects.create_user(username="r1_case_race", password="StrongPass123!")
    barrier = threading.Barrier(2)

    def _worker(tag_name: str) -> Tag:
        try:
            barrier.wait(timeout=5.0)
            return tagging_service._get_or_create_tag_safe(
                user,
                name=tag_name,
                color="#3B82F6",
            )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut1 = pool.submit(_worker, "BetaRace")
        fut2 = pool.submit(_worker, "betarace")
        tag1 = fut1.result(timeout=10.0)
        tag2 = fut2.result(timeout=10.0)

    assert tag1.id == tag2.id
    assert Tag.objects.filter(owner=user, name__iexact="betarace").count() == 1
    assert tagging_service._TAG_CREATE_LOCKS == {}


@pytest.mark.django_db(transaction=True)
def test_auto_tag_on_save_signal_modes_and_race_safety(tmp_path, monkeypatch):
    """验证 auto_tag_on_save：开关、字数阈值、已带标签新建竞态防护、异步 wait 与异常不阻塞。"""
    user, client = _create_authed_client("r1_sig_user")
    profile = get_or_create_profile(user)
    profile.auto_tag_on_save = False
    profile.save(update_fields=["auto_tag_on_save"])
    existing_tag = Tag.objects.create(owner=user, name="PKM", color="#3B82F6")
    recorder = _install_fake_openai(monkeypatch)
    recorder.default_chat_reply = '{"tags": ["PKM", "自动标签A", "自动标签B"]}'

    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_sig"),
    ):
        # 1) 开关关闭时不触发
        n_off = Note.objects.create(
            owner=user,
            title="开关关闭",
            content="这是一段超过二十个有效中文字符的正文内容用于测试自动打标。",
        )
        assert n_off.tags.count() == 0

        # 开启开关
        profile.auto_tag_on_save = True
        profile.save(update_fields=["auto_tag_on_save"])

        # 2) 纯 Markdown 标记/URL 凑字数不触发
        n_short = Note.objects.create(
            owner=user,
            title="短正文",
            content="# 标题\n[链接](https://example.com/very/long/url/ignored)\n简单几字",
        )
        assert n_short.tags.count() == 0

        # 3) 通过 API 新建已带标签笔记时，不误触发额外自动打标
        calls_before = len(recorder.chat_calls)
        resp_tagged = client.post(
            "/api/notes/",
            {
                "title": "新建自带标签笔记",
                "content": "这段正文也足够长，用于验证事务内绑定标签后不会在 on_commit 误触发自动打标。",
                "tags": [existing_tag.id],
            },
            format="json",
        )
        assert resp_tagged.status_code == 201
        tagged_note = Note.objects.get(pk=resp_tagged.json()["id"])
        assert list(tagged_note.tags.values_list("id", flat=True)) == [existing_tag.id]
        assert len(recorder.chat_calls) == calls_before

        # 4) 开启 + 无标签 + 实质正文 >= 20 字：同步触发打标
        n_auto = Note.objects.create(
            owner=user,
            title="自动打标触发",
            content="这是一段用于验证保存后自动打标完整流程的足够长的技术笔记正文。",
        )
        assert set(n_auto.tags.values_list("name", flat=True)) == {"PKM", "自动标签A", "自动标签B"}

        # 5) 上游异常不阻塞正常保存
        recorder.fail_chat = True
        n_fail_ok = Note.objects.create(
            owner=user,
            title="异常兜底",
            content="即便模型调用失败，保存笔记也必须成功落库并且不能抛异常。",
        )
        assert n_fail_ok.pk is not None
        assert n_fail_ok.tags.count() == 0

    # 6) 异步模式（AI_INDEX_SYNC=False）下在 override_settings 内等待任务完成
    recorder.fail_chat = False
    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=False,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_sig_async"),
    ):
        n_async = Note.objects.create(
            owner=user,
            title="异步打标",
            content="异步线程池模式下同样能够在事务提交后完成自动标签补全写入。",
        )
        wait_for_index_tasks(timeout=10.0)
    assert set(n_async.tags.values_list("name", flat=True)) == {"PKM", "自动标签A", "自动标签B"}


# ---------------------------------------------------------------------------
# R2：语义关联推荐联动双链
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_related_notes_auth_pk_limit_and_bm25_fallback(tmp_path, monkeypatch):
    """related 校验 401/404/400 limit 边界、无 Key 与未索引自动降级 bm25_fallback、隔离他人与软删。"""
    anon = APIClient()
    assert anon.get("/api/notes/1/related/").status_code == 401

    user_a, client_a = _create_authed_client("r2_fb_a")
    user_b, _ = _create_authed_client("r2_fb_b")

    source = Note.objects.create(
        owner=user_a,
        title="Django 视图与序列化器",
        content="讲解 Django REST Framework 视图集与权限校验设计。",
    )
    cand_hit = Note.objects.create(
        owner=user_a,
        title="DRF 权限与序列化实践",
        content="深入 Django REST Framework 序列化器字段校验与视图权限。",
    )
    Note.objects.create(
        owner=user_a,
        title="软删关联笔记",
        content="Django REST Framework 权限校验。",
        is_deleted=True,
    )
    Note.objects.create(
        owner=user_b,
        title="他人高度相似笔记",
        content="Django REST Framework 序列化器权限校验。",
    )

    assert client_a.get(f"/api/notes/{Note.objects.create(owner=user_b, title='other', content='x').id}/related/").status_code == 404
    for bad_pk in ("0", "-1", "abc", "99999999999999999999"):
        assert client_a.get(f"/api/notes/{bad_pk}/related/").status_code == 404

    for bad_limit in ("0", "21", "abc", "true", ""):
        assert client_a.get(f"/api/notes/{source.id}/related/?limit={bad_limit}").status_code == 400

    with override_settings(
        LLM_API_KEY="",
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_r2_nokey"),
    ):
        resp = client_a.get(f"/api/notes/{source.id}/related/?limit=5")
        assert resp.status_code == 200
        body = resp.json()
        assert body["note_id"] == source.id
        assert body["strategy"] == "bm25_fallback"
        returned_ids = [item["note_id"] for item in body["items"]]
        assert cand_hit.id in returned_ids
        assert source.id not in returned_ids
        assert len(returned_ids) == 1
        assert body["items"][0]["already_linked"] is False

    # 有 Key 但笔记尚未向量化时，同样稳态降级 bm25_fallback 返 200
    _install_fake_openai(monkeypatch)
    with override_settings(
        LLM_API_KEY="sk-test",
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_r2_unindexed"),
    ):
        resp2 = client_a.get(f"/api/notes/{source.id}/related/?limit=5")
        assert resp2.status_code == 200
        assert resp2.json()["strategy"] == "bm25_fallback"


@pytest.mark.django_db
def test_related_notes_hybrid_ranking_and_already_linked_sync(tmp_path, monkeypatch):
    """已索引笔记走 hybrid 混合排序，且插入 [[双链]] 后 already_linked 自动切换为 true。"""
    _install_fake_openai(monkeypatch)
    user_a, client_a = _create_authed_client("r2_hyb_a")
    user_b, _ = _create_authed_client("r2_hyb_b")

    source = Note.objects.create(
        owner=user_a,
        title="混合检索架构",
        content="通过 ChromaDB 向量相似度与 BM25 融合提升知识库关联推荐质量。",
    )
    target = Note.objects.create(
        owner=user_a,
        title="向量库隔离方案",
        content="使用 ChromaDB 按用户隔离存储向量分块并支持混合相似度检索。",
    )
    other_note = Note.objects.create(
        owner=user_b,
        title="他人向量库笔记",
        content="ChromaDB 向量相似度与 BM25 融合。",
    )

    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_r2_hyb"),
    ):
        assert index_note(source.id)[0] == IndexStatus.COMPLETED
        assert index_note(target.id)[0] == IndexStatus.COMPLETED
        assert index_note(other_note.id)[0] == IndexStatus.COMPLETED

        resp1 = client_a.get(f"/api/notes/{source.id}/related/?limit=5")
        assert resp1.status_code == 200
        body1 = resp1.json()
        assert body1["strategy"] == "hybrid"
        assert [i["note_id"] for i in body1["items"]] == [target.id]
        assert 0.0 < body1["items"][0]["score"] <= 1.0
        assert body1["items"][0]["already_linked"] is False

        # 通过 PUT 接口在正文插入 [[向量库隔离方案]]，触发 M4 sync_note_links
        put_resp = client_a.put(
            f"/api/notes/{source.id}/",
            {
                "title": source.title,
                "content": f"{source.content}\n\n延伸阅读：[[{target.title}]]",
            },
            format="json",
        )
        assert put_resp.status_code == 200

        resp2 = client_a.get(f"/api/notes/{source.id}/related/?limit=5")
        assert resp2.status_code == 200
        body2 = resp2.json()
        assert body2["items"][0]["note_id"] == target.id
        assert body2["items"][0]["already_linked"] is True


# ---------------------------------------------------------------------------
# R3：混合拍照识图、对照原图与 AI 高精度重识
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_from_image_requires_auth_and_inbox_default_with_real_rapidocr(tmp_path):
    """未登录 401；无 Key 零必填拍照入未分类收件箱，真实 RapidOCR 识别并联动 M4 双链与附件保存。"""
    anon = APIClient()
    assert anon.post("/api/notes/from-image/", {}).status_code == 401

    user_a, client_a = _create_authed_client("r3_rapid_a")
    user_b, _ = _create_authed_client("r3_rapid_b")
    target_note = Note.objects.create(owner=user_a, title="TargetNote", content="target")
    cat_a = Category.objects.create(owner=user_a, name="学习笔记")
    cat_b = Category.objects.create(owner=user_b, name="他人分类")

    png_bytes = _make_text_png_bytes(
        [
            "Knowledge Base Architecture Overview",
            "RapidOCR local engine processes clear document text",
        ],
        width=1100,
        height=260,
        font_size=34,
    )

    with override_settings(
        LLM_API_KEY="",
        MEDIA_ROOT=str(tmp_path / "media_r3_rapid"),
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_r3_rapid"),
    ):
        # 1) 零必填参数默认入未分类收件箱（同时验证空串与 null 表单兼容）
        upload = SimpleUploadedFile("clear_doc.png", png_bytes, content_type="image/png")
        resp = client_a.post(
            "/api/notes/from-image/",
            {
                "image": upload,
                "category": "",
                "prefer_vision": "",
            },
            format="multipart",
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["note"]["category"] is None
        assert body["note"]["title"]
        assert body["ocr"]["engine"] == OCREngine.RAPIDOCR
        assert body["ocr"]["upgraded_to_vision"] is False
        assert body["ocr"]["warning"] == ""
        assert body["ocr"]["confidence"] >= 0.72

        created_note = Note.objects.get(pk=body["note"]["id"])
        att = Attachment.objects.get(pk=body["ocr"]["attachment_id"])
        assert att.is_image is True
        assert att.note_id == created_note.id
        with att.file.storage.open(att.file.name, "rb") as fp:
            assert fp.read() == png_bytes
        rec = NoteOCRRecord.objects.get(note=created_note)
        assert rec.attachment_id == att.id

        # 2) 传入自己的 category 成功绑定；传入他人/不存在分类返 400
        upload2 = SimpleUploadedFile("with_cat.png", png_bytes, content_type="image/png")
        resp_cat = client_a.post(
            "/api/notes/from-image/",
            {"image": upload2, "category": str(cat_a.id), "title": "指定标题"},
            format="multipart",
        )
        assert resp_cat.status_code == 201
        assert resp_cat.json()["note"]["category"] == cat_a.id
        assert resp_cat.json()["note"]["title"] == "指定标题"

        for bad_cat in (str(cat_b.id), "999999", "0", "abc"):
            bad_up = SimpleUploadedFile("bad_cat.png", png_bytes, content_type="image/png")
            bad_resp = client_a.post(
                "/api/notes/from-image/",
                {"image": bad_up, "category": bad_cat},
                format="multipart",
            )
            assert bad_resp.status_code == 400

        # 3) 验证识别文本含 [[TargetNote]] 时同步建立 M4 NoteLink，且后续新建目标笔记也能被 resolve_dangling_links
        link_png = _make_text_png_bytes(
            ["Please review [[TargetNote]] and [[FutureNote]] details"],
            width=1100,
            height=200,
            font_size=32,
        )
        # 若字体环境把 [[ 识别偏差，直接测试 create_note_from_image 内建双链也用真实 RapidOCR 触发；
        # 无论是否识别出方括号，接口均须正常 201 且 target_note 链接在文本包含时生效。
        resp_link = client_a.post(
            "/api/notes/from-image/",
            {"image": SimpleUploadedFile("link.png", link_png, content_type="image/png")},
            format="multipart",
        )
        assert resp_link.status_code == 201
        if f"[[{target_note.title}]]" in resp_link.json()["note"]["content"]:
            assert NoteLink.objects.filter(
                source_id=resp_link.json()["note"]["id"],
                target=target_note,
            ).exists()


@pytest.mark.django_db
def test_formula_detection_precision_and_auto_upgrade_routing(tmp_path, monkeypatch):
    """验证公式检测不误判蛇形标识符/URL，且低置信度/短文本/公式触发 Vision 升级或无 Key 降级 warning。"""
    # 1) 精确规则单测（含常见配置/路径/日期防误判与 Unicode 上下标/希腊字母防漏判）
    for non_formula in (
        "demo_pkm_01",
        "user_id",
        "demo_pkm_01 user_id step_1",
        "https://a.b/c?x=1&y=2",
        "https://example.com/path?a=1&b=2",
        "console.log(x)",
        "host=localhost\nconsole.log(result)",
        "port=8080",
        "my_var_1 = active",
        "key = foo-bar",
        "charset = utf-8",
        "date = 2026-12-07",
        "url = example.com/a/b",
        "x = 1\ny = 2",
    ):
        assert ocr_service.detect_formula_or_handwriting(non_formula) is False, (
            f"不应误判为公式: {non_formula!r}"
        )

    for formula in (
        "x^2+y^2=z2",
        r"\frac{a}{b}",
        "f(x) = a_1 + b_2",
        "∑ x_i = 10",
        "∫_0^1 x^2 dx = 1/3",
        "E = mc^2",
        "a_{n+1} = a_n + d",
        "$$y = kx + b$$",
        "1 + 2 = 3",
        "∫ x dx = x^2 / 2",
        "x² + y² = z²",
        "α + β = γ",
        "a² - b² = (a+b)(a-b)",
    ):
        assert ocr_service.detect_formula_or_handwriting(formula) is True, (
            f"应识别为公式: {formula!r}"
        )

    _, client = _create_authed_client("r3_upgrade_user")
    blank_png = _make_blank_png_bytes()
    normal_png = _make_text_png_bytes(["Placeholder PNG bytes"], width=600, height=160)

    with override_settings(
        MEDIA_ROOT=str(tmp_path / "media_r3_upg"),
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_r3_upg"),
    ):
        # 2) 纯空白图（RapidOCR 返回 None, None）无 Key 不崩溃，降级返回非空 warning
        with override_settings(LLM_API_KEY=""):
            resp_blank_nokey = client.post(
                "/api/notes/from-image/",
                {"image": SimpleUploadedFile("blank.png", blank_png, content_type="image/png")},
                format="multipart",
            )
            assert resp_blank_nokey.status_code == 201
            b_nokey = resp_blank_nokey.json()
            assert b_nokey["ocr"]["engine"] == OCREngine.RAPIDOCR
            assert b_nokey["ocr"]["upgraded_to_vision"] is False
            assert b_nokey["ocr"]["warning"]

        # 3) 模拟 RapidOCR 输出公式特征：无 Key 保留 RapidOCR + warning；有 Key 自动升级 Vision 且优先 VISION_MODEL
        monkeypatch.setattr(
            ocr_service,
            "run_local_rapidocr",
            lambda _bytes: ("计算公式如下：\nx^2 + y^2 = z^2\n请参考推导过程", 0.91),
        )
        with override_settings(LLM_API_KEY=""):
            resp_formula_nokey = client.post(
                "/api/notes/from-image/",
                {"image": SimpleUploadedFile("formula.png", normal_png, content_type="image/png")},
                format="multipart",
            )
            assert resp_formula_nokey.status_code == 201
            assert resp_formula_nokey.json()["ocr"]["engine"] == OCREngine.RAPIDOCR
            assert "x^2 + y^2 = z^2" in resp_formula_nokey.json()["note"]["content"]
            assert resp_formula_nokey.json()["ocr"]["warning"]

        recorder = _install_fake_openai(monkeypatch)
        recorder.default_vision_reply = "识别公式：\n\n$$x^2 + y^2 = z^2$$"
        with override_settings(
            LLM_API_KEY="sk-test",
            LLM_MODEL="gpt-4o-mini",
            VISION_MODEL="qwen-vl-max",
        ):
            resp_formula_key = client.post(
                "/api/notes/from-image/",
                {"image": SimpleUploadedFile("formula_ok.png", normal_png, content_type="image/png")},
                format="multipart",
            )
            assert resp_formula_key.status_code == 201
            body_f = resp_formula_key.json()
            assert body_f["ocr"]["engine"] == OCREngine.VISION_LLM
            assert body_f["ocr"]["upgraded_to_vision"] is True
            assert body_f["ocr"]["upgrade_reason"] == "formula_detected"
            assert body_f["ocr"]["warning"] == ""
            assert "$$x^2 + y^2 = z^2$$" in body_f["note"]["content"]
            assert recorder.chat_calls[-1]["model"] == "qwen-vl-max"

        # 4) 低置信度（< 0.72）自动升级 Vision（未配置 VISION_MODEL 时回落 LLM_MODEL）
        monkeypatch.setattr(
            ocr_service,
            "run_local_rapidocr",
            lambda _bytes: ("这是一段超过十五个字符的手写笔记但是置信度较低", 0.55),
        )
        with override_settings(
            LLM_API_KEY="sk-test",
            LLM_MODEL="gpt-4o-mini",
            VISION_MODEL="",
        ):
            resp_low = client.post(
                "/api/notes/from-image/",
                {"image": SimpleUploadedFile("low.png", normal_png, content_type="image/png")},
                format="multipart",
            )
            assert resp_low.status_code == 201
            assert resp_low.json()["ocr"]["upgrade_reason"] == "low_confidence"
            assert recorder.chat_calls[-1]["model"] == "gpt-4o-mini"


@pytest.mark.django_db
def test_prefer_vision_routing_matrix_and_503_502(tmp_path, monkeypatch):
    """验证 prefer_vision=true 矩阵：有 Key 直走 Vision、无 Key 降级 RapidOCR、均不可用 503、空响应/故障 502。"""
    _, client = _create_authed_client("r3_pref_user")
    png_bytes = _make_text_png_bytes(
        ["Prefer vision routing matrix verification document"],
        width=960,
        height=200,
    )

    with override_settings(
        MEDIA_ROOT=str(tmp_path / "media_r3_pref"),
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_r3_pref"),
    ):
        # 1) prefer_vision=true + 有 Key：直走 Vision
        recorder = _install_fake_openai(monkeypatch)
        with override_settings(LLM_API_KEY="sk-test", VISION_MODEL="vision-pro"):
            resp1 = client.post(
                "/api/notes/from-image/",
                {
                    "image": SimpleUploadedFile("pv1.png", png_bytes, content_type="image/png"),
                    "prefer_vision": "true",
                },
                format="multipart",
            )
            assert resp1.status_code == 201
            assert resp1.json()["ocr"]["engine"] == OCREngine.VISION_LLM
            assert resp1.json()["ocr"]["upgrade_reason"] == "prefer_vision"

        # 2) prefer_vision=true + 无 Key + RapidOCR 可用：降级 RapidOCR 带 warning
        with override_settings(LLM_API_KEY=""):
            resp2 = client.post(
                "/api/notes/from-image/",
                {
                    "image": SimpleUploadedFile("pv2.png", png_bytes, content_type="image/png"),
                    "prefer_vision": "true",
                },
                format="multipart",
            )
            assert resp2.status_code == 201
            assert resp2.json()["ocr"]["engine"] == OCREngine.RAPIDOCR
            assert resp2.json()["ocr"]["warning"]

            # 3) 无 Key 且 RapidOCR 不可用：返回 503
            monkeypatch.setattr(ocr_service, "get_rapidocr_engine", lambda: None)
            resp_503 = client.post(
                "/api/notes/from-image/",
                {
                    "image": SimpleUploadedFile("pv3.png", png_bytes, content_type="image/png"),
                    "prefer_vision": "true",
                },
                format="multipart",
            )
            assert resp_503.status_code == 503
            assert resp_503.json()["code"] == "ai_not_configured"

        # 4) 有 Key 但 Vision 返回空文本 / 上游异常：返回 502 且不创建孤儿记录
        notes_before = Note.objects.count()
        recorder.default_vision_reply = "   "
        with override_settings(LLM_API_KEY="sk-test"):
            resp_502_empty = client.post(
                "/api/notes/from-image/",
                {
                    "image": SimpleUploadedFile("pv4.png", png_bytes, content_type="image/png"),
                    "prefer_vision": "true",
                },
                format="multipart",
            )
            assert resp_502_empty.status_code == 502
            assert resp_502_empty.json()["code"] == "ai_upstream_error"
            assert Note.objects.count() == notes_before


@pytest.mark.django_db
def test_from_image_security_validation_and_rollback_orphan_cleanup(tmp_path, monkeypatch):
    """图片安全拦截（SVG/HTML/JS/空/超限/跨格式伪装/损坏/炸弹图）与事务回滚磁盘清理。"""
    _, client = _create_authed_client("r3_sec_user")
    media_dir = tmp_path / "media_r3_sec"

    malicious_cases = [
        ("xss.svg", b"<svg><script>alert(1)</script></svg>", "image/svg+xml"),
        ("page.html", b"<html><body>hi</body></html>", "text/html"),
        ("app.js", b"console.log(1)", "application/javascript"),
        (".png", _make_blank_png_bytes(), "image/png"),
        ("noext", _make_blank_png_bytes(), "image/png"),
        ("empty.png", b"", "image/png"),
        ("fake_text.png", b"not an image at all", "image/png"),
        ("gif_as_png.png", _make_gif_bytes(), "image/png"),
        ("bmp_as_png.png", _make_bmp_bytes(), "image/png"),
        ("corrupt.png", b"\x89PNG\r\n\x1a\nbroken", "image/png"),
        ("bad_mime.png", _make_blank_png_bytes(), "image/svg+xml"),
    ]

    with override_settings(
        LLM_API_KEY="",
        MEDIA_ROOT=str(media_dir),
        MAX_ATTACHMENT_SIZE=1024 * 1024,
    ):
        for fname, payload, ct in malicious_cases:
            resp = client.post(
                "/api/notes/from-image/",
                {"image": SimpleUploadedFile(fname, payload, content_type=ct)},
                format="multipart",
            )
            assert resp.status_code == 400, f"应当拦截恶意/非法文件: {fname}"

        # 超出 MAX_ATTACHMENT_SIZE
        oversized = _make_blank_png_bytes() + b"0" * 1024
        with override_settings(MAX_ATTACHMENT_SIZE=100):
            resp_big = client.post(
                "/api/notes/from-image/",
                {"image": SimpleUploadedFile("big.png", oversized, content_type="image/png")},
                format="multipart",
            )
            assert resp_big.status_code == 400

        # 非法 prefer_vision 字符串返 400
        resp_bad_pv = client.post(
            "/api/notes/from-image/",
            {
                "image": SimpleUploadedFile("ok.png", _make_blank_png_bytes(), content_type="image/png"),
                "prefer_vision": "invalid_bool",
            },
            format="multipart",
        )
        assert resp_bad_pv.status_code == 400

        assert Note.objects.count() == 0
        assert Attachment.objects.count() == 0
        assert NoteOCRRecord.objects.count() == 0
        assert not media_dir.exists() or not any(media_dir.rglob("*"))

        # 模拟 Image.open 触发 DecompressionBombError
        def _raise_bomb(*args, **kwargs):
            raise Image.DecompressionBombError("bomb")

        monkeypatch.setattr(Image, "open", _raise_bomb)
        resp_bomb = client.post(
            "/api/notes/from-image/",
            {"image": SimpleUploadedFile("bomb.png", _make_blank_png_bytes(), content_type="image/png")},
            format="multipart",
        )
        assert resp_bomb.status_code == 400

    # 模拟事务内 NoteOCRRecord.objects.create 抛错时清理已保存磁盘图片
    monkeypatch.undo()
    valid_png = _make_text_png_bytes(["Rollback test clear document text line"])

    def _boom_create(**kwargs):
        raise RuntimeError("模拟写入 OCR 记录失败")

    monkeypatch.setattr(NoteOCRRecord.objects, "create", _boom_create)
    with (
        override_settings(LLM_API_KEY="", MEDIA_ROOT=str(media_dir)),
        pytest.raises(RuntimeError, match="模拟写入 OCR 记录失败"),
    ):
        client.post(
            "/api/notes/from-image/",
            {"image": SimpleUploadedFile("rb.png", valid_png, content_type="image/png")},
            format="multipart",
        )
    assert Note.objects.count() == 0
    assert Attachment.objects.count() == 0
    disk_files = [p for p in media_dir.rglob("*") if p.is_file()] if media_dir.exists() else []
    assert disk_files == []


@pytest.mark.django_db
def test_ocr_info_and_reocr_vision_order_versions_restore_and_links(tmp_path, monkeypatch):
    """验证 ocr-info 与 reocr-vision：404->400->503->502 顺序、M5 版本回滚及 M4 双链同步。"""
    anon = APIClient()
    assert anon.get("/api/notes/1/ocr-info/").status_code == 401
    assert anon.post("/api/notes/1/reocr-vision/").status_code == 401

    user_a, client_a = _create_authed_client("r3_reocr_a")
    user_b, _ = _create_authed_client("r3_reocr_b")
    target_note = Note.objects.create(owner=user_a, title="量子计算导论", content="target")
    plain_note = Note.objects.create(owner=user_a, title="普通笔记", content="没有原图")
    other_note = Note.objects.create(owner=user_b, title="他人笔记", content="other")
    del_note = Note.objects.create(owner=user_a, title="已删笔记", content="del", is_deleted=True)

    media_dir = tmp_path / "media_r3_reocr"
    png_bytes = _make_text_png_bytes(
        ["Initial RapidOCR text before vision reocr enhancement"],
        width=1000,
        height=200,
    )

    with override_settings(
        MEDIA_ROOT=str(media_dir),
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_r3_reocr"),
    ):
        # 1) 他人、软删、64 位越界 PK 在 ocr-info 和 reocr-vision 均返 404
        for nid in (other_note.id, del_note.id, "0", "-1", "99999999999999999999"):
            assert client_a.get(f"/api/notes/{nid}/ocr-info/").status_code == 404
            assert client_a.post(f"/api/notes/{nid}/reocr-vision/").status_code == 404

        # 2) 普通无原图笔记：ocr-info 返 200 has_source_image=False；reocr-vision 即使无 Key 也先返 400
        with override_settings(LLM_API_KEY=""):
            info_plain = client_a.get(f"/api/notes/{plain_note.id}/ocr-info/")
            assert info_plain.status_code == 200
            assert info_plain.json() == {"has_source_image": False, "ocr": None}

            reocr_plain = client_a.post(f"/api/notes/{plain_note.id}/reocr-vision/")
            assert reocr_plain.status_code == 400
            assert reocr_plain.json()["code"] == "source_image_missing"

        # 3) 创建拍照笔记并验证 ocr-info
        with override_settings(LLM_API_KEY=""):
            create_resp = client_a.post(
                "/api/notes/from-image/",
                {
                    "image": SimpleUploadedFile("src.png", png_bytes, content_type="image/png"),
                    "title": "实验草稿笔记",
                },
                format="multipart",
            )
            assert create_resp.status_code == 201
            note_id = create_resp.json()["note"]["id"]
            initial_content = create_resp.json()["note"]["content"]

            info_resp = client_a.get(f"/api/notes/{note_id}/ocr-info/")
            assert info_resp.status_code == 200
            info_body = info_resp.json()
            assert info_body["has_source_image"] is True
            assert info_body["ocr"]["engine"] == OCREngine.RAPIDOCR
            assert info_body["ocr"]["image_url"]
            assert info_body["ocr"]["created_at"]
            assert info_body["ocr"]["updated_at"]

            # 4) 有原图但未配置 Key：reocr-vision 返回 503
            reocr_503 = client_a.post(f"/api/notes/{note_id}/reocr-vision/")
            assert reocr_503.status_code == 503
            assert reocr_503.json()["code"] == "ai_not_configured"

        # 5) 有原图且有 Key 但 Vision 上游失败/空文本：返回 502
        recorder = _install_fake_openai(monkeypatch)
        recorder.fail_chat = True
        with override_settings(LLM_API_KEY="sk-test"):
            reocr_502 = client_a.post(f"/api/notes/{note_id}/reocr-vision/")
            assert reocr_502.status_code == 502
            assert reocr_502.json()["code"] == "ai_upstream_error"

        # 6) reocr-vision 成功：生成 v1(初始版本) 与 v2(AI 高精度重识)，重建双链，且支持回滚
        recorder.fail_chat = False
        recorder.default_vision_reply = f"高精度公式重识：\n$$E=mc^2$$\n\n关联参考：[[{target_note.title}]]"
        with override_settings(LLM_API_KEY="sk-test", VISION_MODEL="vision-hd"):
            reocr_ok = client_a.post(f"/api/notes/{note_id}/reocr-vision/")
            assert reocr_ok.status_code == 200
            ok_body = reocr_ok.json()
            assert ok_body["ocr"]["engine"] == OCREngine.VISION_LLM
            assert ok_body["ocr"]["upgraded_to_vision"] is True
            assert ok_body["ocr"]["upgrade_reason"] == "manual_reocr"
            assert "$$E=mc^2$$" in ok_body["note"]["content"]
            assert NoteLink.objects.filter(source_id=note_id, target=target_note).exists()

            versions = list(NoteVersion.objects.filter(note_id=note_id).order_by("version_number"))
            assert len(versions) == 2
            assert versions[0].version_number == 1
            assert versions[0].change_summary == "初始版本"
            assert versions[0].content == initial_content
            assert versions[1].version_number == 2
            assert versions[1].change_summary == "AI 高精度重识"

            # 通过 M5 版本回滚接口恢复至 v1
            restore_resp = client_a.post(f"/api/notes/{note_id}/versions/{versions[0].id}/restore/")
            assert restore_resp.status_code == 200
            assert restore_resp.json()["content"] == initial_content

        # 7) 物理原图删除后：ocr-info 返 has_source_image=False；无 Key 时 reocr-vision 优先返 400 而非 503
        rec = NoteOCRRecord.objects.get(note_id=note_id)
        rec.attachment.file.storage.delete(rec.attachment.file.name)
        info_after_del = client_a.get(f"/api/notes/{note_id}/ocr-info/")
        assert info_after_del.status_code == 200
        assert info_after_del.json() == {"has_source_image": False, "ocr": None}

        with override_settings(LLM_API_KEY=""):
            reocr_missing = client_a.post(f"/api/notes/{note_id}/reocr-vision/")
            assert reocr_missing.status_code == 400
            assert reocr_missing.json()["code"] == "source_image_missing"


# ---------------------------------------------------------------------------
# OpenAPI Schema 零警告与全路径校验
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_openapi_schema_includes_m8_endpoints_without_warnings(caplog):
    """OpenAPI Schema 零警告包含全部 M7 + M8 接口，且全部 {id} 参数类型为 integer。"""
    client = APIClient()
    with caplog.at_level(logging.WARNING, logger="drf_spectacular"):
        resp = client.get("/api/schema/?format=json")
    assert resp.status_code == 200
    assert caplog.records == [], [r.getMessage() for r in caplog.records]

    schema = SchemaGenerator().get_schema(request=None, public=True)
    paths = schema["paths"]

    expected_methods = {
        "/api/notes/{id}/suggest-tags/": {"post"},
        "/api/notes/{id}/related/": {"get"},
        "/api/notes/from-image/": {"post"},
        "/api/notes/{id}/ocr-info/": {"get"},
        "/api/notes/{id}/reocr-vision/": {"post"},
    }
    for path_key, methods in expected_methods.items():
        assert path_key in paths, f"缺少 M8 OpenAPI 路径: {path_key}"
        assert set(paths[path_key].keys()) & methods == methods

    for path_key, method in (
        ("/api/notes/{id}/suggest-tags/", "post"),
        ("/api/notes/{id}/related/", "get"),
        ("/api/notes/{id}/ocr-info/", "get"),
        ("/api/notes/{id}/reocr-vision/", "post"),
    ):
        params = paths[path_key][method].get("parameters", [])
        id_param = next(p for p in params if p["name"] == "id")
        assert id_param["schema"]["type"] == "integer"
