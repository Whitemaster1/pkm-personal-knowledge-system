"""OpenAI 兼容客户端封装与运行时配置判定。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from django.conf import settings
from openai import OpenAI

DEFAULT_LLM_MODEL = "gpt-4o-mini"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_TIMEOUT = 60


class AIConfigurationError(RuntimeError):
    """未配置必要 AI 凭据（如 LLM_API_KEY）时抛出。"""


class AIUpstreamError(RuntimeError):
    """上游 OpenAI 兼容接口调用失败或返回异常响应时抛出。"""


@dataclass(frozen=True, slots=True)
class AISettings:
    """运行时动态解析的 AI 配置快照（禁止模块顶层缓存 settings）。"""

    api_key: str
    base_url: str | None
    llm_model: str
    embedding_model: str
    effective_llm_model: str
    effective_embedding_model: str
    timeout: int


def is_ai_configured() -> bool:
    """动态检查当前是否已配置有效 LLM_API_KEY。"""
    api_key = str(getattr(settings, "LLM_API_KEY", "") or "").strip()
    return bool(api_key)


def get_ai_settings() -> AISettings:
    """从 django.conf.settings 动态读取 AI 配置，空 base_url 规范化为 None。"""
    api_key = str(getattr(settings, "LLM_API_KEY", "") or "").strip()
    raw_base_url = str(getattr(settings, "LLM_BASE_URL", "") or "").strip()
    base_url = raw_base_url or None
    llm_model = str(getattr(settings, "LLM_MODEL", "") or "").strip()
    embedding_model = str(getattr(settings, "EMBEDDING_MODEL", "") or "").strip()

    raw_timeout = getattr(settings, "AI_REQUEST_TIMEOUT", DEFAULT_TIMEOUT)
    try:
        timeout = max(1, int(raw_timeout or DEFAULT_TIMEOUT))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT

    return AISettings(
        api_key=api_key,
        base_url=base_url,
        llm_model=llm_model,
        embedding_model=embedding_model,
        effective_llm_model=llm_model or DEFAULT_LLM_MODEL,
        effective_embedding_model=embedding_model or DEFAULT_EMBEDDING_MODEL,
        timeout=timeout,
    )


def build_openai_client() -> OpenAI:
    """构造 OpenAI 兼容客户端，未配置 Key 时抛出 AIConfigurationError。"""
    cfg = get_ai_settings()
    if not cfg.api_key:
        raise AIConfigurationError("AI 服务未配置，请先配置 LLM_API_KEY")
    return OpenAI(
        api_key=cfg.api_key,
        base_url=cfg.base_url,
        timeout=cfg.timeout,
    )


def embed_texts(texts: Sequence[str], *, batch_size: int = 64) -> list[list[float]]:
    """批量生成文本向量；空输入直接返回空列表。"""
    items = [str(t) for t in texts]
    if not items:
        return []

    cfg = get_ai_settings()
    client = build_openai_client()
    step = max(1, int(batch_size))
    vectors: list[list[float]] = []

    try:
        for start in range(0, len(items), step):
            batch = items[start : start + step]
            resp = client.embeddings.create(
                model=cfg.effective_embedding_model,
                input=batch,
            )
            data_items = list(getattr(resp, "data", None) or [])
            if len(data_items) != len(batch):
                raise AIUpstreamError(
                    f"Embedding 响应数量不匹配（期望 {len(batch)}，实际 {len(data_items)}）"
                )
            for item in data_items:
                vec = [float(v) for v in item.embedding]
                if not vec:
                    raise AIUpstreamError("Embedding 接口返回空向量")
                vectors.append(vec)
    except (AIConfigurationError, AIUpstreamError):
        raise
    except Exception as exc:
        raise AIUpstreamError(f"调用 Embedding 模型失败：{exc}") from exc

    return vectors


def create_chat_completion(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
) -> tuple[str, str]:
    """执行非流式对话补全，返回 (回答文本, 实际模型名)。"""
    cfg = get_ai_settings()
    client = build_openai_client()
    try:
        resp = client.chat.completions.create(
            model=cfg.effective_llm_model,
            messages=messages,
            temperature=temperature,
            stream=False,
        )
        choices = list(getattr(resp, "choices", None) or [])
        if not choices or getattr(choices[0], "message", None) is None:
            raise AIUpstreamError("对话模型未返回有效 choices 内容")
        content = choices[0].message.content or ""
        model_name = str(getattr(resp, "model", "") or cfg.effective_llm_model)
        return content, model_name
    except (AIConfigurationError, AIUpstreamError):
        raise
    except Exception as exc:
        raise AIUpstreamError(f"调用对话模型失败：{exc}") from exc


def stream_chat_completion(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
) -> tuple[str, Iterator[str]]:
    """发起流式对话补全，返回 (默认模型名, 增量文本迭代器)。"""
    cfg = get_ai_settings()
    client = build_openai_client()
    try:
        stream = client.chat.completions.create(
            model=cfg.effective_llm_model,
            messages=messages,
            temperature=temperature,
            stream=True,
        )
    except AIConfigurationError:
        raise
    except Exception as exc:
        raise AIUpstreamError(f"发起流式对话失败：{exc}") from exc

    def _iter_deltas() -> Iterator[str]:
        try:
            for chunk in stream:
                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue
                content = getattr(delta, "content", None)
                if isinstance(content, str) and content:
                    yield content
        except AIUpstreamError:
            raise
        except Exception as exc:
            raise AIUpstreamError(f"流式接收模型输出失败：{exc}") from exc

    return cfg.effective_llm_model, _iter_deltas()
