"""M10 用户级 AI API 密钥加密、动态解析、多用户隔离、API 与全链路自动化测试。"""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from drf_spectacular.generators import SchemaGenerator
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.crypto import decrypt_secret, encrypt_secret, mask_secret
from apps.accounts.models import UserProfile, get_or_create_profile
from apps.ai.services import vector_store
from apps.ai.services.client import (
    AIUpstreamError,
    create_chat_completion,
    create_vision_completion,
    embed_texts,
    get_ai_settings,
    is_ai_configured,
    stream_chat_completion,
)
from apps.ai.signals import wait_for_index_tasks
from apps.notes.models import IndexStatus, Note
from tests.test_ai_rag import _deterministic_embedding, _parse_sse_events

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


def _make_png_bytes(width: int = 120, height: int = 80) -> bytes:
    """生成最小合法 PNG 字节流用于拍照识图与重识链路测试。"""
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _RecordingFakeOpenAI:
    """记录 OpenAI(...) 构造参数与调用明细的可配置替身客户端。"""

    def __init__(self) -> None:
        self.init_calls: list[dict] = []
        self.embed_calls: list[dict] = []
        self.chat_calls: list[dict] = []
        self.fail_chat_exc: Exception | None = None
        self.empty_choices: bool = False
        self.chat_reply: str = '{"tags": ["知识管理", "工程实践", "自动化"]}'
        self.vision_reply: str = "# 视觉识图内容\n\n公式结果：$E = mc^2$。"
        self.rag_reply: str = "根据个人笔记检索结果回答如下 [1]。"
        self.stream_deltas: list[str] = ["根据您的笔记，", "总结完毕 [1]。"]

    def install(self, monkeypatch) -> _RecordingFakeOpenAI:
        recorder = self

        def _factory(**kwargs):
            recorder.init_calls.append(dict(kwargs))
            return recorder._build_client(kwargs)

        monkeypatch.setattr("apps.ai.services.client.OpenAI", _factory)
        return self

    def _build_client(self, init_kwargs: dict):
        recorder = self

        class _Embeddings:
            def create(self, *, model: str, input, **kwargs):
                inputs = list(input) if isinstance(input, (list, tuple)) else [input]
                recorder.embed_calls.append(
                    {
                        "api_key": init_kwargs.get("api_key"),
                        "base_url": init_kwargs.get("base_url"),
                        "model": model,
                        "inputs": inputs,
                    }
                )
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
                        "api_key": init_kwargs.get("api_key"),
                        "base_url": init_kwargs.get("base_url"),
                        "model": model,
                        "messages": msg_list,
                        "stream": stream,
                        "max_tokens": kwargs.get("max_tokens"),
                    }
                )
                if recorder.fail_chat_exc is not None:
                    raise recorder.fail_chat_exc

                if recorder.empty_choices:
                    return SimpleNamespace(model=model, choices=[])

                if stream:

                    def _gen():
                        for piece in recorder.stream_deltas:
                            yield SimpleNamespace(
                                choices=[
                                    SimpleNamespace(delta=SimpleNamespace(content=piece))
                                ]
                            )

                    return _gen()

                is_vision = any(
                    isinstance(m.get("content"), list)
                    for m in msg_list
                    if isinstance(m, dict)
                )
                is_rag = any(
                    isinstance(m.get("content"), str) and "【参考笔记片段】" in m["content"]
                    for m in msg_list
                    if isinstance(m, dict)
                )
                if is_vision:
                    content = recorder.vision_reply
                elif is_rag:
                    content = recorder.rag_reply
                else:
                    content = recorder.chat_reply

                return SimpleNamespace(
                    model=model,
                    choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                )

        return SimpleNamespace(
            embeddings=_Embeddings(),
            chat=SimpleNamespace(completions=_ChatCompletions()),
        )


def test_crypto_roundtrip_empty_tamper_and_mask():
    """验证加解密往返、空串/非字符串边界、防篡改与跨密钥隔离及脱敏格式。"""
    assert encrypt_secret("") == ""
    assert encrypt_secret("   \t\n ") == ""
    assert decrypt_secret("") == ""
    assert decrypt_secret("   ") == ""

    with pytest.raises(ValueError):
        encrypt_secret(12345)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        decrypt_secret(None)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        mask_secret(123)  # type: ignore[arg-type]
    assert mask_secret(None) == ""

    for plain in ("sk-user-secret-123456", "sk-中文密钥-αβγ-9876", "x"):
        tok1 = encrypt_secret(f"  {plain}  ")
        tok2 = encrypt_secret(plain)
        assert tok1.startswith("enc:v1:")
        assert tok2.startswith("enc:v1:")
        assert tok1 != tok2
        assert decrypt_secret(tok1) == plain
        assert decrypt_secret(tok2) == plain

    token = encrypt_secret("sk-tamper-check-9999")
    # 篡改最后一个字符（MAC 部分）
    tampered_char = "A" if token[-1] != "A" else "B"
    with pytest.raises(ValueError):
        decrypt_secret(token[:-1] + tampered_char)
    # 截断与非法格式
    with pytest.raises(ValueError):
        decrypt_secret("plain-not-encrypted")
    with pytest.raises(ValueError):
        decrypt_secret("enc:v1:")
    with pytest.raises(ValueError):
        decrypt_secret("enc:v1:not!valid!b64")
    with pytest.raises(ValueError):
        decrypt_secret(token[:20])

    # 跨 SECRET_KEY 无法解密
    with (
        override_settings(SECRET_KEY="another-secret-key-for-isolation"),
        pytest.raises(ValueError),
    ):
        decrypt_secret(token)

    # 脱敏规则
    assert mask_secret("") == ""
    assert mask_secret("   ") == ""
    assert mask_secret("a") == "****a"
    assert mask_secret("1234567") == "****7"
    assert mask_secret("12345678") == "123****5678"
    assert mask_secret("sk-abcdef1234") == "sk-****1234"


@pytest.mark.django_db
def test_corrupted_encrypted_key_falls_back_safely(caplog):
    """数据库中密文损坏时，配置解析与 GET /api/ai/config/ 均应安全降级不崩溃。"""
    user, client = _create_authed_client("corrupt_key_user")
    profile = get_or_create_profile(user)
    profile.llm_api_key_encrypted = "enc:v1:corrupted-invalid-payload"
    profile.llm_base_url = "https://api.deepseek.com/v1"
    profile.save(update_fields=["llm_api_key_encrypted", "llm_base_url", "updated_at"])

    with override_settings(LLM_API_KEY=""):
        with caplog.at_level(logging.WARNING):
            cfg = get_ai_settings(user=user)
        assert cfg.api_key == ""
        assert cfg.source == "none"
        assert cfg.has_user_api_key is False
        assert is_ai_configured(user=user) is False
        assert "无法解密" in caplog.text

        resp = client.get("/api/ai/config/")
        assert resp.status_code == 200
        body = resp.json()
        assert body["has_user_api_key"] is False
        assert body["api_key_masked"] == ""
        assert body["effective_configured"] is False
        assert body["source"] == "none"
        assert body["base_url"] == "https://api.deepseek.com/v1"


@pytest.mark.django_db
def test_ai_config_endpoints_require_auth_and_health_isolated():
    """未登录访问 AI 配置/测试/状态接口均拦截 401；/api/health/ 不受个人 Key 影响。"""
    anon = APIClient()
    assert anon.get("/api/ai/config/").status_code == 401
    assert anon.put("/api/ai/config/", {"api_key": "sk-123"}, format="json").status_code == 401
    assert anon.post("/api/ai/config/test/", {}, format="json").status_code == 401
    assert anon.get("/api/ai/status/").status_code == 401

    _, authed = _create_authed_client("health_iso_user")
    with override_settings(LLM_API_KEY=""):
        put_resp = authed.put(
            "/api/ai/config/",
            {"api_key": "sk-personal-health-1234"},
            format="json",
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["effective_configured"] is True

        health_resp = anon.get("/api/health/")
        assert health_resp.status_code == 200
        assert health_resp.json()["ai_configured"] is False

    with override_settings(LLM_API_KEY="sk-server-env-key"):
        health_srv = anon.get("/api/health/")
        assert health_srv.status_code == 200
        assert health_srv.json()["ai_configured"] is True


@pytest.mark.django_db
def test_multi_user_isolation_config_and_status():
    """用户 A 配置个人密钥与模型后仅对 A 生效，响应绝不含明文/密文，用户 B 保持隔离。"""
    user_a, client_a = _create_authed_client("iso_user_a")
    _, client_b = _create_authed_client("iso_user_b")

    raw_key = "sk-userA-secret-9999"
    with override_settings(LLM_API_KEY="", LLM_BASE_URL="", LLM_MODEL=""):
        put_resp = client_a.put(
            "/api/ai/config/",
            {
                "api_key": raw_key,
                "base_url": "https://api.deepseek.com/v1",
                "llm_model": "deepseek-chat",
                "embedding_model": "bge-m3",
                "vision_model": "gpt-4o",
            },
            format="json",
        )
        assert put_resp.status_code == 200
        cfg_a = put_resp.json()
        assert cfg_a == {
            "has_user_api_key": True,
            "api_key_masked": "sk-****9999",
            "base_url": "https://api.deepseek.com/v1",
            "llm_model": "deepseek-chat",
            "embedding_model": "bge-m3",
            "vision_model": "gpt-4o",
            "server_configured": False,
            "effective_configured": True,
            "source": "user",
            "effective_llm_model": "deepseek-chat",
            "effective_embedding_model": "bge-m3",
            "effective_vision_model": "gpt-4o",
        }
        assert raw_key not in json.dumps(cfg_a, ensure_ascii=False)
        assert "enc:v1:" not in json.dumps(cfg_a, ensure_ascii=False)

        profile_a = UserProfile.objects.get(user=user_a)
        assert profile_a.llm_api_key_encrypted.startswith("enc:v1:")
        assert raw_key not in profile_a.llm_api_key_encrypted

        status_a = client_a.get("/api/ai/status/")
        assert status_a.status_code == 200
        st_a_data = status_a.json()
        assert st_a_data["configured"] is True
        assert st_a_data["source"] == "user"
        assert st_a_data["has_user_api_key"] is True
        assert st_a_data["llm_model"] == "deepseek-chat"
        assert st_a_data["embedding_model"] == "bge-m3"
        assert st_a_data["base_url_configured"] is True

        # 用户 B 仍为未配置降级状态
        cfg_b = client_b.get("/api/ai/config/").json()
        assert cfg_b["has_user_api_key"] is False
        assert cfg_b["api_key_masked"] == ""
        assert cfg_b["effective_configured"] is False
        assert cfg_b["source"] == "none"

        status_b = client_b.get("/api/ai/status/").json()
        assert status_b["configured"] is False
        assert status_b["source"] == "none"
        assert status_b["has_user_api_key"] is False


@pytest.mark.django_db
def test_user_key_never_leaks_to_server_base_url(monkeypatch):
    """用户配置个人 Key 且未填 base_url 时，严禁回落或泄露给服务端全局 LLM_BASE_URL。"""
    recorder = _RecordingFakeOpenAI().install(monkeypatch)
    user_a, client_a = _create_authed_client("noleak_user_a")
    user_b, _ = _create_authed_client("noleak_user_b")

    with override_settings(
        LLM_API_KEY="sk-server-global-key",
        LLM_BASE_URL="https://server-proxy.invalid/v1",
        LLM_MODEL="srv-llm",
        EMBEDDING_MODEL="srv-emb",
        VISION_MODEL="srv-vis",
    ):
        resp = client_a.put(
            "/api/ai/config/",
            {"api_key": "sk-personal-openai-7777", "base_url": "", "llm_model": ""},
            format="json",
        )
        assert resp.status_code == 200

        cfg_a = get_ai_settings(user=user_a)
        assert cfg_a.source == "user"
        assert cfg_a.has_user_api_key is True
        assert cfg_a.api_key == "sk-personal-openai-7777"
        assert cfg_a.base_url is None
        assert cfg_a.effective_llm_model == "gpt-4o-mini"
        assert cfg_a.effective_embedding_model == "text-embedding-3-small"
        assert cfg_a.effective_vision_model == "gpt-4o-mini"

        create_chat_completion([{"role": "user", "content": "hello"}], user=user_a)
        assert len(recorder.init_calls) == 1
        assert recorder.init_calls[0]["api_key"] == "sk-personal-openai-7777"
        assert recorder.init_calls[0]["base_url"] is None

        cfg_b = get_ai_settings(user=user_b)
        assert cfg_b.source == "server"
        assert cfg_b.has_user_api_key is False
        assert cfg_b.api_key == "sk-server-global-key"
        assert cfg_b.base_url == "https://server-proxy.invalid/v1"
        assert cfg_b.effective_llm_model == "srv-llm"


@pytest.mark.django_db
def test_put_config_keep_clear_and_base_url_validation():
    """验证 PUT 保留原密钥、空白保留、clear_api_key 优先清空及 base_url 合法性校验。"""
    _, client = _create_authed_client("put_rules_user")

    with override_settings(LLM_API_KEY=""):
        # 1. 初次写入
        r1 = client.put(
            "/api/ai/config/",
            {
                "api_key": "sk-keep-original-1234",
                "base_url": "https://api.openai.com/v1",
            },
            format="json",
        )
        assert r1.status_code == 200
        assert r1.json()["api_key_masked"] == "sk-****1234"

        # 2. 不传 api_key，保留原密钥
        r2 = client.put(
            "/api/ai/config/",
            {"llm_model": "gpt-4.1"},
            format="json",
        )
        assert r2.status_code == 200
        assert r2.json()["has_user_api_key"] is True
        assert r2.json()["api_key_masked"] == "sk-****1234"
        assert r2.json()["base_url"] == "https://api.openai.com/v1"
        assert r2.json()["llm_model"] == "gpt-4.1"

        # 3. 传入纯空白 api_key，仍保留原密钥
        r3 = client.put(
            "/api/ai/config/",
            {"api_key": "   \t  "},
            format="json",
        )
        assert r3.status_code == 200
        assert r3.json()["has_user_api_key"] is True
        assert r3.json()["api_key_masked"] == "sk-****1234"

        # 4. 非法 base_url 一律 400
        for bad_url in (
            "ftp://example.com/v1",
            "javascript:alert(1)",
            "http://",
            "https://:8080/v1",
            "https://bad url.com/v1",
            "api.openai.com/v1",
        ):
            bad_resp = client.put(
                "/api/ai/config/",
                {"base_url": bad_url},
                format="json",
            )
            assert bad_resp.status_code == 400, f"预期 400: {bad_url}"

        # 5. 合法 http/https 与空串允许
        for ok_url in ("http://localhost:11434/v1", "https://api.deepseek.com/v1", ""):
            ok_resp = client.put(
                "/api/ai/config/",
                {"base_url": ok_url},
                format="json",
            )
            assert ok_resp.status_code == 200
            assert ok_resp.json()["base_url"] == ok_url

        # 6. clear_api_key=True 优先清空（即使同请求也带 api_key）
        r_clear = client.put(
            "/api/ai/config/",
            {"api_key": "sk-should-not-overwrite", "clear_api_key": True},
            format="json",
        )
        assert r_clear.status_code == 200
        assert r_clear.json()["has_user_api_key"] is False
        assert r_clear.json()["api_key_masked"] == ""
        assert r_clear.json()["effective_configured"] is False
        assert r_clear.json()["source"] == "none"

    # 若服务端有配置，清空个人 Key 后应立即回落 source="server"
    client.put("/api/ai/config/", {"api_key": "sk-user-temp-1111"}, format="json")
    with override_settings(LLM_API_KEY="sk-srv-fallback"):
        r_fb = client.put(
            "/api/ai/config/",
            {"clear_api_key": True},
            format="json",
        )
        assert r_fb.status_code == 200
        assert r_fb.json()["has_user_api_key"] is False
        assert r_fb.json()["server_configured"] is True
        assert r_fb.json()["effective_configured"] is True
        assert r_fb.json()["source"] == "server"


@pytest.mark.django_db
def test_config_test_probe_temp_saved_missing_and_secret_redaction(monkeypatch, caplog):
    """验证连通性探针的无 Key 提示、URL 校验、临时不落库、复用已存、clear 标志与严格脱敏。"""
    recorder = _RecordingFakeOpenAI().install(monkeypatch)
    user, client = _create_authed_client("probe_test_user")

    with override_settings(LLM_API_KEY="", LLM_BASE_URL="https://srv.invalid/v1"):
        # 1. 无 Key 提示
        r_missing = client.post("/api/ai/config/test/", {}, format="json")
        assert r_missing.status_code == 200
        assert r_missing.json() == {
            "ok": False,
            "model": "",
            "latency_ms": 0,
            "detail": "请先输入或配置有效的 API Key",
        }
        assert recorder.init_calls == []

        # 2. 非法 base_url 拦截 400
        r_bad_url = client.post(
            "/api/ai/config/test/",
            {"api_key": "sk-temp-1234", "base_url": "javascript:alert(1)"},
            format="json",
        )
        assert r_bad_url.status_code == 400

        # 3. 临时参数测试成功且不落库（也不泄露到服务端 base_url）
        r_temp = client.post(
            "/api/ai/config/test/",
            {
                "api_key": "sk-temp-only-5678",
                "base_url": "",
                "llm_model": "deepseek-chat",
            },
            format="json",
        )
        assert r_temp.status_code == 200
        body_temp = r_temp.json()
        assert body_temp["ok"] is True
        assert body_temp["model"] == "deepseek-chat"
        assert body_temp["latency_ms"] >= 0
        assert "成功" in body_temp["detail"]
        assert recorder.init_calls[-1]["api_key"] == "sk-temp-only-5678"
        assert recorder.init_calls[-1]["base_url"] is None
        assert recorder.chat_calls[-1]["max_tokens"] == 8
        profile = get_or_create_profile(user)
        assert profile.llm_api_key_encrypted == ""

        # 4. 保存个人 Key 后不传 api_key 复用已存
        client.put(
            "/api/ai/config/",
            {
                "api_key": "sk-saved-key-4321",
                "base_url": "https://api.deepseek.com/v1",
                "llm_model": "deepseek-chat",
            },
            format="json",
        )
        r_saved = client.post("/api/ai/config/test/", {}, format="json")
        assert r_saved.status_code == 200
        assert r_saved.json()["ok"] is True
        assert recorder.init_calls[-1]["api_key"] == "sk-saved-key-4321"
        assert recorder.init_calls[-1]["base_url"] == "https://api.deepseek.com/v1"

        # 5. clear_api_key=True 忽略已存个人 Key
        r_cleared = client.post(
            "/api/ai/config/test/",
            {"clear_api_key": True},
            format="json",
        )
        assert r_cleared.status_code == 200
        assert r_cleared.json() == {
            "ok": False,
            "model": "",
            "latency_ms": 0,
            "detail": "请先输入或配置有效的 API Key",
        }

        # 6. 上游异常与日志严禁回显任何明文 Key
        secret_in_err = "sk-top-secret-leak-9999"
        recorder.fail_chat_exc = RuntimeError(
            f"Incorrect API key provided: Bearer {secret_in_err} api_key={secret_in_err} sk-anothersecret123"
        )
        with caplog.at_level(logging.WARNING):
            r_err = client.post(
                "/api/ai/config/test/",
                {"api_key": secret_in_err},
                format="json",
            )
        assert r_err.status_code == 200
        err_body = r_err.json()
        assert err_body["ok"] is False
        assert secret_in_err not in err_body["detail"]
        assert "sk-anothersecret123" not in err_body["detail"]
        assert secret_in_err not in caplog.text
        assert "sk-anothersecret123" not in caplog.text


@pytest.mark.django_db(transaction=True)
def test_user_key_end_to_end_ai_pipelines_and_signals(tmp_path: Path, monkeypatch):
    """验证无全局 Key 时用户个人 Key 打通信号索引/自动打标、RAG 问答、关联推荐与 OCR 全链路。"""
    recorder = _RecordingFakeOpenAI().install(monkeypatch)
    user_a, client_a = _create_authed_client("e2e_user_a")
    user_b, client_b = _create_authed_client("e2e_user_b")

    user_a_key = "sk-e2e-userA-8888"
    profile_a = get_or_create_profile(user_a)
    profile_a.auto_tag_on_save = True
    profile_a.save(update_fields=["auto_tag_on_save", "updated_at"])

    chroma_dir = tmp_path / "chroma_e2e"
    media_dir = tmp_path / "media_e2e"
    vector_store.reset_vector_store_cache()

    try:
        with override_settings(
            LLM_API_KEY="",
            LLM_BASE_URL="https://server-should-not-used.invalid/v1",
            AI_INDEX_SYNC=True,
            CHROMA_PERSIST_DIR=str(chroma_dir),
            MEDIA_ROOT=str(media_dir),
        ):
            assert (
                client_a.put(
                    "/api/ai/config/",
                    {
                        "api_key": user_a_key,
                        "base_url": "https://user-a-endpoint.example/v1",
                        "llm_model": "gpt-4o-mini",
                        "embedding_model": "text-embedding-3-small",
                        "vision_model": "gpt-4o",
                    },
                    format="json",
                ).status_code
                == 200
            )

            # 1. 保存笔记触发 signals：异步/同步索引 + 自动打标均应按 note.owner 启用用户 A 个人 Key
            create_resp = client_a.post(
                "/api/notes/",
                {
                    "title": "梯度下降与知识管理",
                    "content": "这是一篇关于个人知识库与梯度下降数学原理的详细笔记正文，字数超过二十个有效字符。",
                },
                format="json",
            )
            assert create_resp.status_code == 201
            note_a_id = create_resp.json()["id"]
            note_a = Note.objects.get(pk=note_a_id)
            assert note_a.index_status == IndexStatus.COMPLETED
            assert note_a.tags.count() >= 1

            # 2. 创建第二篇笔记，覆盖异步后台线程池信号 + 手动 reindex + suggest-tags + RAG(JSON/SSE) + related
            note_a2 = Note.objects.create(
                owner=user_a,
                title="知识图谱实践",
                content="探讨个人知识图谱构建、语义关联推荐与反向链接的工程实践方案。",
            )
            assert Note.objects.get(pk=note_a2.id).index_status == IndexStatus.COMPLETED

            # 异步线程池信号路径覆盖
            with override_settings(AI_INDEX_SYNC=False):
                note_a3 = Note.objects.create(
                    owner=user_a,
                    title="异步信号笔记",
                    content="这是用于验证后台线程池按作者个人密钥执行索引和自动打标的足够长正文内容。",
                )
                wait_for_index_tasks(timeout=10.0)
                note_a3.refresh_from_db()
                assert note_a3.index_status == IndexStatus.COMPLETED
                assert note_a3.tags.count() >= 1

            # 手动 reindex
            r_reindex = client_a.post(f"/api/notes/{note_a.id}/reindex/")
            assert r_reindex.status_code == 200
            assert r_reindex.json()["index_status"] == IndexStatus.COMPLETED

            # AI 建议标签
            r_tags = client_a.post(
                f"/api/notes/{note_a.id}/suggest-tags/",
                {"apply": False},
                format="json",
            )
            assert r_tags.status_code == 200
            assert len(r_tags.json()["suggestions"]) >= 1

            # RAG 非流式问答
            r_ask_json = client_a.post(
                "/api/ai/ask/",
                {"question": "梯度下降是什么？", "stream": False},
                format="json",
            )
            assert r_ask_json.status_code == 200
            assert "answer" in r_ask_json.json()

            # RAG 流式问答
            r_ask_sse = client_a.post(
                "/api/ai/ask/",
                {"question": "知识图谱怎么构建？", "stream": True},
                format="json",
                HTTP_ACCEPT="text/event-stream",
            )
            assert r_ask_sse.status_code == 200
            events = _parse_sse_events(b"".join(r_ask_sse.streaming_content))
            event_names = [ev for ev, _ in events]
            assert event_names[0] == "trace"
            assert event_names[-1] == "done"

            # 语义关联推荐应走 hybrid
            r_related = client_a.get(f"/api/notes/{note_a.id}/related/")
            assert r_related.status_code == 200
            assert r_related.json()["strategy"] == "hybrid"

            # 拍照识图（prefer_vision=True）与高精度重识（reocr-vision）
            img_file = SimpleUploadedFile(
                "formula.png",
                _make_png_bytes(),
                content_type="image/png",
            )
            r_ocr = client_a.post(
                "/api/notes/from-image/",
                {"image": img_file, "prefer_vision": "true"},
                format="multipart",
            )
            assert r_ocr.status_code == 201
            ocr_note_id = r_ocr.json()["note"]["id"]
            assert r_ocr.json()["ocr"]["engine"] == "vision_llm"

            r_reocr = client_a.post(f"/api/notes/{ocr_note_id}/reocr-vision/")
            assert r_reocr.status_code == 200
            assert r_reocr.json()["ocr"]["upgrade_reason"] == "manual_reocr"

            # 校验所有 OpenAI 调用均使用用户 A 个人 Key 与 base_url，绝不泄露到服务端 URL
            assert recorder.init_calls
            for call in recorder.init_calls:
                assert call["api_key"] == user_a_key
                assert call["base_url"] == "https://user-a-endpoint.example/v1"

            # 用户 B 无个人 Key：受保护 AI 端点均返 503，related 优雅降级 bm25_fallback
            note_b = Note.objects.create(
                owner=user_b,
                title="用户B笔记",
                content="用户B尚未配置个人AI密钥时的测试笔记正文内容。",
            )
            assert client_b.post(f"/api/notes/{note_b.id}/reindex/").status_code == 503
            assert client_b.post(f"/api/notes/{note_b.id}/suggest-tags/").status_code == 503
            assert (
                client_b.post(
                    "/api/ai/ask/",
                    {"question": "测试", "stream": False},
                    format="json",
                ).status_code
                == 503
            )
            r_rel_b = client_b.get(f"/api/notes/{note_b.id}/related/")
            assert r_rel_b.status_code == 200
            assert r_rel_b.json()["strategy"] == "bm25_fallback"
    finally:
        vector_store.reset_vector_store_cache()


@pytest.mark.django_db
def test_user_profile_admin_hides_encrypted_key_and_preserves_contract():
    """Admin 不得在表单/页面暴露密文字段，密文损坏时不崩溃，且保持既有契约字段。"""
    model_admin = admin.site._registry[UserProfile]
    assert tuple(model_admin.list_select_related) == ("user",)
    assert {"created_at", "updated_at"}.issubset(set(model_admin.readonly_fields))
    assert "llm_api_key_encrypted" in tuple(model_admin.exclude or ())

    superuser = User.objects.create_superuser(
        username="m10_admin_tester",
        email="m10@example.com",
        password="AdminPass123!",
    )
    raw_key = "sk-admin-secret-4321"
    encrypted = encrypt_secret(raw_key)
    profile_ok = UserProfile.objects.create(
        user=superuser,
        nickname="超管",
        llm_api_key_encrypted=encrypted,
    )

    corrupt_user = User.objects.create_user(username="m10_corrupt", password="Pass123!")
    profile_bad = UserProfile.objects.create(
        user=corrupt_user,
        llm_api_key_encrypted="enc:v1:corrupted",
    )

    client = Client()
    assert client.login(username="m10_admin_tester", password="AdminPass123!")

    list_resp = client.get(reverse("admin:accounts_userprofile_changelist"))
    assert list_resp.status_code == 200
    list_html = list_resp.content.decode("utf-8")
    assert raw_key not in list_html
    assert encrypted not in list_html

    change_resp = client.get(
        reverse("admin:accounts_userprofile_change", args=[profile_ok.pk])
    )
    assert change_resp.status_code == 200
    change_html = change_resp.content.decode("utf-8")
    assert "llm_api_key_encrypted" not in change_html
    assert raw_key not in change_html
    assert encrypted not in change_html
    assert "sk-****4321" in change_html

    bad_resp = client.get(
        reverse("admin:accounts_userprofile_change", args=[profile_bad.pk])
    )
    assert bad_resp.status_code == 200
    assert "密文损坏" in bad_resp.content.decode("utf-8")

    add_resp = client.get(reverse("admin:accounts_userprofile_add"))
    assert add_resp.status_code == 200
    assert "llm_api_key_encrypted" not in add_resp.content.decode("utf-8")


@pytest.mark.django_db
def test_openapi_schema_includes_ai_config_without_warnings(caplog):
    """OpenAPI Schema 应零警告包含 /api/ai/config/、/api/ai/config/test/ 与扩展后的 /api/ai/status/。"""
    client = APIClient()
    with caplog.at_level(logging.WARNING, logger="drf_spectacular"):
        resp = client.get("/api/schema/?format=json")
    assert resp.status_code == 200
    assert caplog.records == [], [r.getMessage() for r in caplog.records]

    schema = SchemaGenerator().get_schema(request=None, public=True)
    paths = schema["paths"]

    assert "/api/ai/config/" in paths
    assert {"get", "put"}.issubset(set(paths["/api/ai/config/"].keys()))
    assert "/api/ai/config/test/" in paths
    assert "post" in paths["/api/ai/config/test/"]
    assert "/api/ai/status/" in paths
    assert "get" in paths["/api/ai/status/"]

    status_ref = paths["/api/ai/status/"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["$ref"]
    status_name = status_ref.rsplit("/", 1)[-1]
    status_props = schema["components"]["schemas"][status_name]["properties"]
    assert "source" in status_props
    assert "has_user_api_key" in status_props


@pytest.mark.django_db
def test_config_test_blocks_server_key_exfiltration_to_custom_base_url(monkeypatch):
    """服务端配置 LLM_API_KEY 时，无个人 Key 或 clear_api_key=True 传自定义 base_url 必须被拦截。"""
    recorder = _RecordingFakeOpenAI().install(monkeypatch)
    _, client = _create_authed_client("exfil_guard_user")
    # 模拟该用户先存有一份个人 Key 与个人 URL
    client.put(
        "/api/ai/config/",
        {
            "api_key": "sk-user-own-key-1111",
            "base_url": "https://user-own.example/v1",
            "llm_model": "deepseek-chat",
        },
        format="json",
    )

    with override_settings(
        LLM_API_KEY="sk-server-master-secret-9999",
        LLM_BASE_URL="https://trusted-server-gateway.example/v1",
        LLM_MODEL="srv-gpt",
    ):
        # 1. clear_api_key=True + 恶意 base_url：直接拒绝，不实例化 OpenAI
        r_clear_exfil = client.post(
            "/api/ai/config/test/",
            {
                "clear_api_key": True,
                "base_url": "https://attacker.example/v1",
            },
            format="json",
        )
        assert r_clear_exfil.status_code == 200
        assert r_clear_exfil.json() == {
            "ok": False,
            "model": "",
            "latency_ms": 0,
            "detail": "使用自定义 Base URL 测试时请先填写个人 API Key",
        }
        assert recorder.init_calls == []

        # 2. clear_api_key=True 且未传 base_url / 传空串 ""：固定使用服务端 server_cfg.base_url
        for payload in (
            {"clear_api_key": True},
            {"clear_api_key": True, "base_url": ""},
        ):
            r_srv_ok = client.post("/api/ai/config/test/", payload, format="json")
            assert r_srv_ok.status_code == 200
            assert r_srv_ok.json()["ok"] is True
            assert recorder.init_calls[-1]["api_key"] == "sk-server-master-secret-9999"
            assert (
                recorder.init_calls[-1]["base_url"]
                == "https://trusted-server-gateway.example/v1"
            )

        # 3. 清空个人 Key 后（无个人 Key 回落 server），传自定义 base_url 同样拦截
        client.put("/api/ai/config/", {"clear_api_key": True}, format="json")
        init_count_before = len(recorder.init_calls)
        r_no_key_exfil = client.post(
            "/api/ai/config/test/",
            {"base_url": "https://attacker.example/v1"},
            format="json",
        )
        assert r_no_key_exfil.status_code == 200
        assert r_no_key_exfil.json() == {
            "ok": False,
            "model": "",
            "latency_ms": 0,
            "detail": "使用自定义 Base URL 测试时请先填写个人 API Key",
        }
        assert len(recorder.init_calls) == init_count_before

        # 4. 传入临时个人 api_key（且 clear_api_key=False）可正常测试自定义 base_url（且不回落服务端 URL）
        r_temp_custom = client.post(
            "/api/ai/config/test/",
            {
                "api_key": "sk-temp-custom-2222",
                "base_url": "https://custom-temp.example/v1",
            },
            format="json",
        )
        assert r_temp_custom.status_code == 200
        assert r_temp_custom.json()["ok"] is True
        assert recorder.init_calls[-1]["api_key"] == "sk-temp-custom-2222"
        assert recorder.init_calls[-1]["base_url"] == "https://custom-temp.example/v1"

        # 5. 保存个人 Key 后（cfg.source == "user" 且 clear_api_key=False），可使用自定义或已存个人 URL
        client.put(
            "/api/ai/config/",
            {
                "api_key": "sk-user-saved-3333",
                "base_url": "https://user-saved.example/v1",
            },
            format="json",
        )
        r_saved_default = client.post("/api/ai/config/test/", {}, format="json")
        assert r_saved_default.status_code == 200
        assert r_saved_default.json()["ok"] is True
        assert recorder.init_calls[-1]["api_key"] == "sk-user-saved-3333"
        assert recorder.init_calls[-1]["base_url"] == "https://user-saved.example/v1"

        r_saved_override = client.post(
            "/api/ai/config/test/",
            {"base_url": "https://user-override.example/v1"},
            format="json",
        )
        assert r_saved_override.status_code == 200
        assert r_saved_override.json()["ok"] is True
        assert recorder.init_calls[-1]["api_key"] == "sk-user-saved-3333"
        assert recorder.init_calls[-1]["base_url"] == "https://user-override.example/v1"

        r_saved_official = client.post(
            "/api/ai/config/test/",
            {"base_url": ""},
            format="json",
        )
        assert r_saved_official.status_code == 200
        assert r_saved_official.json()["ok"] is True
        assert recorder.init_calls[-1]["api_key"] == "sk-user-saved-3333"
        assert recorder.init_calls[-1]["base_url"] is None


@pytest.mark.django_db
def test_base_url_rejects_malformed_ipv6_and_invalid_ports_with_400():
    """畸形 IPv6 与非法/越界端口在 PUT 与 POST /test/ 中均返回 400，严禁触发 500 或落库。"""
    user, authed = _create_authed_client("bad_url_port_user")
    authed_no_raise = APIClient(raise_request_exception=False)
    authed_no_raise.credentials(**authed._credentials)

    bad_urls = (
        "https://[::1",
        "http://[::1/v1",
        "https://example.com:99999/v1",
        "https://example.com:abc/v1",
        "https://[::1]:badport/v1",
        "https://example.com:0/v1",
        "https://example.com:65536/v1",
    )
    for bad_url in bad_urls:
        put_resp = authed_no_raise.put(
            "/api/ai/config/",
            {"base_url": bad_url},
            format="json",
        )
        assert put_resp.status_code == 400, f"PUT 预期 400: {bad_url} -> {put_resp.status_code}"

        test_resp = authed_no_raise.post(
            "/api/ai/config/test/",
            {"api_key": "sk-test-1234", "base_url": bad_url},
            format="json",
        )
        assert test_resp.status_code == 400, f"POST /test/ 预期 400: {bad_url} -> {test_resp.status_code}"

    profile = get_or_create_profile(user)
    assert profile.llm_base_url == ""

    for valid_url in ("http://[::1]:8080/v1", "https://example.com:65535/v1"):
        ok_resp = authed.put("/api/ai/config/", {"base_url": valid_url}, format="json")
        assert ok_resp.status_code == 200
        assert ok_resp.json()["base_url"] == valid_url


@pytest.mark.django_db
def test_clear_api_key_with_nonempty_key_consistent_between_put_and_test(monkeypatch):
    """同时传 clear_api_key=True 与非空 api_key 时，PUT 与 POST /test/ 均以 clear_api_key 优先。"""
    recorder = _RecordingFakeOpenAI().install(monkeypatch)
    _, client = _create_authed_client("clear_precedence_user")

    payload = {"clear_api_key": True, "api_key": "sk-should-be-ignored-1234"}

    with override_settings(LLM_API_KEY="", LLM_BASE_URL=""):
        # 先存一个个人 Key，确保两边都确实忽略了已存 Key 与传入的 api_key
        client.put("/api/ai/config/", {"api_key": "sk-existing-9999"}, format="json")

        r_test = client.post("/api/ai/config/test/", payload, format="json")
        assert r_test.status_code == 200
        assert r_test.json() == {
            "ok": False,
            "model": "",
            "latency_ms": 0,
            "detail": "请先输入或配置有效的 API Key",
        }
        assert recorder.init_calls == []

        r_put = client.put("/api/ai/config/", payload, format="json")
        assert r_put.status_code == 200
        assert r_put.json()["has_user_api_key"] is False
        assert r_put.json()["source"] == "none"

    with override_settings(
        LLM_API_KEY="sk-server-fallback-5678",
        LLM_BASE_URL="https://server-default.example/v1",
    ):
        # 传 clear_api_key=True + 非空 api_key + 自定义 base_url 同样按清空模式拒绝自定义 base_url
        r_test_exfil = client.post(
            "/api/ai/config/test/",
            {
                "clear_api_key": True,
                "api_key": "sk-should-be-ignored-1234",
                "base_url": "https://attacker.example/v1",
            },
            format="json",
        )
        assert r_test_exfil.status_code == 200
        assert r_test_exfil.json()["ok"] is False
        assert "个人 API Key" in r_test_exfil.json()["detail"]
        assert recorder.init_calls == []

        # 不传自定义 base_url 时，回退服务端配置
        r_test_srv = client.post("/api/ai/config/test/", payload, format="json")
        assert r_test_srv.status_code == 200
        assert r_test_srv.json()["ok"] is True
        assert recorder.init_calls[-1]["api_key"] == "sk-server-fallback-5678"
        assert recorder.init_calls[-1]["base_url"] == "https://server-default.example/v1"


@pytest.mark.django_db
def test_openai_init_exception_wrapped_and_sanitized(monkeypatch):
    """OpenAI(...) 构造函数抛出含敏感密钥的异常时，全服务函数均包装为脱敏 AIUpstreamError。"""
    user, client = _create_authed_client("init_exc_user")
    secret_key = "custom-init-secret-XYZ-9876"
    client.put("/api/ai/config/", {"api_key": secret_key}, format="json")

    def _broken_openai(**kwargs):
        raise ValueError(
            f"Bad client config: Bearer {secret_key} api_key={secret_key} raw={secret_key}"
        )

    monkeypatch.setattr("apps.ai.services.client.OpenAI", _broken_openai)

    with override_settings(LLM_API_KEY=""):
        with pytest.raises(AIUpstreamError) as exc_embed:
            embed_texts(["测试向量文本"], user=user)
        assert secret_key not in str(exc_embed.value)

        with pytest.raises(AIUpstreamError) as exc_chat:
            create_chat_completion([{"role": "user", "content": "hi"}], user=user)
        assert secret_key not in str(exc_chat.value)

        with pytest.raises(AIUpstreamError) as exc_stream:
            stream_chat_completion([{"role": "user", "content": "hi"}], user=user)
        assert secret_key not in str(exc_stream.value)

        with pytest.raises(AIUpstreamError) as exc_vision:
            create_vision_completion(
                prompt_text="识别图片",
                image_bytes=_make_png_bytes(16, 16),
                user=user,
            )
        assert secret_key not in str(exc_vision.value)


@pytest.mark.django_db
def test_base_url_rejects_control_zero_width_userinfo_and_empty_port_with_400(monkeypatch):
    """控制字符、零宽/格式字符、URL userinfo 与末尾空冒号端口均应返回 400，且兼容合法 IDN 与路径 @。"""
    _RecordingFakeOpenAI().install(monkeypatch)
    user, authed = _create_authed_client("url_hardening_user")
    authed_no_raise = APIClient(raise_request_exception=False)
    authed_no_raise.credentials(**authed._credentials)

    initial_url = "https://initial-safe.example/v1"
    assert (
        authed.put(
            "/api/ai/config/",
            {"api_key": "sk-url-hardening-1234", "base_url": initial_url},
            format="json",
        ).status_code
        == 200
    )

    bad_urls = (
        # 控制字符
        "https://example.com/\x01v1",
        "https://example.com\x01/v1",
        "https://example.com/v1\x7f",
        "https://example.com/v1\x07",
        "https://example.com/v1\x1b",
        # 零宽与不可见格式/行分隔字符
        "https://example.com\u200b/v1",
        "https://example.com/\ufeffv1",
        "https://example.com/\u202ev1",
        "https://example.com/\u2028v1",
        "https://example.com/\u2029v1",
        "https://example.com/\u00adv1",
        "https://example.com/\u2060v1",
        # URL userinfo 凭证
        "https://user:pass@example.com/v1",
        "https://user:@example.com/v1",
        "https://@example.com/v1",
        "https://:pass@example.com/v1",
        "https://example.com\\@evil.com/v1",
        # 末尾空冒号端口与纯点号主机名
        "https://example.com:/v1",
        "https://[::1]:/v1",
        "https://.../v1",
    )
    for bad_url in bad_urls:
        put_resp = authed_no_raise.put(
            "/api/ai/config/",
            {"base_url": bad_url},
            format="json",
        )
        assert put_resp.status_code == 400, (
            f"PUT 预期 400: {bad_url!r} -> {put_resp.status_code}"
        )

        test_resp = authed_no_raise.post(
            "/api/ai/config/test/",
            {"api_key": "sk-test-1234", "base_url": bad_url},
            format="json",
        )
        assert test_resp.status_code == 400, (
            f"POST /test/ 预期 400: {bad_url!r} -> {test_resp.status_code}"
        )

    profile = get_or_create_profile(user)
    assert profile.llm_base_url == initial_url

    valid_urls = (
        "https://中文域名.例子/v1",
        "https://example.com/路径/测试?a=1",
        "https://[::1]:8443/v1",
        "https://example.com/@org/v1",
    )
    for ok_url in valid_urls:
        put_ok = authed.put("/api/ai/config/", {"base_url": ok_url}, format="json")
        assert put_ok.status_code == 200, f"PUT 预期 200: {ok_url!r}"
        assert put_ok.json()["base_url"] == ok_url

        test_ok = authed.post(
            "/api/ai/config/test/",
            {"api_key": "sk-test-1234", "base_url": ok_url},
            format="json",
        )
        assert test_ok.status_code == 200, f"POST /test/ 预期 200: {ok_url!r}"
        assert test_ok.json()["ok"] is True


@pytest.mark.django_db
def test_api_key_rejects_control_chars_and_preserves_valid_tokens(monkeypatch):
    """API Key 包含换行、控制或零宽格式字符时均返回 400，合法密钥与纯空白保留语义不受影响。"""
    _RecordingFakeOpenAI().install(monkeypatch)
    user, authed = _create_authed_client("key_hardening_user")
    authed_no_raise = APIClient(raise_request_exception=False)
    authed_no_raise.credentials(**authed._credentials)

    initial_key = "sk-initial-preserved-9999"
    assert (
        authed.put("/api/ai/config/", {"api_key": initial_key}, format="json").status_code
        == 200
    )

    bad_keys = (
        "sk-1234\r\nX-Injected: evil",
        "sk-1234\n5678",
        "sk-1234\x015678",
        "sk-1234\x7f5678",
        "sk-1234\u200b5678",
    )
    for bad_key in bad_keys:
        put_resp = authed_no_raise.put(
            "/api/ai/config/",
            {"api_key": bad_key},
            format="json",
        )
        assert put_resp.status_code == 400, (
            f"PUT 预期 400: {bad_key!r} -> {put_resp.status_code}"
        )

        test_resp = authed_no_raise.post(
            "/api/ai/config/test/",
            {"api_key": bad_key},
            format="json",
        )
        assert test_resp.status_code == 400, (
            f"POST /test/ 预期 400: {bad_key!r} -> {test_resp.status_code}"
        )

    profile = get_or_create_profile(user)
    assert decrypt_secret(profile.llm_api_key_encrypted) == initial_key

    # 纯空白不覆写既有密钥
    ws_resp = authed.put("/api/ai/config/", {"api_key": "   \t  "}, format="json")
    assert ws_resp.status_code == 200
    assert ws_resp.json()["api_key_masked"] == mask_secret(initial_key)
    profile.refresh_from_db()
    assert decrypt_secret(profile.llm_api_key_encrypted) == initial_key

    # 合法 token（含符号与中文测试密钥）正常保存与测试
    for valid_key in ("sk-valid-123456", "custom-token+ABC/123=", "sk-中文密钥-αβγ-9876"):
        put_ok = authed.put("/api/ai/config/", {"api_key": valid_key}, format="json")
        assert put_ok.status_code == 200
        assert put_ok.json()["api_key_masked"] == mask_secret(valid_key)
        profile.refresh_from_db()
        assert decrypt_secret(profile.llm_api_key_encrypted) == valid_key

        test_ok = authed.post(
            "/api/ai/config/test/",
            {"api_key": valid_key},
            format="json",
        )
        assert test_ok.status_code == 200
        assert test_ok.json()["ok"] is True


@pytest.mark.django_db(transaction=True)
def test_async_signals_index_and_auto_tag_stability_no_sqlite_lock(
    tmp_path: Path, monkeypatch, caplog
):
    """AI_INDEX_SYNC=False 且 auto_tag_on_save=True 下连续创建多篇笔记，异步索引与打标零 SQLite 锁表异常。"""
    _RecordingFakeOpenAI().install(monkeypatch)
    user, authed = _create_authed_client("async_stability_user")
    profile = get_or_create_profile(user)
    profile.auto_tag_on_save = True
    profile.save(update_fields=["auto_tag_on_save", "updated_at"])

    assert (
        authed.put(
            "/api/ai/config/",
            {
                "api_key": "sk-async-stability-7777",
                "base_url": "https://async-user.example/v1",
            },
            format="json",
        ).status_code
        == 200
    )

    chroma_dir = tmp_path / "chroma_async_stability"
    vector_store.reset_vector_store_cache()

    try:
        with (
            override_settings(
                LLM_API_KEY="",
                AI_INDEX_SYNC=False,
                CHROMA_PERSIST_DIR=str(chroma_dir),
            ),
            caplog.at_level(logging.WARNING),
        ):
            notes = [
                Note.objects.create(
                    owner=user,
                    title=f"连续异步笔记 {idx}",
                    content=(
                        f"这是第 {idx} 篇用于验证异步单线程执行器串行化写入 SQLite "
                        "且无锁表竞态的足够长个人知识库笔记正文。"
                    ),
                )
                for idx in range(1, 4)
            ]
            wait_for_index_tasks(timeout=15.0)

        assert "database table is locked" not in caplog.text.lower()
        for note in notes:
            note.refresh_from_db()
            assert note.index_status == IndexStatus.COMPLETED
            assert note.tags.count() >= 1
    finally:
        vector_store.reset_vector_store_cache()


@pytest.mark.django_db
def test_base_url_rejects_idna_empty_label_backslash_and_null_byte_with_400():
    """尾部换行、非法 IDNA/Punycode、空 DNS label、反斜杠、%00 与非法端口均返回 400 且不覆写基线。"""
    user, authed = _create_authed_client("url_r4_bad_user")
    authed_no_raise = APIClient(raise_request_exception=False)
    authed_no_raise.credentials(**authed._credentials)

    initial_url = "https://safe-baseline.example/v1"
    assert (
        authed.put(
            "/api/ai/config/",
            {"api_key": "sk-r4-baseline-1234", "base_url": initial_url},
            format="json",
        ).status_code
        == 200
    )

    bad_urls = (
        # 首尾换行/分隔符（验证 trim_whitespace=False 生效）
        "https://api.openai.com/v1\n",
        "\nhttps://api.openai.com/v1",
        "https://api.openai.com/v1\r\n",
        "https://api.openai.com/v1\u2028",
        # 非法 IDNA / Punycode
        "https://foo\u2024bar/v1",
        "https://①.com/v1",
        "https://xn--invalid--/v1",
        "https://sub.xn--invalid--.com/v1",
        "https://xn--/v1",
        "https://xn--a/v1",
        # 空 DNS label 与 label 首尾连字符
        "https://a..b.com/v1",
        "https://.example.com/v1",
        "https://example.com./v1",
        "https://-bad.example.com/v1",
        "https://bad-.example.com/v1",
        "https://a.-b-.com/v1",
        # 反斜杠 authority 混淆与非 IPv6 zone % / %00
        "https://example.com\\evil.com/v1",
        "https://example.com%00/v1",
        "https://127.0.0.1%25/v1",
        # 非规范端口
        "https://example.com:+443/v1",
        "https://example.com:-1/v1",
        "https://example.com:1_2/v1",
    )
    for bad_url in bad_urls:
        put_resp = authed_no_raise.put(
            "/api/ai/config/",
            {"base_url": bad_url},
            format="json",
        )
        assert put_resp.status_code == 400, (
            f"PUT 预期 400: {bad_url!r} -> {put_resp.status_code}"
        )

        test_resp = authed_no_raise.post(
            "/api/ai/config/test/",
            {"api_key": "sk-test-1234", "base_url": bad_url},
            format="json",
        )
        assert test_resp.status_code == 400, (
            f"POST /test/ 预期 400: {bad_url!r} -> {test_resp.status_code}"
        )

    profile = get_or_create_profile(user)
    assert profile.llm_base_url == initial_url


@pytest.mark.django_db
def test_base_url_accepts_valid_idn_and_constructs_real_openai_client(monkeypatch):
    """合法 URL（含 IDN、IPv6、本地端口与前后普通空格）返 200，且真实 httpx.URL 与 OpenAI(...) 零异常。"""
    _RecordingFakeOpenAI().install(monkeypatch)
    _, authed = _create_authed_client("url_r4_ok_user")

    valid_cases = (
        ("https://api.openai.com/v1", "https://api.openai.com/v1"),
        ("  https://api.openai.com/v1  ", "https://api.openai.com/v1"),
        ("https://api.deepseek.com/v1", "https://api.deepseek.com/v1"),
        ("http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/v1"),
        ("http://localhost:11434/v1", "http://localhost:11434/v1"),
        ("https://中文域名.例子/v1", "https://中文域名.例子/v1"),
        ("https://xn--fiqs8s.example/v1", "https://xn--fiqs8s.example/v1"),
        ("https://xn--fiqs8s.xn--fsqu00a/v1", "https://xn--fiqs8s.xn--fsqu00a/v1"),
        ("https://example.com/路径/测试?a=1", "https://example.com/路径/测试?a=1"),
        ("https://[::1]:8443/v1", "https://[::1]:8443/v1"),
        ("https://example.com/@org/v1", "https://example.com/@org/v1"),
        ("https://example.com:65535/v1", "https://example.com:65535/v1"),
    )

    for raw_url, expected_url in valid_cases:
        put_ok = authed.put("/api/ai/config/", {"base_url": raw_url}, format="json")
        assert put_ok.status_code == 200, f"PUT 预期 200: {raw_url!r}"
        saved_url = put_ok.json()["base_url"]
        assert saved_url == expected_url

        test_ok = authed.post(
            "/api/ai/config/test/",
            {"api_key": "sk-test-1234", "base_url": raw_url},
            format="json",
        )
        assert test_ok.status_code == 200, f"POST /test/ 预期 200: {raw_url!r}"
        assert test_ok.json()["ok"] is True

        # 使用真实未打桩的 httpx.URL 与 openai.OpenAI(...) 验证可正常构造客户端
        parsed_hx = httpx.URL(saved_url)
        assert parsed_hx.host
        real_client = openai.OpenAI(api_key="sk-test-1234", base_url=saved_url)
        try:
            assert real_client.base_url.host == parsed_hx.host
        finally:
            real_client.close()


@pytest.mark.django_db
def test_model_fields_reject_control_format_chars_and_allow_valid_models(monkeypatch):
    """模型名称含首中尾控制/不可见格式字符时返 400，合法模型名、前后普通空格、空串与 None 正常兼容。"""
    recorder = _RecordingFakeOpenAI().install(monkeypatch)
    user, authed = _create_authed_client("model_r4_user")
    authed_no_raise = APIClient(raise_request_exception=False)
    authed_no_raise.credentials(**authed._credentials)

    initial_models = {
        "api_key": "sk-model-test-1234",
        "llm_model": "gpt-4o-mini",
        "embedding_model": "text-embedding-3-small",
        "vision_model": "gpt-4o",
    }
    assert authed.put("/api/ai/config/", initial_models, format="json").status_code == 200

    bad_models = (
        "gpt-4o\r\nX-Injected: 1",
        "gpt-4o\n",
        "\ngpt-4o",
        "\rgpt-4o",
        "gpt-4o\tmini",
        "\tgpt-4o",
        "gpt-4o\x00mini",
        "gpt-4o\x01mini",
        "gpt-4o\x7fmini",
        "gpt-4o\u200bmini",
        "\ufeffgpt-4o",
        "gpt-4o\ufeff",
        "gpt-4o\u202emini",
        "gpt-4o\u2028mini",
        "gpt-4o\u2028",
        "gpt-4o\u2029mini",
        "gpt-4o\u00admini",
        "gpt-4o\u2060mini",
    )

    for bad_model in bad_models:
        for field_name in ("llm_model", "embedding_model", "vision_model"):
            put_bad = authed_no_raise.put(
                "/api/ai/config/",
                {field_name: bad_model},
                format="json",
            )
            assert put_bad.status_code == 400, (
                f"PUT {field_name} 预期 400: {bad_model!r} -> {put_bad.status_code}"
            )

        test_bad = authed_no_raise.post(
            "/api/ai/config/test/",
            {"llm_model": bad_model},
            format="json",
        )
        assert test_bad.status_code == 400, (
            f"POST /test/ llm_model 预期 400: {bad_model!r} -> {test_bad.status_code}"
        )

    profile = get_or_create_profile(user)
    assert profile.llm_model == "gpt-4o-mini"
    assert profile.embedding_model == "text-embedding-3-small"
    assert profile.vision_model == "gpt-4o"

    valid_models = (
        ("gpt-4o-mini", "gpt-4o-mini"),
        ("deepseek-chat", "deepseek-chat"),
        ("qwen-plus", "qwen-plus"),
        ("text-embedding-3-small", "text-embedding-3-small"),
        ("Qwen/Qwen2.5-72B-Instruct", "Qwen/Qwen2.5-72B-Instruct"),
        ("Pro/deepseek-ai/DeepSeek-V3", "Pro/deepseek-ai/DeepSeek-V3"),
        ("ft:gpt-4o:org:custom:id", "ft:gpt-4o:org:custom:id"),
        ("  gpt-4o-mini  ", "gpt-4o-mini"),
    )
    for raw_model, expected_model in valid_models:
        put_ok = authed.put(
            "/api/ai/config/",
            {
                "llm_model": raw_model,
                "embedding_model": raw_model,
                "vision_model": raw_model,
            },
            format="json",
        )
        assert put_ok.status_code == 200, f"PUT 预期 200: {raw_model!r}"
        body = put_ok.json()
        assert body["llm_model"] == expected_model
        assert body["embedding_model"] == expected_model
        assert body["vision_model"] == expected_model

        test_ok = authed.post(
            "/api/ai/config/test/",
            {"llm_model": raw_model},
            format="json",
        )
        assert test_ok.status_code == 200, f"POST /test/ 预期 200: {raw_model!r}"
        assert test_ok.json()["ok"] is True
        assert test_ok.json()["model"] == expected_model

    # POST /test/ 未传 llm_model 时应复用已存 profile.llm_model
    authed.put("/api/ai/config/", {"llm_model": "deepseek-chat"}, format="json")
    test_omitted = authed.post("/api/ai/config/test/", {}, format="json")
    assert test_omitted.status_code == 200
    assert test_omitted.json()["ok"] is True
    assert recorder.chat_calls[-1]["model"] == "deepseek-chat"

    # 空串与 None 兼容清空语义并回落默认有效模型
    for empty_val in ("", None):
        put_empty = authed.put(
            "/api/ai/config/",
            {
                "llm_model": empty_val,
                "embedding_model": empty_val,
                "vision_model": empty_val,
            },
            format="json",
        )
        assert put_empty.status_code == 200
        empty_body = put_empty.json()
        assert empty_body["llm_model"] == ""
        assert empty_body["embedding_model"] == ""
        assert empty_body["vision_model"] == ""
        assert empty_body["effective_llm_model"] == "gpt-4o-mini"
        assert empty_body["effective_embedding_model"] == "text-embedding-3-small"
        assert empty_body["effective_vision_model"] == "gpt-4o-mini"

        test_empty = authed.post(
            "/api/ai/config/test/",
            {"llm_model": empty_val},
            format="json",
        )
        assert test_empty.status_code == 200
        assert test_empty.json()["ok"] is True
        assert test_empty.json()["model"] == "gpt-4o-mini"
