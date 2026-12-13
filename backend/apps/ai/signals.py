"""Note 模型生命周期信号解耦挂载与异步/同步索引调度。"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor

from django.conf import settings
from django.db import close_old_connections, connections, transaction
from django.db.models.signals import post_delete, post_save

from apps.accounts.models import UserProfile
from apps.ai.services.client import is_ai_configured
from apps.ai.services.indexer import index_note, remove_note_vectors
from apps.ai.services.tagging import auto_tag_note_if_eligible, has_substantial_content
from apps.notes.models import Note

logger = logging.getLogger(__name__)

_INDEX_EXECUTOR = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="pkm-ai-index",
)
_FUTURES_LOCK = threading.Lock()
_INFLIGHT_FUTURES: set[Future] = set()

_CONTENT_OR_STATE_FIELDS = frozenset({"title", "content", "is_deleted"})


def _run_with_db_cleanup(fn, *args):
    """在后台线程执行任务前后主动回收旧数据库连接，防止连接泄漏或锁等待。"""
    close_old_connections()
    try:
        return fn(*args)
    except Exception:
        logger.exception("后台 AI 索引任务执行异常: %s%s", getattr(fn, "__name__", fn), args)
        return None
    finally:
        close_old_connections()
        connections.close_all()


def _track_future(future: Future) -> None:
    with _FUTURES_LOCK:
        _INFLIGHT_FUTURES.add(future)

    def _cleanup(done_future: Future) -> None:
        with _FUTURES_LOCK:
            _INFLIGHT_FUTURES.discard(done_future)

    future.add_done_callback(_cleanup)


def _dispatch_task(fn, *args) -> None:
    """根据 settings.AI_INDEX_SYNC 选择同步执行或提交后台有限线程池。"""
    if getattr(settings, "AI_INDEX_SYNC", False):
        fn(*args)
        return
    future = _INDEX_EXECUTOR.submit(_run_with_db_cleanup, fn, *args)
    _track_future(future)


def dispatch_note_index(note_id: int) -> None:
    """调度单篇笔记向量索引任务（遵循 AI_INDEX_SYNC 配置）。"""
    _dispatch_task(index_note, int(note_id))


def dispatch_note_vector_cleanup(owner_id: int, note_id: int) -> None:
    """调度单篇笔记 ChromaDB 向量清理任务（不依赖 LLM_API_KEY）。"""
    _dispatch_task(remove_note_vectors, int(owner_id), int(note_id))


def dispatch_note_auto_tag(note_id: int) -> None:
    """调度单篇笔记自动打标任务（遵循 AI_INDEX_SYNC 配置）。"""
    _dispatch_task(auto_tag_note_if_eligible, int(note_id))


def wait_for_index_tasks(timeout: float | None = 10.0) -> None:
    """等待当前在途后台索引任务完成（供测试与优雅停机使用）。"""
    while True:
        with _FUTURES_LOCK:
            pending = list(_INFLIGHT_FUTURES)
        if not pending:
            return
        for fut in pending:
            fut.result(timeout=timeout)


def _on_commit_index_active_note(note_id: int) -> None:
    """事务提交后按笔记作者解析是否已配置 AI Key，未配置时静默跳过，绝不标记为 failed。"""
    note = (
        Note.objects.select_related("owner")
        .filter(pk=note_id, is_deleted=False)
        .first()
    )
    if note is None or not is_ai_configured(user=note.owner):
        return
    dispatch_note_index(note_id)


def _on_commit_auto_tag_note(note_id: int) -> None:
    """事务提交后复核自动打标资格，避免新建带标签笔记在保存事务中的时序竞态。"""
    try:
        note = (
            Note.objects.select_related("owner")
            .filter(pk=note_id, is_deleted=False)
            .first()
        )
        if note is None:
            return
        if not is_ai_configured(user=note.owner):
            return
        if not has_substantial_content(note.content):
            return
        if note.tags.exists():
            return
        if not UserProfile.objects.filter(
            user_id=note.owner_id,
            auto_tag_on_save=True,
        ).exists():
            return
        dispatch_note_auto_tag(note_id)
    except Exception:
        logger.exception("检查笔记 %s 自动打标前置条件失败", note_id)


def _on_commit_process_active_note(note_id: int) -> None:
    """事务提交后在主线程一次性完成只读资格判定，再依次入队后台串行执行器。"""
    try:
        note = (
            Note.objects.select_related("owner")
            .filter(pk=note_id, is_deleted=False)
            .first()
        )
        if note is None or not is_ai_configured(user=note.owner):
            return

        should_auto_tag = (
            has_substantial_content(note.content)
            and not note.tags.exists()
            and UserProfile.objects.filter(
                user_id=note.owner_id,
                auto_tag_on_save=True,
            ).exists()
        )
    except Exception:
        logger.exception("检查笔记 %s 提交后 AI 任务前置条件失败", note_id)
        return

    dispatch_note_index(note_id)
    if should_auto_tag:
        dispatch_note_auto_tag(note_id)


def _handle_note_post_save(
    sender,
    instance: Note,
    created: bool,
    raw: bool = False,
    update_fields=None,
    **kwargs,
) -> None:
    if raw:
        return

    if not created and update_fields is not None:
        fields = set(update_fields)
        if fields.isdisjoint(_CONTENT_OR_STATE_FIELDS):
            return

    owner_id = instance.owner_id
    note_id = instance.id

    if instance.is_deleted:
        transaction.on_commit(
            lambda oid=owner_id, nid=note_id: dispatch_note_vector_cleanup(oid, nid)
        )
        return

    transaction.on_commit(lambda nid=note_id: _on_commit_process_active_note(nid))


def _handle_note_post_delete(sender, instance: Note, **kwargs) -> None:
    owner_id = instance.owner_id
    note_id = instance.id
    transaction.on_commit(
        lambda oid=owner_id, nid=note_id: dispatch_note_vector_cleanup(oid, nid)
    )


def register_note_signals() -> None:
    """幂等注册 Note post_save 与 post_delete 信号。"""
    post_save.connect(
        _handle_note_post_save,
        sender=Note,
        dispatch_uid="apps.ai.note_post_save",
    )
    post_delete.connect(
        _handle_note_post_delete,
        sender=Note,
        dispatch_uid="apps.ai.note_post_delete",
    )
