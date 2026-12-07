"""M7 后端 AI 底座、Markdown 分块、ChromaDB 多用户隔离、BM25+RRF RAG 与接口完整自动化测试。"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APIClient

from apps.ai.models import AIQueryLog
from apps.ai.services import vector_store
from apps.ai.services.bm25 import BM25Document, BM25Index, tokenize_mixed
from apps.ai.services.chunker import chunk_markdown
from apps.notes.models import Category, IndexStatus, Note, Tag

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


def _deterministic_embedding(text: str, dims: int = 32) -> list[float]:
    """基于混合分词哈希投影的确定性归一化向量，用于离线测试真实余弦相似度排序。"""
    vec = [0.0] * dims
    tokens = tokenize_mixed(text)
    if not tokens:
        vec[0] = 1.0
        return vec
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-12:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


class _FakeOpenAIRecorder:
    """记录调用参数并模拟 OpenAI Embeddings / Chat Completions 行为。"""

    def __init__(self) -> None:
        self.embed_calls: list[dict] = []
        self.chat_calls: list[dict] = []
        self.fail_embed: bool = False
        self.fail_chat: bool = False
        self.fail_mid_stream: bool = False
        self.stream_deltas: list[str] = ["根据您的笔记，", "核心结论如下 [1]。"]
        self.non_stream_answer: str = "综合参考笔记，回答完毕 [1]。"

    def build_client(self):
        recorder = self

        class _Embeddings:
            def create(self, *, model: str, input, **kwargs):
                inputs = list(input) if isinstance(input, (list, tuple)) else [input]
                recorder.embed_calls.append({"model": model, "inputs": inputs})
                if recorder.fail_embed:
                    raise RuntimeError("模拟 Embedding 上游超时")
                data = [
                    SimpleNamespace(embedding=_deterministic_embedding(item), index=i)
                    for i, item in enumerate(inputs)
                ]
                return SimpleNamespace(data=data, model=model, object="list")

        class _ChatCompletions:
            def create(self, *, model: str, messages, stream: bool = False, **kwargs):
                recorder.chat_calls.append(
                    {
                        "model": model,
                        "messages": list(messages),
                        "stream": stream,
                        "temperature": kwargs.get("temperature"),
                    }
                )
                if recorder.fail_chat:
                    raise RuntimeError("模拟 Chat 上游连接拒绝")

                if not stream:
                    return SimpleNamespace(
                        model=model,
                        choices=[
                            SimpleNamespace(
                                message=SimpleNamespace(content=recorder.non_stream_answer)
                            )
                        ],
                    )

                def _stream_gen():
                    for idx, piece in enumerate(recorder.stream_deltas):
                        if recorder.fail_mid_stream and idx == 1:
                            raise RuntimeError("模拟流式中断")
                        yield SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    delta=SimpleNamespace(content=piece)
                                )
                            ]
                        )
                    # 模拟 OpenAI 尾包 choices 为空列表的情况
                    yield SimpleNamespace(choices=[])

                return _stream_gen()

        return SimpleNamespace(
            embeddings=_Embeddings(),
            chat=SimpleNamespace(completions=_ChatCompletions()),
        )


def _install_fake_openai(monkeypatch) -> _FakeOpenAIRecorder:
    recorder = _FakeOpenAIRecorder()
    monkeypatch.setattr(
        "apps.ai.services.client.OpenAI",
        lambda **kwargs: recorder.build_client(),
    )
    return recorder


def _parse_sse_events(raw_bytes: bytes) -> list[tuple[str, dict]]:
    text = raw_bytes.decode("utf-8")
    events: list[tuple[str, dict]] = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = ""
        data_raw = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_raw = line[len("data:") :].strip()
        events.append((ev_name, json.loads(data_raw)))
    return events


@pytest.fixture(autouse=True)
def _cleanup_chroma_cache():
    yield
    vector_store.reset_vector_store_cache()


# ---------------------------------------------------------------------------
# 场景 1：鉴权与无 Key 优雅降级
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_ai_endpoints_require_auth():
    """匿名访问全部 5 个 M7 AI 接口均应返回 401。"""
    client = APIClient()
    assert client.get("/api/ai/status/").status_code == 401
    assert client.post("/api/ai/ask/", {"question": "hi"}, format="json").status_code == 401
    assert client.get("/api/ai/logs/").status_code == 401
    assert client.post("/api/ai/logs/1/feedback/", {"feedback": 1}, format="json").status_code == 401
    assert client.post("/api/notes/1/reindex/").status_code == 401


@pytest.mark.django_db
def test_ai_status_without_key_returns_200_and_counts():
    """未配置 Key 时 /api/ai/status/ 永返 200，且精确统计本人活跃笔记索引状态。"""
    user_a, client_a = _create_authed_client("ai_status_a")
    user_b, _ = _create_authed_client("ai_status_b")

    Note.objects.create(owner=user_a, title="待索引1", content="a")
    n_done = Note.objects.create(owner=user_a, title="已完成", content="b")
    n_proc = Note.objects.create(owner=user_a, title="处理中", content="c")
    n_fail = Note.objects.create(owner=user_a, title="失败", content="d")
    Note.objects.filter(pk=n_done.pk).update(index_status=IndexStatus.COMPLETED)
    Note.objects.filter(pk=n_proc.pk).update(index_status=IndexStatus.PROCESSING)
    Note.objects.filter(pk=n_fail.pk).update(
        index_status=IndexStatus.FAILED, index_error="err"
    )
    # 软删除笔记与他人的笔记不得计入统计
    n_del = Note.objects.create(
        owner=user_a, title="已软删", content="e", is_deleted=True
    )
    Note.objects.filter(pk=n_del.pk).update(index_status=IndexStatus.COMPLETED)
    n_other = Note.objects.create(owner=user_b, title="他人笔记", content="f")
    Note.objects.filter(pk=n_other.pk).update(index_status=IndexStatus.COMPLETED)

    with override_settings(
        LLM_API_KEY="",
        LLM_BASE_URL="",
        LLM_MODEL="",
        EMBEDDING_MODEL="",
    ):
        resp = client_a.get("/api/ai/status/")
        assert resp.status_code == 200
        body = resp.json()
        assert body["configured"] is False
        assert body["base_url_configured"] is False
        assert body["llm_model"] == ""
        assert body["embedding_model"] == ""
        assert body["index_stats"] == {
            "total": 4,
            "completed": 1,
            "pending": 1,
            "processing": 1,
            "failed": 1,
        }

    with override_settings(
        LLM_API_KEY="sk-demo",
        LLM_BASE_URL="https://example.invalid/v1",
        LLM_MODEL="deepseek-chat",
        EMBEDDING_MODEL="text-embedding-3-small",
    ):
        resp2 = client_a.get("/api/ai/status/")
        assert resp2.status_code == 200
        body2 = resp2.json()
        assert body2["configured"] is True
        assert body2["base_url_configured"] is True
        assert body2["llm_model"] == "deepseek-chat"
        assert body2["embedding_model"] == "text-embedding-3-small"


@pytest.mark.django_db(transaction=True)
def test_note_save_without_key_skips_indexing_and_never_fails(monkeypatch, tmp_path):
    """无 Key 时保存或编辑笔记应静默跳过索引，绝不标记为 failed 且零外部调用。"""
    recorder = _install_fake_openai(monkeypatch)
    _user, client = _create_authed_client("ai_skip_user")

    with override_settings(
        LLM_API_KEY="",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma"),
    ):
        create_resp = client.post(
            "/api/notes/",
            {"title": "无Key笔记", "content": "# 第一章\n正文内容"},
            format="json",
        )
        assert create_resp.status_code == 201
        note_id = create_resp.json()["id"]

        note = Note.objects.get(pk=note_id)
        assert note.index_status == IndexStatus.PENDING
        assert note.index_error == ""

        patch_resp = client.patch(
            f"/api/notes/{note_id}/",
            {"content": "# 第一章\n修改后的正文内容"},
            format="json",
        )
        assert patch_resp.status_code == 200
        note.refresh_from_db()
        assert note.index_status == IndexStatus.PENDING
        assert note.index_error == ""
        assert recorder.embed_calls == []


@pytest.mark.django_db
def test_ask_and_reindex_without_key_return_503():
    """无 Key 时 ask 与 본인活跃笔记 reindex 返回 503 ai_not_configured，他人/软删笔记先返 404。"""
    user_a, client_a = _create_authed_client("ai_503_a")
    user_b, _ = _create_authed_client("ai_503_b")
    note_a = Note.objects.create(owner=user_a, title="A笔记", content="hello")
    note_a_deleted = Note.objects.create(
        owner=user_a, title="A软删", content="del", is_deleted=True
    )
    note_b = Note.objects.create(owner=user_b, title="B笔记", content="other")

    with override_settings(LLM_API_KEY=""):
        ask_resp = client_a.post(
            "/api/ai/ask/",
            {"question": "什么是 PKM？"},
            format="json",
        )
        assert ask_resp.status_code == 503
        assert ask_resp.json()["code"] == "ai_not_configured"

        reindex_resp = client_a.post(f"/api/notes/{note_a.id}/reindex/")
        assert reindex_resp.status_code == 503
        assert reindex_resp.json()["code"] == "ai_not_configured"

        assert client_a.post(f"/api/notes/{note_a_deleted.id}/reindex/").status_code == 404
        assert client_a.post(f"/api/notes/{note_b.id}/reindex/").status_code == 404


# ---------------------------------------------------------------------------
# 场景 2：Markdown 结构分块与原子保护
# ---------------------------------------------------------------------------


def test_chunker_section_path_and_code_math_atomicity():
    """验证标题层级面包屑、长 fenced code block 与 $$ 块级公式不被截断且不污染窗口重叠。"""
    long_code = "\n".join(
        [
            "```python",
            "# 代码内部注释不应该被识别为标题",
            "def gradient_descent(x, lr=0.01):",
        ]
        + [f"    step_{i} = x - lr * {i}  # padding line to exceed max_chars" for i in range(15)]
        + ["    return x", "```"]
    )
    long_math = "\n".join(
        [
            "$$",
            "\\begin{aligned}",
            "# 公式内注释字符",
            "\\theta_{t+1} &= \\theta_t - \\eta \\nabla_\\theta J(\\theta_t) \\\\",
        ]
        + [f"L_{i}(\\theta) &= \\sum_{{k=1}}^n (y_k - \\hat{{y}}_k)^2 + \\lambda_{i} \\\\" for i in range(10)]
        + ["\\end{aligned}", "$$"]
    )
    tilde_code = "~~~\n# tilde fence comment\necho 'ok'\n~~~"
    long_para = "。".join(
        [f"第{i}句说明梯度下降收敛性与步长选择的重要关系" for i in range(1, 20)]
    ) + "。"

    md = (
        "# 第一章 优化基础\n\n"
        "引言段落。\n\n"
        "## 1.1 梯度下降\n\n"
        f"{long_para}\n\n"
        "### 1.1.1 代码实现\n\n"
        f"{long_code}\n\n"
        f"{tilde_code}\n\n"
        "## 1.2 核心公式\n\n"
        "单行公式如下：\n\n"
        "$$E = mc^2$$\n\n"
        f"{long_math}\n"
    )

    chunks = chunk_markdown(md, title="优化笔记", max_chars=220, overlap_chars=50)
    assert len(chunks) >= 6
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))

    # 验证代码块完整保留在同一分块中，且内部 # 注释未进入任何 section_path
    code_chunks = [c for c in chunks if "def gradient_descent" in c.content]
    assert len(code_chunks) == 1
    assert code_chunks[0].content.startswith("```python")
    assert code_chunks[0].content.endswith("```")
    assert code_chunks[0].section_path == "第一章 优化基础 > 1.1 梯度下降 > 1.1.1 代码实现"
    assert all("代码内部注释" not in c.section_path for c in chunks)
    assert all("tilde fence" not in c.section_path for c in chunks)

    # 验证波浪线围栏同样完整
    tilde_chunks = [c for c in chunks if "echo 'ok'" in c.content]
    assert len(tilde_chunks) == 1
    assert tilde_chunks[0].content.startswith("~~~")
    assert tilde_chunks[0].content.endswith("~~~")

    # 验证多行块级公式完整保留在同一分块中，且章节栈正确回退到二级标题
    math_chunks = [c for c in chunks if "\\theta_{t+1}" in c.content]
    assert len(math_chunks) == 1
    assert math_chunks[0].content.startswith("$$")
    assert math_chunks[0].content.endswith("$$")
    assert math_chunks[0].section_path == "第一章 优化基础 > 1.2 核心公式"

    # 验证超长普通段落被切分且相邻块存在平滑窗口重叠
    para_chunks = [c for c in chunks if c.section_path == "第一章 优化基础 > 1.1 梯度下降"]
    assert len(para_chunks) >= 2
    assert any(
        para_chunks[i].content[-20:] in para_chunks[i + 1].content
        for i in range(len(para_chunks) - 1)
    )


def test_chunker_inline_closed_math_and_indented_fence_boundaries():
    """验证同行闭合 $$...$$ 带尾随文本、$$$$ 及 4 空格缩进围栏不会吞并后续章节。"""
    md_trailing_math = (
        "# Math Heading 1\n\n"
        "$$a+b$$ trailing comment\n\n"
        "# Heading 2\n"
        "Body after trailing math."
    )
    chunks_trailing = chunk_markdown(md_trailing_math)
    assert [c.section_path for c in chunks_trailing] == ["Math Heading 1", "Heading 2"]
    assert "$$a+b$$ trailing comment" in chunks_trailing[0].content
    assert "Body after trailing math." in chunks_trailing[1].content

    md_empty_math = (
        "# Empty Math Heading\n\n"
        "$$$$\n\n"
        "# Heading 2\n"
        "Body after empty math."
    )
    chunks_empty = chunk_markdown(md_empty_math)
    assert [c.section_path for c in chunks_empty] == ["Empty Math Heading", "Heading 2"]
    assert "Body after empty math." in chunks_empty[1].content

    md_indented_fence = (
        "# Indented Fence Heading\n\n"
        "Intro.\n\n"
        "    ```py\n"
        "    x = 1\n\n"
        "# Heading 2\n"
        "Body after indented fence."
    )
    chunks_indented = chunk_markdown(md_indented_fence)
    assert [c.section_path for c in chunks_indented] == [
        "Indented Fence Heading",
        "Heading 2",
    ]
    assert "Body after indented fence." in chunks_indented[1].content

    # 0~3 空格缩进的围栏仍遵循 CommonMark 正常保护内部 # 注释
    md_three_space_fence = (
        "# Three Space Fence\n\n"
        "   ```python\n"
        "# not a heading\n"
        "   ```\n\n"
        "# Heading 2\n"
        "Normal body."
    )
    chunks_three = chunk_markdown(md_three_space_fence)
    assert [c.section_path for c in chunks_three] == ["Three Space Fence", "Heading 2"]
    assert all("not a heading" not in c.section_path for c in chunks_three)


# ---------------------------------------------------------------------------
# 场景 3：BM25、ChromaDB owner_id 隔离、软删清理与 RRF 范围检索
# ---------------------------------------------------------------------------


def test_bm25_mixed_chinese_english_and_edge_cases():
    """验证中英文混合分词、空语料防除零、零分文档过滤与相关性排序。"""
    assert tokenize_mixed("") == []
    assert tokenize_mixed("   ...!!，。 ") == []
    tokens = tokenize_mixed("Django_5 梯度下降")
    assert "django_5" in tokens
    assert "梯" in tokens and "梯度" in tokens and "下降" in tokens

    # 空语料与无词元文档不报 ZeroDivisionError
    empty_idx = BM25Index([])
    assert empty_idx.search("梯度") == []
    punct_idx = BM25Index([BM25Document(note_id=1, chunk_index=0, text="...---")])
    assert punct_idx.search("梯度") == []

    docs = [
        BM25Document(note_id=1, chunk_index=0, text="Django DRF JWT 认证与分页机制详解"),
        BM25Document(note_id=2, chunk_index=0, text="梯度下降算法与学习率衰减推导"),
        BM25Document(note_id=3, chunk_index=0, text="完全无关的烹饪食谱红烧肉教程"),
    ]
    hits = BM25Index(docs).search("梯度下降 算法", top_k=5)
    assert [h.note_id for h in hits] == [2]
    assert hits[0].rank == 1
    assert hits[0].score > 0


@pytest.mark.django_db(transaction=True)
def test_chromadb_owner_isolation_and_delete_cleanup(monkeypatch, tmp_path):
    """验证 ChromaDB 按 owner_id 强隔离、软删清理向量、回收站恢复重嵌入与物理删清理。"""
    _install_fake_openai(monkeypatch)
    user_a, client_a = _create_authed_client("chroma_user_a")
    user_b, client_b = _create_authed_client("chroma_user_b")

    chroma_dir = str(tmp_path / "chroma")
    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=chroma_dir,
    ):
        resp_a = client_a.post(
            "/api/notes/",
            {"title": "A的量子笔记", "content": "量子纠缠与量子比特核心原理A"},
            format="json",
        )
        resp_b = client_b.post(
            "/api/notes/",
            {"title": "B的量子笔记", "content": "量子纠缠与量子比特核心原理B"},
            format="json",
        )
        assert resp_a.status_code == 201 and resp_b.status_code == 201
        note_a_id = resp_a.json()["id"]
        note_b_id = resp_b.json()["id"]

        assert Note.objects.get(pk=note_a_id).index_status == IndexStatus.COMPLETED
        assert Note.objects.get(pk=note_b_id).index_status == IndexStatus.COMPLETED

        # 直接查询 ChromaDB 验证 owner_id 隔离
        q_vec = _deterministic_embedding("量子纠缠")
        hits_a = vector_store.query_note_chunks(
            owner_id=user_a.id, query_embedding=q_vec, top_k=10
        )
        hits_b = vector_store.query_note_chunks(
            owner_id=user_b.id, query_embedding=q_vec, top_k=10
        )
        assert {h.note_id for h in hits_a} == {note_a_id}
        assert {h.note_id for h in hits_b} == {note_b_id}

        # 软删除用户 A 笔记后，ChromaDB 中对应向量被清理，且不影响用户 B
        del_resp = client_a.delete(f"/api/notes/{note_a_id}/")
        assert del_resp.status_code == 204
        hits_a_after_soft_del = vector_store.query_note_chunks(
            owner_id=user_a.id, query_embedding=q_vec, top_k=10
        )
        assert hits_a_after_soft_del == []
        assert {
            h.note_id
            for h in vector_store.query_note_chunks(
                owner_id=user_b.id, query_embedding=q_vec, top_k=10
            )
        } == {note_b_id}

        # 从回收站恢复后，自动重新触发向量索引
        restore_resp = client_a.post(f"/api/trash/{note_a_id}/restore/")
        assert restore_resp.status_code == 200
        hits_a_restored = vector_store.query_note_chunks(
            owner_id=user_a.id, query_embedding=q_vec, top_k=10
        )
        assert {h.note_id for h in hits_a_restored} == {note_a_id}

        # 再次软删并彻底物理删除，向量再次彻底清理
        assert client_a.delete(f"/api/notes/{note_a_id}/").status_code == 204
        assert client_a.delete(f"/api/trash/{note_a_id}/").status_code == 204
        assert (
            vector_store.query_note_chunks(
                owner_id=user_a.id, query_embedding=q_vec, top_k=10
            )
            == []
        )


@pytest.mark.django_db(transaction=True)
def test_rag_scope_filters_and_cross_user_400(monkeypatch, tmp_path):
    """验证分类（含子分类/环防护/unclassified）、标签范围过滤及他人外键返 400。"""
    _install_fake_openai(monkeypatch)
    user_a, client_a = _create_authed_client("scope_user_a")
    user_b, _ = _create_authed_client("scope_user_b")

    cat_parent = Category.objects.create(owner=user_a, name="深度学习")
    cat_child = Category.objects.create(owner=user_a, name="优化器", parent=cat_parent)
    # 人为构造脏环测试 BFS 防环不死循环
    cat_loop_1 = Category.objects.create(owner=user_a, name="环1")
    cat_loop_2 = Category.objects.create(owner=user_a, name="环2", parent=cat_loop_1)
    Category.objects.filter(pk=cat_loop_1.pk).update(parent=cat_loop_2)

    cat_other = Category.objects.create(owner=user_b, name="B分类")
    tag_a = Tag.objects.create(owner=user_a, name="核心")
    tag_b = Tag.objects.create(owner=user_b, name="B标签")

    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma"),
    ):
        n_parent = Note.objects.create(
            owner=user_a, title="父类笔记", content="神经网络基础概念", category=cat_parent
        )
        n_child = Note.objects.create(
            owner=user_a, title="子类笔记", content="Adam 优化器与动量方法", category=cat_child
        )
        n_child.tags.add(tag_a)
        n_unclassified = Note.objects.create(
            owner=user_a, title="未分类笔记", content="随机游走无分类记录", category=None
        )
        Note.objects.create(
            owner=user_a, title="环节点笔记", content="环结构数据测试", category=cat_loop_1
        )
        Note.objects.create(
            owner=user_b, title="他人笔记", content="Adam 优化器他人笔记", category=cat_other
        )

        # 1. include_children=false 仅命中父分类
        r1 = client_a.post(
            "/api/ai/ask/",
            {
                "question": "优化器与基础概念",
                "category": cat_parent.id,
                "include_children": False,
                "stream": False,
            },
            format="json",
        )
        assert r1.status_code == 200
        assert {c["note_id"] for c in r1.json()["trace"]["chunks"]} == {n_parent.id}

        # 2. include_children=true 含子分类
        r2 = client_a.post(
            "/api/ai/ask/",
            {
                "question": "Adam 优化器 神经网络",
                "category": cat_parent.id,
                "include_children": True,
                "stream": False,
            },
            format="json",
        )
        assert r2.status_code == 200
        assert {c["note_id"] for c in r2.json()["trace"]["chunks"]} == {n_parent.id, n_child.id}

        # 3. 脏环分类 include_children=true 不死循环
        r_loop = client_a.post(
            "/api/ai/ask/",
            {
                "question": "环结构数据",
                "category": cat_loop_1.id,
                "include_children": True,
                "stream": False,
            },
            format="json",
        )
        assert r_loop.status_code == 200

        # 4. unclassified / 0 / null 命中未分类笔记
        for unclass_val in ("unclassified", "0", "null", 0):
            r_un = client_a.post(
                "/api/ai/ask/",
                {
                    "question": "随机游走",
                    "category": unclass_val,
                    "stream": False,
                },
                format="json",
            )
            assert r_un.status_code == 200
            assert {c["note_id"] for c in r_un.json()["trace"]["chunks"]} == {
                n_unclassified.id
            }

        # 5. tags 过滤
        r_tag = client_a.post(
            "/api/ai/ask/",
            {
                "question": "Adam 优化器",
                "tags": [tag_a.id],
                "stream": False,
            },
            format="json",
        )
        assert r_tag.status_code == 200
        assert {c["note_id"] for c in r_tag.json()["trace"]["chunks"]} == {n_child.id}

        # 6. 他人/不存在分类或标签统一返 400
        assert (
            client_a.post(
                "/api/ai/ask/",
                {"question": "test", "category": cat_other.id, "stream": False},
                format="json",
            ).status_code
            == 400
        )
        assert (
            client_a.post(
                "/api/ai/ask/",
                {"question": "test", "category": 999999, "stream": False},
                format="json",
            ).status_code
            == 400
        )
        assert (
            client_a.post(
                "/api/ai/ask/",
                {"question": "test", "tags": [tag_a.id, tag_b.id], "stream": False},
                format="json",
            ).status_code
            == 400
        )
        assert (
            client_a.post(
                "/api/ai/ask/",
                {"question": "test", "tags": [888888], "stream": False},
                format="json",
            ).status_code
            == 400
        )
        assert (
            client_a.post(
                "/api/ai/ask/",
                {"question": "test", "category": "invalid_cat", "stream": False},
                format="json",
            ).status_code
            == 400
        )


@pytest.mark.django_db(transaction=True)
def test_hybrid_rrf_k60_fusion_ranking(monkeypatch, tmp_path):
    """验证 RRF(k=60) 双路与单路命中融合公式及 citation_index 递增。"""
    _install_fake_openai(monkeypatch)
    user, client = _create_authed_client("rrf_user")

    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma"),
    ):
        n1 = Note.objects.create(
            owner=user,
            title="双路强命中笔记",
            content="梯度下降 梯度下降 深度学习参数更新公式",
        )
        n2 = Note.objects.create(
            owner=user,
            title="次相关笔记",
            content="反向传播算法链式法则介绍",
        )

        resp = client.post(
            "/api/ai/ask/",
            {"question": "梯度下降", "top_k": 5, "stream": False},
            format="json",
        )
        assert resp.status_code == 200
        chunks = resp.json()["trace"]["chunks"]
        assert len(chunks) >= 2
        assert [c["citation_index"] for c in chunks] == list(range(1, len(chunks) + 1))

        first = chunks[0]
        assert first["note_id"] == n1.id
        expected_rrf = (
            (1.0 / (60 + first["vector_rank"]) if first["vector_rank"] is not None else 0.0)
            + (1.0 / (60 + first["bm25_rank"]) if first["bm25_rank"] is not None else 0.0)
        )
        assert first["rrf_score"] == pytest.approx(round(expected_rrf, 6), rel=1e-6)
        assert {c["note_id"] for c in chunks} == {n1.id, n2.id}


# ---------------------------------------------------------------------------
# 场景 4：SSE 流式问答、非流式问答、历史截断、日志与反馈边界
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_ask_stream_sse_events_and_log_persistence(monkeypatch, tmp_path):
    """验证 SSE stream=true 输出 trace -> delta -> done 事件格式与 AIQueryLog 落库。"""
    _install_fake_openai(monkeypatch)
    user, client = _create_authed_client("sse_user")

    with override_settings(
        LLM_API_KEY="sk-test",
        LLM_MODEL="gpt-4o-mini",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma"),
    ):
        note = Note.objects.create(
            owner=user,
            title="RAG 架构指南",
            content="# 检索阶段\n采用向量检索与 BM25 混合融合。",
        )

        resp = client.post(
            "/api/ai/ask/",
            {"question": "检索阶段如何融合？", "stream": True},
            format="json",
        )
        assert resp.status_code == 200
        assert "text/event-stream" in resp["Content-Type"]
        assert resp["Cache-Control"] == "no-store"

        events = _parse_sse_events(b"".join(resp.streaming_content))
        assert events[0][0] == "trace"
        assert events[-1][0] == "done"
        deltas = [ev for ev in events if ev[0] == "delta"]
        assert [d[1]["content"] for d in deltas] == ["根据您的笔记，", "核心结论如下 [1]。"]

        trace_payload = events[0][1]
        assert isinstance(trace_payload["retrieval_ms"], int)
        assert trace_payload["chunks"][0]["citation_index"] == 1
        assert trace_payload["chunks"][0]["note_id"] == note.id
        assert trace_payload["chunks"][0]["section_path"] == "检索阶段"

        done_payload = events[-1][1]
        assert done_payload["answer"] == "根据您的笔记，核心结论如下 [1]。"
        assert done_payload["citations"][0]["index"] == 1
        assert done_payload["citations"][0]["note_id"] == note.id
        assert done_payload["model_name"] == "gpt-4o-mini"

        log = AIQueryLog.objects.get(pk=done_payload["log_id"], owner=user)
        assert log.question == "检索阶段如何融合？"
        assert log.answer == "根据您的笔记，核心结论如下 [1]。"
        assert log.feedback == 0
        assert len(log.citations) == 1
        assert len(log.retrieved_chunks) == 1


@pytest.mark.django_db(transaction=True)
def test_ask_non_stream_history_truncation_and_validation(monkeypatch, tmp_path):
    """验证非流式 JSON、12 轮 history 截断为最近 10 轮及参数校验 400。"""
    recorder = _install_fake_openai(monkeypatch)
    user, client = _create_authed_client("hist_user")

    history_12_turns = []
    for turn in range(1, 13):
        history_12_turns.append({"role": "user", "content": f"问题第{turn}轮"})
        history_12_turns.append({"role": "assistant", "content": f"回答第{turn}轮"})

    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma"),
    ):
        Note.objects.create(owner=user, title="测试笔记", content="知识库内容测试")

        resp = client.post(
            "/api/ai/ask/",
            {
                "question": "总结最近讨论",
                "history": history_12_turns,
                "stream": False,
            },
            format="json",
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["answer"] == recorder.non_stream_answer
        assert body["log_id"] > 0
        assert "trace" in body

        sent_messages = recorder.chat_calls[-1]["messages"]
        # 1 system + 20 history (10 turns) + 1 current user = 22
        assert len(sent_messages) == 22
        assert sent_messages[1]["content"] == "问题第3轮"
        assert sent_messages[-2]["content"] == "回答第12轮"

        # 参数边界校验
        invalid_payloads = [
            {"question": ""},
            {"question": "   "},
            {"question": "x" * 2001},
            {"question": "ok", "history": [{"role": "system", "content": "hack"}]},
            {"question": "ok", "history": [{"role": "user", "content": "   "}]},
            {"question": "ok", "top_k": 0},
            {"question": "ok", "top_k": 21},
            {"question": "ok", "top_k": True},
            {"question": "ok", "tags": [True]},
            {"question": "ok", "tags": [0]},
            {"question": "ok", "tags": ["١"]},
            {"question": "ok", "top_k": "١"},
        ]
        for bad in invalid_payloads:
            bad_resp = client.post("/api/ai/ask/", bad, format="json")
            assert bad_resp.status_code == 400, f"预期 400，实际 {bad_resp.status_code}: {bad}"


@pytest.mark.django_db(transaction=True)
def test_ask_upstream_error_sse_and_non_stream(monkeypatch, tmp_path):
    """上游 OpenAI 异常时，流式返回 event: error，非流式返回 502 ai_upstream_error。"""
    recorder = _install_fake_openai(monkeypatch)
    user, client = _create_authed_client("err_user")

    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma"),
    ):
        Note.objects.create(owner=user, title="故障测试", content="测试内容")

        # 1. 流式中断发 error 事件且不落库残缺日志
        recorder.fail_mid_stream = True
        resp_stream = client.post(
            "/api/ai/ask/",
            {"question": "测试流式中断", "stream": True},
            format="json",
        )
        assert resp_stream.status_code == 200
        events = _parse_sse_events(b"".join(resp_stream.streaming_content))
        assert events[-1][0] == "error"
        assert events[-1][1]["code"] == "ai_upstream_error"
        assert AIQueryLog.objects.filter(owner=user).count() == 0

        # 2. 非流式 Chat 异常返 502
        recorder.fail_mid_stream = False
        recorder.fail_chat = True
        resp_sync = client.post(
            "/api/ai/ask/",
            {"question": "测试非流式异常", "stream": False},
            format="json",
        )
        assert resp_sync.status_code == 502
        assert resp_sync.json()["code"] == "ai_upstream_error"


@pytest.mark.django_db
def test_ai_logs_pagination_and_feedback_boundaries():
    """验证 /api/ai/logs/ 隔离分页排序，以及 feedback 的 200/400/404 边界。"""
    user_a, client_a = _create_authed_client("log_user_a")
    user_b, _ = _create_authed_client("log_user_b")

    logs_a = [
        AIQueryLog.objects.create(owner=user_a, question=f"问题{i}", answer=f"答{i}")
        for i in range(1, 5)
    ]
    log_b = AIQueryLog.objects.create(owner=user_b, question="他人问题", answer="他人答")

    list_resp = client_a.get("/api/ai/logs/?page=1&page_size=2")
    assert list_resp.status_code == 200
    list_body = list_resp.json()
    assert list_body["count"] == 4
    assert [item["id"] for item in list_body["results"]] == [logs_a[3].id, logs_a[2].id]

    target_log = logs_a[0]
    for valid_fb in (1, -1, 0, "1", "-1", "0"):
        fb_resp = client_a.post(
            f"/api/ai/logs/{target_log.id}/feedback/",
            {"feedback": valid_fb},
            format="json",
        )
        assert fb_resp.status_code == 200
        assert fb_resp.json() == {"id": target_log.id, "feedback": int(valid_fb)}

    # 非法值返 400（含 bool True/False 与非 ASCII 数字）
    for invalid_fb in (2, -2, True, False, "good", None, "١", "-١"):
        bad_fb = client_a.post(
            f"/api/ai/logs/{target_log.id}/feedback/",
            {"feedback": invalid_fb},
            format="json",
        )
        assert bad_fb.status_code == 400

    # 他人日志、不存在及非法/超 64 位整数 pk 全返 404
    assert (
        client_a.post(
            f"/api/ai/logs/{log_b.id}/feedback/", {"feedback": 1}, format="json"
        ).status_code
        == 404
    )
    for bad_pk in (
        "0",
        "-1",
        "abc",
        "99999999999999999999",
        "9" * 5000,
        "99999999",
    ):
        assert (
            client_a.post(
                f"/api/ai/logs/{bad_pk}/feedback/", {"feedback": 1}, format="json"
            ).status_code
            == 404
        )


# ---------------------------------------------------------------------------
# 场景 5：重建索引状态转换、乐观锁保护、pk 边界与 OpenAPI Schema 零警告
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_reindex_transitions_and_optimistic_lock_preserved(monkeypatch, tmp_path):
    """验证 reindex 成功/失败状态机、updated_at 微秒级不变（不破坏乐观锁）与收藏不重索引。"""
    recorder = _install_fake_openai(monkeypatch)
    _user, client = _create_authed_client("reindex_user")

    with override_settings(
        LLM_API_KEY="sk-test",
        AI_INDEX_SYNC=True,
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma"),
    ):
        create_resp = client.post(
            "/api/notes/",
            {"title": "乐观锁笔记", "content": "初始内容"},
            format="json",
        )
        assert create_resp.status_code == 201
        note_id = create_resp.json()["id"]
        original_updated_at = create_resp.json()["updated_at"]
        calls_after_create = len(recorder.embed_calls)

        # 切换收藏不得触发重新嵌入，也不得损坏 index_status
        fav_resp = client.post(f"/api/notes/{note_id}/favorite/", {}, format="json")
        assert fav_resp.status_code == 200
        assert len(recorder.embed_calls) == calls_after_create

        # 模拟失败 -> reindex 标记 failed 并记录 index_error，且 updated_at 不变
        note_before = Note.objects.get(pk=note_id)
        updated_at_before = note_before.updated_at

        recorder.fail_embed = True
        fail_resp = client.post(f"/api/notes/{note_id}/reindex/")
        assert fail_resp.status_code == 200
        assert fail_resp.json()["index_status"] == IndexStatus.FAILED
        assert "模拟 Embedding 上游超时" in fail_resp.json()["index_error"]

        note_after_fail = Note.objects.get(pk=note_id)
        assert note_after_fail.updated_at == updated_at_before

        # 恢复正常 -> reindex 标记 completed 且清空 index_error，updated_at 仍严格不变
        recorder.fail_embed = False
        ok_resp = client.post(f"/api/notes/{note_id}/reindex/")
        assert ok_resp.status_code == 200
        assert ok_resp.json() == {
            "note_id": note_id,
            "index_status": IndexStatus.COMPLETED,
            "index_error": "",
        }
        note_after_ok = Note.objects.get(pk=note_id)
        assert note_after_ok.updated_at == updated_at_before

        # 验证使用原始 expected_updated_at（或 favorite 前的 updated_at）更新，若未改收藏则不触发 409
        # （favorite 会更新 updated_at，此处用 fav_resp 后立即取到的 updated_at 同样保持不变）
        current_updated_at = client.get(f"/api/notes/{note_id}/").json()["updated_at"]
        # 再做一次 reindex，确认 reindex 前后 current_updated_at 仍可通过乐观锁 PATCH
        assert client.post(f"/api/notes/{note_id}/reindex/").status_code == 200
        patch_resp = client.patch(
            f"/api/notes/{note_id}/",
            {"title": "乐观锁通过", "expected_updated_at": current_updated_at},
            format="json",
        )
        assert patch_resp.status_code == 200
        assert original_updated_at  # 已验证创建响应含 updated_at


@pytest.mark.django_db(transaction=True)
def test_reindex_async_returns_202_and_dispatches(monkeypatch):
    """AI_INDEX_SYNC=False 时 reindex 应重置为 pending、提交异步调度并返回 202。"""
    dispatched: list[int] = []
    monkeypatch.setattr(
        "apps.ai.views.dispatch_note_index",
        lambda nid: dispatched.append(nid),
    )
    user, client = _create_authed_client("async_reindex_user")
    note = Note.objects.create(owner=user, title="异步笔记", content="正文")
    Note.objects.filter(pk=note.pk).update(
        index_status=IndexStatus.FAILED, index_error="old err"
    )

    with override_settings(LLM_API_KEY="sk-test", AI_INDEX_SYNC=False):
        resp = client.post(f"/api/notes/{note.id}/reindex/")
        assert resp.status_code == 202
        assert resp.json() == {
            "note_id": note.id,
            "index_status": IndexStatus.PENDING,
            "index_error": "",
        }

    assert dispatched == [note.id]
    note.refresh_from_db()
    assert note.index_status == IndexStatus.PENDING
    assert note.index_error == ""


@pytest.mark.django_db
def test_reindex_isolation_and_int64_pk_boundaries():
    """他人笔记、软删除笔记及非正整数/超 64 位整数 pk 调 reindex 统一返 404。"""
    user_a, client_a = _create_authed_client("pk_user_a")
    user_b, _ = _create_authed_client("pk_user_b")

    note_b = Note.objects.create(owner=user_b, title="他人", content="c")
    note_del = Note.objects.create(
        owner=user_a, title="软删", content="c", is_deleted=True
    )

    with override_settings(LLM_API_KEY="sk-test"):
        assert client_a.post(f"/api/notes/{note_b.id}/reindex/").status_code == 404
        assert client_a.post(f"/api/notes/{note_del.id}/reindex/").status_code == 404
        for bad_pk in (
            "0",
            "-1",
            "abc",
            "99999999999999999999",
            "9" * 5000,
            "99999999",
        ):
            assert client_a.post(f"/api/notes/{bad_pk}/reindex/").status_code == 404


@pytest.mark.django_db
def test_openapi_schema_includes_ai_without_warnings(caplog):
    """OpenAPI Schema 应零警告包含全部 5 个 AI 接口路径及 integer 类型 {id} 参数。"""
    client = APIClient()
    with caplog.at_level(logging.WARNING, logger="drf_spectacular"):
        resp = client.get("/api/schema/?format=json")
    assert resp.status_code == 200
    assert caplog.records == [], [r.getMessage() for r in caplog.records]

    schema = SchemaGenerator().get_schema(request=None, public=True)
    paths = schema["paths"]

    expected_methods = {
        "/api/ai/status/": {"get"},
        "/api/ai/ask/": {"post"},
        "/api/ai/logs/": {"get"},
        "/api/ai/logs/{id}/feedback/": {"post"},
        "/api/notes/{id}/reindex/": {"post"},
    }
    for path_key, methods in expected_methods.items():
        assert path_key in paths, f"缺少 OpenAPI 路径: {path_key}"
        assert set(paths[path_key].keys()) & methods == methods

    for path_key, method in (
        ("/api/ai/logs/{id}/feedback/", "post"),
        ("/api/notes/{id}/reindex/", "post"),
    ):
        params = paths[path_key][method].get("parameters", [])
        id_param = next(p for p in params if p["name"] == "id")
        assert id_param["schema"]["type"] == "integer"


@pytest.mark.django_db
def test_ask_accepts_text_event_stream_header_without_406(tmp_path, monkeypatch):
    """请求携带 Accept: text/event-stream 时不得因 DRF 内容协商返回 406。"""
    _install_fake_openai(monkeypatch)
    _, client = _create_authed_client("sse_accept_user")

    with override_settings(
        LLM_API_KEY="",
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_sse_accept"),
    ):
        resp_503 = client.post(
            "/api/ai/ask/",
            {"question": "未配置测试", "stream": True},
            format="json",
            HTTP_ACCEPT="text/event-stream",
        )
        assert resp_503.status_code == 503
        assert json.loads(resp_503.content.decode("utf-8"))["code"] == "ai_not_configured"

    with override_settings(
        LLM_API_KEY="sk-test",
        CHROMA_PERSIST_DIR=str(tmp_path / "chroma_sse_accept"),
    ):
        resp_ok = client.post(
            "/api/ai/ask/",
            {"question": "流式测试", "stream": True},
            format="json",
            HTTP_ACCEPT="text/event-stream",
        )
        assert resp_ok.status_code == 200
        assert resp_ok["Content-Type"].startswith("text/event-stream")
        body_text = b"".join(resp_ok.streaming_content).decode("utf-8")
        assert "event: trace" in body_text
        assert "event: done" in body_text

