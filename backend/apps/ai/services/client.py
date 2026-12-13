"""OpenAI 兼容客户端封装与运行时配置判定。"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from django.conf import settings
from openai import OpenAI

from apps.accounts.crypto import decrypt_secret
from apps.accounts.models import UserProfile

logger = logging.getLogger(__name__)

DEFAULT_LLM_MODEL = "gpt-4o-mini"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_TIMEOUT = 60

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_BEARER_SECRET_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]+")
_SK_SECRET_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}")
_APIKEY_ASSIGN_RE = re.compile(r"(?i)(api[_-]?key\s*[:=]\s*['\"]?)[A-Za-z0-9._\-]{4,}")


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
    vision_model: str = ""
    effective_vision_model: str = DEFAULT_LLM_MODEL
    source: Literal["user", "server", "none"] = "none"
    has_user_api_key: bool = False


def _read_user_ai_profile(user) -> tuple[UserProfile | None, str]:
    """安全读取并解密用户个人 AI 配置，密文异常时降级为空且不写库。"""
    if (
        user is None
        or not getattr(user, "is_authenticated", False)
        or getattr(user, "pk", None) is None
    ):
        return None, ""

    profile = (
        UserProfile.objects.filter(user_id=user.pk)
        .only(
            "llm_api_key_encrypted",
            "llm_base_url",
            "llm_model",
            "embedding_model",
            "vision_model",
        )
        .first()
    )
    if profile is None:
        return None, ""

    encrypted = str(profile.llm_api_key_encrypted or "").strip()
    if not encrypted:
        return profile, ""

    try:
        user_key = decrypt_secret(encrypted).strip()
    except ValueError:
        logger.warning("用户 %s 的个人 AI 密钥密文无法解密，已安全忽略", user.pk)
        user_key = ""
    return profile, user_key


def _sanitize_error_detail(exc: Exception | str, *secrets_to_mask: str) -> str:
    """清洗上游异常信息，严格剥离明文密钥与常见凭据片段，防止回显泄露。"""
    text = str(exc or "").strip()
    if not text:
        return "上游服务调用异常"

    unique_secrets = sorted(
        {s.strip() for s in secrets_to_mask if isinstance(s, str) and len(s.strip()) >= 3},
        key=len,
        reverse=True,
    )
    for secret in unique_secrets:
        text = text.replace(secret, "***")

    text = _BEARER_SECRET_RE.sub(r"\1***", text)
    text = _SK_SECRET_RE.sub("sk-***", text)
    text = _APIKEY_ASSIGN_RE.sub(r"\1***", text)
    text = text.strip()
    if not text:
        return "上游服务调用异常"
    return text[:300]


def _parse_timeout() -> int:
    raw_timeout = getattr(settings, "AI_REQUEST_TIMEOUT", DEFAULT_TIMEOUT)
    try:
        return max(1, int(raw_timeout or DEFAULT_TIMEOUT))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT


def is_ai_configured(user=None) -> bool:
    """动态检查当前用户（或服务端全局）是否已配置有效 AI API Key。"""
    return bool(get_ai_settings(user=user).api_key)


def get_ai_settings(user=None) -> AISettings:
    """动态解析 AI 配置：用户个人密钥优先于服务端全局配置，且个人密钥严禁复用服务端 base_url。"""
    timeout = _parse_timeout()
    profile, user_api_key = _read_user_ai_profile(user)

    if user_api_key and profile is not None:
        user_base_url = str(profile.llm_base_url or "").strip() or None
        user_llm_model = str(profile.llm_model or "").strip()
        user_embedding_model = str(profile.embedding_model or "").strip()
        user_vision_model = str(profile.vision_model or "").strip()
        effective_llm_model = user_llm_model or DEFAULT_LLM_MODEL

        return AISettings(
            api_key=user_api_key,
            base_url=user_base_url,
            llm_model=user_llm_model,
            embedding_model=user_embedding_model,
            effective_llm_model=effective_llm_model,
            effective_embedding_model=user_embedding_model or DEFAULT_EMBEDDING_MODEL,
            timeout=timeout,
            vision_model=user_vision_model,
            effective_vision_model=user_vision_model or effective_llm_model,
            source="user",
            has_user_api_key=True,
        )

    server_api_key = str(getattr(settings, "LLM_API_KEY", "") or "").strip()
    raw_base_url = str(getattr(settings, "LLM_BASE_URL", "") or "").strip()
    server_base_url = raw_base_url or None
    server_llm_model = str(getattr(settings, "LLM_MODEL", "") or "").strip()
    server_embedding_model = str(getattr(settings, "EMBEDDING_MODEL", "") or "").strip()
    server_vision_model = str(getattr(settings, "VISION_MODEL", "") or "").strip()
    effective_llm_model = server_llm_model or DEFAULT_LLM_MODEL

    return AISettings(
        api_key=server_api_key,
        base_url=server_base_url,
        llm_model=server_llm_model,
        embedding_model=server_embedding_model,
        effective_llm_model=effective_llm_model,
        effective_embedding_model=server_embedding_model or DEFAULT_EMBEDDING_MODEL,
        timeout=timeout,
        vision_model=server_vision_model,
        effective_vision_model=server_vision_model or effective_llm_model,
        source="server" if server_api_key else "none",
        has_user_api_key=False,
    )


def build_openai_client(user=None) -> OpenAI:
    """构造 OpenAI 兼容客户端，未配置 Key 时抛出 AIConfigurationError。"""
    cfg = get_ai_settings(user=user)
    if not cfg.api_key:
        raise AIConfigurationError("AI 服务未配置，请先配置 LLM_API_KEY")
    return OpenAI(
        api_key=cfg.api_key,
        base_url=cfg.base_url,
        timeout=cfg.timeout,
    )


def embed_texts(
    texts: Sequence[str],
    *,
    batch_size: int = 64,
    user=None,
) -> list[list[float]]:
    """批量生成文本向量；空输入直接返回空列表。"""
    items = [str(t) for t in texts]
    if not items:
        return []

    cfg = get_ai_settings(user=user)
    step = max(1, int(batch_size))
    vectors: list[list[float]] = []

    try:
        client = build_openai_client(user=user)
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
        safe_err = _sanitize_error_detail(exc, cfg.api_key)
        raise AIUpstreamError(f"调用 Embedding 模型失败：{safe_err}") from exc

    return vectors


def create_chat_completion(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
    user=None,
) -> tuple[str, str]:
    """执行非流式对话补全，返回 (回答文本, 实际模型名)。"""
    cfg = get_ai_settings(user=user)
    try:
        client = build_openai_client(user=user)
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
        safe_err = _sanitize_error_detail(exc, cfg.api_key)
        raise AIUpstreamError(f"调用对话模型失败：{safe_err}") from exc


def stream_chat_completion(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
    user=None,
) -> tuple[str, Iterator[str]]:
    """发起流式对话补全，返回 (默认模型名, 增量文本迭代器)。"""
    cfg = get_ai_settings(user=user)
    try:
        client = build_openai_client(user=user)
        stream = client.chat.completions.create(
            model=cfg.effective_llm_model,
            messages=messages,
            temperature=temperature,
            stream=True,
        )
    except (AIConfigurationError, AIUpstreamError):
        raise
    except Exception as exc:
        safe_err = _sanitize_error_detail(exc, cfg.api_key)
        raise AIUpstreamError(f"发起流式对话失败：{safe_err}") from exc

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
            safe_err = _sanitize_error_detail(exc, cfg.api_key)
            raise AIUpstreamError(f"流式接收模型输出失败：{safe_err}") from exc

    return cfg.effective_llm_model, _iter_deltas()


def _extract_message_text(raw_content: Any) -> str:
    """兼容纯字符串与 OpenAI 多模态分片列表形式的响应正文提取。"""
    if isinstance(raw_content, str):
        return raw_content
    if isinstance(raw_content, list):
        parts: list[str] = []
        for item in raw_content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text_val = item.get("text")
                if isinstance(text_val, str):
                    parts.append(text_val)
            else:
                text_val = getattr(item, "text", None)
                if isinstance(text_val, str):
                    parts.append(text_val)
        return "".join(parts)
    return str(raw_content or "")


def create_vision_completion(
    *,
    prompt_text: str,
    image_bytes: bytes,
    mime_type: str = "image/png",
    system_prompt: str | None = None,
    temperature: float = 0.1,
    max_tokens: int | None = None,
    user=None,
) -> tuple[str, str]:
    """调用多模态 Vision 模型识别图片内容，返回 (响应文本, 实际模型名)。"""
    cfg = get_ai_settings(user=user)

    encoded = base64.b64encode(image_bytes).decode("ascii")
    safe_mime = (mime_type or "image/png").strip() or "image/png"
    data_uri = f"data:{safe_mime};base64,{encoded}"

    messages: list[dict[str, Any]] = []
    if system_prompt and system_prompt.strip():
        messages.append({"role": "system", "content": system_prompt.strip()})
    messages.append(
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt_text},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ],
        }
    )

    kwargs: dict[str, Any] = {
        "model": cfg.effective_vision_model,
        "messages": messages,
        "temperature": temperature,
        "stream": False,
    }
    if max_tokens is not None:
        kwargs["max_tokens"] = int(max_tokens)

    try:
        client = build_openai_client(user=user)
        resp = client.chat.completions.create(**kwargs)
        choices = list(getattr(resp, "choices", None) or [])
        if not choices or getattr(choices[0], "message", None) is None:
            raise AIUpstreamError("视觉模型未返回有效 choices 内容")
        content = _extract_message_text(choices[0].message.content)
        model_name = str(getattr(resp, "model", "") or cfg.effective_vision_model)
        return content, model_name
    except (AIConfigurationError, AIUpstreamError):
        raise
    except Exception as exc:
        safe_err = _sanitize_error_detail(exc, cfg.api_key)
        raise AIUpstreamError(f"调用视觉模型失败：{safe_err}") from exc


def test_ai_connection(
    *,
    user=None,
    api_key: str | None = None,
    base_url: str | None = None,
    llm_model: str | None = None,
    clear_api_key: bool = False,
) -> dict[str, Any]:
    """在不落库的情况下探测 AI 对话模型连通性，异常信息严格去敏。"""
    raw_api_key = (api_key or "").strip()
    raw_base_url = base_url.strip() if base_url is not None else None
    raw_model = llm_model.strip() if llm_model is not None else None
    timeout = _parse_timeout()
    profile, _saved_user_key = _read_user_ai_profile(user)

    if clear_api_key:
        server_cfg = get_ai_settings(user=None)
        if not server_cfg.api_key:
            return {
                "ok": False,
                "model": "",
                "latency_ms": 0,
                "detail": "请先输入或配置有效的 API Key",
            }
        if raw_base_url:
            return {
                "ok": False,
                "model": "",
                "latency_ms": 0,
                "detail": "使用自定义 Base URL 测试时请先填写个人 API Key",
            }
        effective_api_key = server_cfg.api_key
        effective_base_url = server_cfg.base_url
        effective_model = raw_model or server_cfg.effective_llm_model
    elif raw_api_key:
        effective_api_key = raw_api_key
        effective_base_url = (
            (raw_base_url or None)
            if raw_base_url is not None
            else (str(getattr(profile, "llm_base_url", "") or "").strip() or None)
        )
        user_saved_model = str(getattr(profile, "llm_model", "") or "").strip()
        effective_model = (
            (raw_model or DEFAULT_LLM_MODEL)
            if raw_model is not None
            else (user_saved_model or DEFAULT_LLM_MODEL)
        )
    else:
        cfg = get_ai_settings(user=user)
        if not cfg.api_key:
            return {
                "ok": False,
                "model": "",
                "latency_ms": 0,
                "detail": "请先输入或配置有效的 API Key",
            }
        effective_api_key = cfg.api_key
        if cfg.source == "user":
            effective_base_url = (
                (raw_base_url or None) if raw_base_url is not None else cfg.base_url
            )
            effective_model = (
                (raw_model or DEFAULT_LLM_MODEL)
                if raw_model is not None
                else cfg.effective_llm_model
            )
        else:
            if raw_base_url:
                return {
                    "ok": False,
                    "model": "",
                    "latency_ms": 0,
                    "detail": "使用自定义 Base URL 测试时请先填写个人 API Key",
                }
            effective_base_url = cfg.base_url
            effective_model = raw_model or cfg.effective_llm_model

    t0 = time.perf_counter()
    try:
        client = OpenAI(
            api_key=effective_api_key,
            base_url=effective_base_url,
            timeout=timeout,
        )
        resp = client.chat.completions.create(
            model=effective_model,
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=8,
            temperature=0,
            stream=False,
        )
        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
        choices = list(getattr(resp, "choices", None) or [])
        if not choices:
            return {
                "ok": False,
                "model": effective_model,
                "latency_ms": latency_ms,
                "detail": "连接失败：上游模型未返回有效 choices 内容",
            }
        actual_model = str(getattr(resp, "model", "") or effective_model)
        return {
            "ok": True,
            "model": actual_model,
            "latency_ms": latency_ms,
            "detail": "连接成功，AI 服务可用",
        }
    except Exception as exc:  # noqa: BLE001 - 连通性探针需兜底捕获全部客户端与网络异常并脱敏返回
        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
        safe_err = _sanitize_error_detail(exc, effective_api_key, raw_api_key)
        logger.warning(
            "AI 连通性测试失败 (model=%s, detail=%s)",
            effective_model,
            safe_err,
        )
        return {
            "ok": False,
            "model": effective_model,
            "latency_ms": latency_ms,
            "detail": f"连接失败：{safe_err}",
        }


def parse_llm_json(raw_text: str) -> Any:
    """从 LLM 输出中解析 JSON：依次尝试直解、剥离 markdown fence、提取最外层对象/数组。"""
    text = str(raw_text or "").strip()
    if not text:
        raise AIUpstreamError("AI 返回空内容，无法解析为 JSON")

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    for match in _JSON_FENCE_RE.finditer(text):
        fenced = (match.group(1) or "").strip()
        if not fenced:
            continue
        try:
            return json.loads(fenced)
        except json.JSONDecodeError:
            continue

    candidates: list[tuple[int, str]] = []
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start != -1 and end != -1 and end > start:
            candidates.append((start, text[start : end + 1]))

    for _, snippet in sorted(candidates, key=lambda item: item[0]):
        try:
            return json.loads(snippet)
        except json.JSONDecodeError:
            continue

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch not in ("{", "["):
            continue
        try:
            decoded, _end = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, (dict, list)):
            return decoded

    raise AIUpstreamError("AI 返回的 JSON 格式无法解析")
