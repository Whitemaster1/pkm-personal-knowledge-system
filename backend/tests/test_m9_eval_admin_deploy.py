"""M9 综合自动化测试：RAG 评测脚本、SimpleUI Admin 管理后台与 Docker 部署静态校验。"""

from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.ai.models import AIQueryLog, NoteOCRRecord, OCREngine
from apps.attachments.models import Attachment
from apps.notes.models import (
    Category,
    IndexStatus,
    Note,
    NoteLink,
    NoteVersion,
    Tag,
)
from apps.sharing.models import NoteShare

User = get_user_model()

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
DEPLOY_DIR = REPO_ROOT / "deploy"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

eval_rag = importlib.import_module("eval_rag")


# ---------------------------------------------------------------------------
# R1：RAG 对比评测指标与 CLI 测试
# ---------------------------------------------------------------------------


def test_eval_metrics_and_dedupe_boundaries():
    """Recall@K、MRR 与文档级去重函数应准确处理命中、边界与截断。"""
    assert eval_rag.compute_recall_at_k([3, 1, 5], {1, 5}, k=1) == 0.0
    assert eval_rag.compute_recall_at_k([3, 1, 5], {1, 5}, k=2) == 0.5
    assert eval_rag.compute_recall_at_k([3, 1, 5], {1, 5}, k=3) == 1.0
    assert eval_rag.compute_recall_at_k([1, 2], set(), k=5) == 0.0
    assert eval_rag.compute_recall_at_k([1, 2], {1}, k=0) == 0.0

    assert eval_rag.compute_reciprocal_rank([7, 2, 9], {2, 9}) == pytest.approx(0.5)
    assert eval_rag.compute_reciprocal_rank([2, 7, 9], {2}) == pytest.approx(1.0)
    assert eval_rag.compute_reciprocal_rank([7, 8, 9], {2}) == 0.0
    assert eval_rag.compute_reciprocal_rank([1, 2], set()) == 0.0

    assert eval_rag.dedupe_doc_ids([4, 4, 2, 1, 2, 3], top_k=3) == [4, 2, 1]
    assert eval_rag.dedupe_doc_ids([4, 2, 1], top_k=0) == []


def test_rrf_fuse_k60_and_deterministic_tie_break():
    """RRF 融合应使用 k=60 公式并在得分相同时按排名与标识确定性排序。"""
    vector_ranks = {(1, 0): 1, (2, 0): 2}
    bm25_ranks = {(1, 0): 2, (3, 0): 1}

    fused = eval_rag.rrf_fuse(vector_ranks, bm25_ranks, rrf_k=60)
    score_map = dict(fused)

    expected_doc1 = round(1.0 / 61 + 1.0 / 62, 6)
    expected_doc2 = round(1.0 / 62, 6)
    expected_doc3 = round(1.0 / 61, 6)

    assert score_map[(1, 0)] == pytest.approx(expected_doc1)
    assert score_map[(2, 0)] == pytest.approx(expected_doc2)
    assert score_map[(3, 0)] == pytest.approx(expected_doc3)
    assert [key for key, _ in fused] == [(1, 0), (3, 0), (2, 0)]

    # 完全对称平局时，vector_rank 靠前优先
    tie_fused = eval_rag.rrf_fuse({(10, 0): 1}, {(5, 0): 1}, rrf_k=60)
    assert [key for key, _ in tie_fused] == [(10, 0), (5, 0)]


def test_eval_dataset_structure_and_categories():
    """默认评测集应包含至少 15 篇文档、15 条查询并覆盖三类典型检索场景。"""
    dataset = eval_rag.load_dataset(eval_rag.DEFAULT_DATASET_PATH)
    docs = dataset["documents"]
    queries = dataset["queries"]

    assert len(docs) >= 15
    assert len(queries) >= 15

    categories = {q.get("category") for q in queries}
    assert {"exact_keyword", "semantic_paraphrase", "cross_concept"}.issubset(
        categories
    )

    doc_ids = {int(d["doc_id"]) for d in docs}
    for q in queries:
        rel_ids = {int(x) for x in q["relevant_doc_ids"]}
        assert rel_ids
        assert rel_ids.issubset(doc_ids)


def test_eval_rag_cli_offline_outputs_valid_json_and_markdown(tmp_path: Path):
    """通过子进程运行 --mode offline 应退出码 0 并写出合法 JSON 与 Markdown 对比表。"""
    out_json = tmp_path / "eval_offline.json"
    out_md = tmp_path / "eval_offline.md"

    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "eval_rag.py"),
            "--mode",
            "offline",
            "--output-json",
            str(out_json),
            "--output-md",
            str(out_md),
        ],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
    assert out_json.exists()
    assert out_md.exists()

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["metadata"]["mode"] == "offline"
    assert payload["metadata"]["document_count"] >= 15
    assert payload["metadata"]["query_count"] >= 15
    assert payload["metadata"]["rrf_k"] == 60

    summary = payload["summary"]
    for strategy in ("vector_only", "bm25_only", "hybrid_rrf"):
        assert strategy in summary
        metrics = summary[strategy]
        for key in ("recall_at_1", "recall_at_3", "recall_at_5", "mrr"):
            assert 0.0 <= metrics[key] <= 1.0
        assert metrics["avg_latency_ms"] >= 0.0

    md_text = out_md.read_text(encoding="utf-8")
    assert "| Strategy | Recall@1 | Recall@3 | Recall@5 | MRR | Avg Latency (ms) |" in md_text
    assert "vector_only" in md_text
    assert "bm25_only" in md_text
    assert "hybrid_rrf" in md_text


def test_eval_rag_cli_openai_without_api_key_exits_nonzero():
    """未配置 LLM_API_KEY 时运行 --mode openai 应快速失败返回非 0 并给出友好中文提示。"""
    env = os.environ.copy()
    env["LLM_API_KEY"] = ""

    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "eval_rag.py"),
            "--mode",
            "openai",
        ],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert proc.returncode != 0
    assert "LLM_API_KEY" in proc.stderr


# ---------------------------------------------------------------------------
# R2：SimpleUI 中文配置、Admin 列表页、Actions 与 prod 反代配置测试
# ---------------------------------------------------------------------------


def test_simpleui_settings_and_admin_site_titles():
    """SimpleUI 配置、4 个中文业务菜单映射及 Admin 站点中文标题应与注册模型一致。"""
    assert settings.SIMPLEUI_HOME_INFO is False
    assert settings.SIMPLEUI_ANALYSIS is False
    assert settings.SIMPLEUI_HOME_QUICK is True
    assert settings.SIMPLEUI_HOME_ACTION is True
    assert settings.SIMPLEUI_DEFAULT_THEME == "admin.lte.css"

    cfg = settings.SIMPLEUI_CONFIG
    assert cfg["system_keep"] is False

    expected_groups = ["用户与权限", "笔记与知识库", "AI 与识图引擎", "分享与附件"]
    assert cfg["menu_display"] == expected_groups
    assert [group["name"] for group in cfg["menus"]] == expected_groups

    registered_urls = {
        f"/admin/{model._meta.app_label}/{model._meta.model_name}/"
        for model in admin.site._registry
    }
    menu_urls = {
        item["url"]
        for group in cfg["menus"]
        for item in group["models"]
    }
    assert menu_urls
    assert menu_urls.issubset(registered_urls)

    assert admin.site.site_header == "PKM 个人知识管理系统后台"
    assert admin.site.site_title == "PKM 管理后台"
    assert admin.site.index_title == "系统运维与数据总览"


def test_admin_select_related_and_readonly_fields():
    """核心业务模型 Admin 应配置 list_select_related 并将敏感/审计字段设为只读。"""
    expected_readonly = {
        UserProfile: {"created_at", "updated_at"},
        Category: {"created_at", "updated_at"},
        Tag: {"created_at", "updated_at"},
        Note: {"content_hash", "created_at", "updated_at", "deleted_at"},
        NoteLink: {"created_at"},
        NoteVersion: {"content_hash", "created_at"},
        Attachment: {"size", "created_at"},
        NoteShare: {"token", "password_hash", "view_count", "created_at", "updated_at"},
        AIQueryLog: {"created_at"},
        NoteOCRRecord: {"created_at", "updated_at"},
    }
    expected_select_related = {
        UserProfile: ("user",),
        Category: ("owner", "parent"),
        Tag: ("owner",),
        Note: ("owner", "category"),
        NoteLink: ("source", "source__owner", "target"),
        NoteVersion: ("note", "note__owner"),
        Attachment: ("owner", "note"),
        NoteShare: ("owner", "note"),
        AIQueryLog: ("owner",),
        NoteOCRRecord: ("owner", "note", "attachment"),
    }

    for model, required_ro in expected_readonly.items():
        model_admin = admin.site._registry[model]
        assert required_ro.issubset(set(model_admin.readonly_fields)), (
            f"{model.__name__} 缺少只读字段"
        )
        assert tuple(model_admin.list_select_related) == expected_select_related[model], (
            f"{model.__name__} list_select_related 不匹配"
        )


@pytest.mark.django_db
def test_admin_pages_and_simpleui_menus_render_200(tmp_path: Path):
    """超级用户登录 /admin/ 首页及全部 12 个模型列表页应返回 200 且菜单分组完整。"""
    with override_settings(MEDIA_ROOT=tmp_path / "media"):
        superuser = User.objects.create_superuser(
            username="m9_admin_tester",
            email="admin@example.com",
            password="AdminPass123!",
        )
        Group.objects.create(name="PKM测试组")
        UserProfile.objects.create(user=superuser, nickname="管理员")
        cat = Category.objects.create(owner=superuser, name="运维分类")
        tag = Tag.objects.create(owner=superuser, name="M9标签", color="#10B981")
        note_target = Note.objects.create(
            owner=superuser,
            category=cat,
            title="目标笔记",
            content="目标正文",
        )
        note = Note.objects.create(
            owner=superuser,
            category=cat,
            title="主测试笔记",
            content="引用 [[目标笔记]] 的正文",
        )
        note.tags.add(tag)
        NoteLink.objects.create(
            source=note,
            target=note_target,
            target_title="目标笔记",
        )
        NoteVersion.objects.create(
            note=note,
            version_number=1,
            title=note.title,
            content=note.content,
            content_hash=note.content_hash,
            change_summary="初始版本",
        )
        att = Attachment.objects.create(
            owner=superuser,
            note=note,
            file=SimpleUploadedFile("demo.png", b"fake-png-bytes", content_type="image/png"),
            original_name="demo.png",
            size=14,
            mime_type="image/png",
            is_image=True,
        )
        NoteShare.objects.create(owner=superuser, note=note, is_active=True)
        AIQueryLog.objects.create(
            owner=superuser,
            question="什么是 RRF 融合？",
            answer="倒数排名融合 [1]。",
            model_name="test-model",
            retrieval_ms=12,
            latency_ms=80,
        )
        NoteOCRRecord.objects.create(
            owner=superuser,
            note=note,
            attachment=att,
            engine=OCREngine.RAPIDOCR,
            confidence=0.95,
            upgraded_to_vision=False,
            raw_text="识别文本示例",
        )

        client = Client()
        assert client.login(username="m9_admin_tester", password="AdminPass123!")

        index_resp = client.get("/admin/")
        assert index_resp.status_code == 200
        html = index_resp.content.decode("utf-8")
        assert "PKM 个人知识管理系统后台" in html

        match = re.search(r"var menus\s*=\s*(\[)", html)
        assert match is not None, "SimpleUI 首页未找到 var menus JSON"
        menus_data, _ = json.JSONDecoder().raw_decode(html, match.start(1))
        menu_names = [m["name"] for m in menus_data]
        assert menu_names == ["用户与权限", "笔记与知识库", "AI 与识图引擎", "分享与附件"]

        all_models = (
            User,
            Group,
            UserProfile,
            Category,
            Tag,
            Note,
            NoteLink,
            NoteVersion,
            Attachment,
            NoteShare,
            AIQueryLog,
            NoteOCRRecord,
        )
        for model in all_models:
            app_label = model._meta.app_label
            model_name = model._meta.model_name
            changelist_url = reverse(f"admin:{app_label}_{model_name}_changelist")
            resp = client.get(changelist_url)
            assert resp.status_code == 200, f"{changelist_url} 返回 {resp.status_code}"

        # 抽样校验核心详情页渲染正常
        note_change_url = reverse("admin:notes_note_change", args=[note.pk])
        assert client.get(note_change_url).status_code == 200


@pytest.mark.django_db
def test_note_and_share_admin_batch_actions_idempotent():
    """NoteAdmin 与 NoteShareAdmin 的批量 Actions 应真实生效且幂等安全。"""
    superuser = User.objects.create_superuser(
        username="m9_action_admin",
        email="act@example.com",
        password="AdminPass123!",
    )
    n1 = Note.objects.create(
        owner=superuser,
        title="Action笔记1",
        content="内容1",
        is_favorite=False,
        is_deleted=False,
        index_status=IndexStatus.FAILED,
        index_error="模拟失败",
    )
    n2 = Note.objects.create(
        owner=superuser,
        title="Action笔记2",
        content="内容2",
        is_favorite=True,
        is_deleted=False,
        index_status=IndexStatus.COMPLETED,
        index_error="",
    )
    share = NoteShare.objects.create(owner=superuser, note=n1, is_active=True)

    client = Client()
    assert client.login(username="m9_action_admin", password="AdminPass123!")

    note_list_url = reverse("admin:notes_note_changelist")
    ids = [str(n1.pk), str(n2.pk)]

    # 1. 批量收藏（重复执行亦幂等）
    for _ in range(2):
        resp = client.post(
            note_list_url,
            {"action": "mark_as_favorite", "_selected_action": ids},
            follow=True,
        )
        assert resp.status_code == 200
    n1.refresh_from_db()
    n2.refresh_from_db()
    assert n1.is_favorite is True
    assert n2.is_favorite is True

    # 2. 批量取消收藏
    resp = client.post(
        note_list_url,
        {"action": "unmark_favorite", "_selected_action": ids},
        follow=True,
    )
    assert resp.status_code == 200
    n1.refresh_from_db()
    n2.refresh_from_db()
    assert n1.is_favorite is False
    assert n2.is_favorite is False

    # 3. 批量软删除（同步设置 deleted_at），再批量恢复（清空 deleted_at）
    resp = client.post(
        note_list_url,
        {"action": "soft_delete_notes", "_selected_action": ids},
        follow=True,
    )
    assert resp.status_code == 200
    n1.refresh_from_db()
    n2.refresh_from_db()
    assert n1.is_deleted is True and n1.deleted_at is not None
    assert n2.is_deleted is True and n2.deleted_at is not None

    resp = client.post(
        note_list_url,
        {"action": "restore_notes", "_selected_action": ids},
        follow=True,
    )
    assert resp.status_code == 200
    n1.refresh_from_db()
    n2.refresh_from_db()
    assert n1.is_deleted is False and n1.deleted_at is None
    assert n2.is_deleted is False and n2.deleted_at is None

    # 4. 批量重置向量索引状态为 pending 并清理 index_error
    resp = client.post(
        note_list_url,
        {"action": "reset_index_status_pending", "_selected_action": ids},
        follow=True,
    )
    assert resp.status_code == 200
    n1.refresh_from_db()
    n2.refresh_from_db()
    assert n1.index_status == IndexStatus.PENDING and n1.index_error == ""
    assert n2.index_status == IndexStatus.PENDING and n2.index_error == ""

    # 5. NoteShareAdmin 批量停用公开分享（重复执行幂等）
    share_list_url = reverse("admin:sharing_noteshare_changelist")
    for _ in range(2):
        resp = client.post(
            share_list_url,
            {"action": "deactivate_shares", "_selected_action": [str(share.pk)]},
            follow=True,
        )
        assert resp.status_code == 200
    share.refresh_from_db()
    assert share.is_active is False


def test_prod_settings_and_health_endpoint_in_subprocess(tmp_path: Path):
    """config.settings.prod 应兼容 SimpleUI iframe 与容器反代，且 /api/health/ 返回 200。"""
    prod_db = tmp_path / "prod_isolated.sqlite3"
    env = os.environ.copy()
    env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.prod",
            "DJANGO_SECRET_KEY": "test-prod-secret-key-for-isolated-check",
            "ALLOWED_HOSTS": "testserver,localhost,127.0.0.1",
            "DATABASE_URL": f"sqlite:///{prod_db.as_posix()}",
            "ENABLE_SECURE_PROXY_SSL_HEADER": "True",
            "LLM_API_KEY": "",
        }
    )

    script = (
        "import django, json\n"
        "django.setup()\n"
        "from django.conf import settings\n"
        "from django.test import Client\n"
        "assert settings.DEBUG is False\n"
        "assert settings.X_FRAME_OPTIONS == 'SAMEORIGIN'\n"
        "assert settings.USE_X_FORWARDED_HOST is True\n"
        "assert settings.SECURE_PROXY_SSL_HEADER == ('HTTP_X_FORWARDED_PROTO', 'https')\n"
        "resp = Client().get('/api/health/')\n"
        "assert resp.status_code == 200, resp.status_code\n"
        "data = resp.json()\n"
        "assert data['status'] == 'ok'\n"
        "print(json.dumps(data))\n"
    )

    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["status"] == "ok"


# ---------------------------------------------------------------------------
# R3：Docker 多环境部署静态校验
# ---------------------------------------------------------------------------


def test_deploy_files_exist_and_entrypoint_is_pure_lf():
    """deploy/ 下 8 个编排与脚本文件应完整存在，且 entrypoint.sh 为纯 LF 换行。"""
    expected_files = (
        "Dockerfile.backend",
        "Dockerfile.frontend",
        "nginx.conf",
        "entrypoint.sh",
        "docker-compose.lite.yml",
        "docker-compose.prod.yml",
        "docker-compose.test.yml",
        ".env.prod.example",
    )
    for name in expected_files:
        assert (DEPLOY_DIR / name).is_file(), f"缺少部署文件: deploy/{name}"

    raw = (DEPLOY_DIR / "entrypoint.sh").read_bytes()
    assert b"\r\n" not in raw, "deploy/entrypoint.sh 不得包含 CRLF (\\r\\n)"
    text = raw.decode("utf-8")
    assert text.startswith("#!/usr/bin/env sh\n")
    assert "Waiting for MySQL" in text
    assert "python manage.py migrate --noinput" in text
    assert "python manage.py collectstatic --noinput" in text
    assert 'exec "$@"' in text


def test_nginx_conf_sse_media_and_backend_proxies():
    """nginx.conf 应包含 SSE 防缓冲、/media/ 共享卷直出与后端反代指令。"""
    conf = (DEPLOY_DIR / "nginx.conf").read_text(encoding="utf-8")

    assert "listen 80;" in conf
    assert "client_max_body_size 20M;" in conf

    sse_block = re.search(
        r"location\s+/api/ai/ask/\s*\{(.*?)\}",
        conf,
        flags=re.DOTALL,
    )
    assert sse_block is not None, "缺少 /api/ai/ask/ 独立 location 块"
    sse_body = sse_block.group(1)
    assert "proxy_pass http://backend:8000;" in sse_body
    assert "proxy_buffering off;" in sse_body
    assert "proxy_cache off;" in sse_body

    media_block = re.search(
        r"location\s+/media/\s*\{(.*?)\}",
        conf,
        flags=re.DOTALL,
    )
    assert media_block is not None, "缺少 /media/ location 块"
    assert "alias" in media_block.group(1)

    for prefix in ("/api/", "/admin/", "/static/"):
        block = re.search(
            rf"location\s+{re.escape(prefix)}\s*\{{(.*?)\}}",
            conf,
            flags=re.DOTALL,
        )
        assert block is not None, f"缺少 {prefix} location 块"
        assert "proxy_pass http://backend:8000;" in block.group(1)


def test_prod_compose_and_env_example_have_no_hardcoded_secrets():
    """docker-compose.prod.yml 与 .env.prod.example 不得包含硬编码真实密码或静态生产密钥。"""
    prod_yml = (DEPLOY_DIR / "docker-compose.prod.yml").read_text(encoding="utf-8")
    env_example = (DEPLOY_DIR / ".env.prod.example").read_text(encoding="utf-8")

    for required_var in (
        "MYSQL_DATABASE: ${MYSQL_DATABASE:?",
        "MYSQL_USER: ${MYSQL_USER:?",
        "MYSQL_PASSWORD: ${MYSQL_PASSWORD:?",
        "MYSQL_ROOT_PASSWORD: ${MYSQL_ROOT_PASSWORD:?",
        "DJANGO_SECRET_KEY: ${DJANGO_SECRET_KEY:?",
        "ALLOWED_HOSTS: ${ALLOWED_HOSTS:?",
    ):
        assert required_var in prod_yml

    forbidden_weak_literals = (
        "MYSQL_PASSWORD=123456",
        "MYSQL_ROOT_PASSWORD=123456",
        "MYSQL_PASSWORD=root",
        "MYSQL_ROOT_PASSWORD=root",
        "MYSQL_PASSWORD=password",
        "DJANGO_SECRET_KEY=dev-insecure",
    )
    combined = f"{prod_yml}\n{env_example}"
    for literal in forbidden_weak_literals:
        assert literal not in combined

    assert "change-me-to-a-long-random-string" in env_example
    assert "change-me-mysql-password" in env_example
    assert "change-me-root-password" in env_example
