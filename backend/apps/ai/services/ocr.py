"""混合拍照识图（RapidOCR 优先 + Vision LLM 自动/手动升级）、原图查询与高精度重识服务。"""

from __future__ import annotations

import io
import logging
import re
import struct
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from PIL import Image, UnidentifiedImageError
from rest_framework import serializers

from apps.ai.models import NoteOCRRecord, OCREngine
from apps.ai.services.client import (
    AIConfigurationError,
    AIUpstreamError,
    create_vision_completion,
    is_ai_configured,
)
from apps.attachments.models import Attachment
from apps.attachments.serializers import (
    ALLOWED_IMAGE_EXTENSIONS,
    ALLOWED_IMAGE_FORMATS,
    EXT_MIME_MAP,
    IMAGE_EXT_FORMAT_MAP,
    UNSAFE_MIME_TYPES,
)
from apps.notes.models import (
    DEFAULT_NOTE_TITLE,
    Category,
    Note,
    compute_note_content_hash,
)
from apps.notes.services.links import resolve_dangling_links, sync_note_links
from apps.notes.services.versions import record_note_version_on_update

logger = logging.getLogger(__name__)

OCR_CONFIDENCE_THRESHOLD = 0.72
OCR_MIN_NON_WS_CHARS = 15

_RAPIDOCR_LOCK = threading.Lock()
_RAPIDOCR_UNINIT = object()
_RAPIDOCR_ENGINE: Any = _RAPIDOCR_UNINIT

_VISION_OCR_SYSTEM_PROMPT = (
    "你是高精度个人知识库（PKM）文档图像识别助手。\n"
    "请将图片中的文字、标题、列表、表格、代码块与数学公式准确转录为整洁的 Markdown 文本。\n"
    "要求：\n"
    "1. 数学公式请使用规范 LaTeX（行内 $...$ 或块级 $$...$$）。\n"
    "2. 保留原有段落层级与要点列表结构，不要编造图片中不存在的内容。\n"
    "3. 直接输出识别得到的 Markdown 正文，不要添加额外解释或包裹说明。"
)
_VISION_OCR_USER_PROMPT = "请精准识别并转录这张图片中的全部文本、公式或手写内容。"

_MATH_UNICODE_CHARS = frozenset(
    "∑∫∬∮∏√≠≤≥≈≡±∓∞∂∇∀∃∈∉⊂⊆∪∩→⇒⇔×÷∆"
    "²³¹⁰⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ₀₁₂₃₄₅₆₇₈₉"
    "αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ"
)
_LATEX_CMD_RE = re.compile(
    r"\\(?:frac|dfrac|tfrac|sum|int|iint|oint|prod|sqrt|lim|sin|cos|tan|log|ln|exp|"
    r"alpha|beta|gamma|delta|epsilon|theta|lambda|mu|pi|sigma|phi|omega|"
    r"leq|geq|neq|approx|equiv|times|div|cdot|pm|infty|partial|nabla|"
    r"forall|exists|in|notin|subset|subseteq|cup|cap|rightarrow|Rightarrow|Leftrightarrow|"
    r"left|right|begin\{(?:equation|align|aligned|matrix|pmatrix|bmatrix|cases)\}|"
    r"end\{(?:equation|align|aligned|matrix|pmatrix|bmatrix|cases)\})"
)
_LATEX_INLINE_OR_BLOCK_RE = re.compile(
    r"(?:\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|"
    r"(?<!\\)\$[^\s$][^$\n]{0,120}(?<!\s)\$)"
)
_SUPERSCRIPT_RE = re.compile(r"[A-Za-z0-9\)\]]\^(?:\{[^}]+\}|[A-Za-z0-9\+\-])")
_SUBSCRIPT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z]|alpha|beta|gamma|delta|theta|lambda|sigma|omega)"
    r"_(?:\{[A-Za-z0-9,+\-*/\s]+\}|\d+|[ijkmn](?![A-Za-z0-9_]))"
)
_MATH_FUNC_EQ_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]\([A-Za-z0-9,\s]+\)\s*=")
_EQUATION_LINE_RE = re.compile(
    r"[A-Za-z0-9\)\]²³¹⁰⁴⁵⁶⁷⁸⁹ⁿⁱ₀₁₂₃₄₅₆₇₈₉α-ωΑ-Ω]\s*"
    r"(?:=|<=|>=|!=|≈|→)\s*"
    r"[A-Za-z0-9\(\[\{\\+\-α-ωΑ-Ω]"
)
_ARITH_OP_RE = re.compile(
    r"(?:[+*^]|(?<=\s)[-/](?=\s)|"
    r"(?<=[A-Za-z0-9\)\]²³¹⁰⁴⁵⁶⁷⁸⁹ⁿⁱ₀₁₂₃₄₅₆₇₈₉α-ωΑ-Ω])-(?=[A-Za-z0-9\(α-ωΑ-Ω])|"
    r"(?<=[A-Za-z0-9\)\]²³¹⁰⁴⁵⁶⁷⁸⁹ⁿⁱ₀₁₂₃₄₅₆₇₈₉α-ωΑ-Ω])/(?=[A-Za-z0-9\(α-ωΑ-Ω]))"
)
_NON_FORMULA_TOKEN_RE = re.compile(
    r"(?:"
    r"https?://\S+|"
    r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?:/[^\s]*)?|"
    r"(?:(?<=[\s=:(])|^)/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*|"
    r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+){2,}|"
    r"(?<!\d)(?:19|20)\d{2}[-/](?:0?[1-9]|1[0-2])[-/](?:0?[1-9]|[12]\d|3[01])(?!\d)|"
    r"(?<!\d)(?:19|20)\d{2}-(?:0[1-9]|1[0-2])(?!\d)|"
    r"(?<!\d)\d+(?:-\d+){2,}(?!\d)|"
    r"(?<![A-Za-z0-9])[A-Za-z]{2,}(?:-[A-Za-z0-9]+)+(?![A-Za-z0-9_(])|"
    r"(?<![A-Za-z0-9])[A-Za-z0-9]+(?:-[A-Za-z]{2,})+(?![A-Za-z0-9_(])|"
    r"(?<![A-Za-z0-9])[A-Za-z]{3,}/[A-Za-z]{3,}(?![A-Za-z0-9_(])"
    r")"
)


class RapidOCRUnavailableError(RuntimeError):
    """本地 RapidOCR 引擎不可用或执行异常时抛出。"""


class OCRServiceUnavailableError(RuntimeError):
    """本地 RapidOCR 与云端 Vision 均不可用时抛出（对应 503）。"""


class SourceImageMissingError(RuntimeError):
    """重识时缺少有效原图附件或物理原图文件时抛出（对应 400）。"""


@dataclass(frozen=True, slots=True)
class ValidatedOCRImage:
    """经过安全校验的图片元数据与原始字节。"""

    clean_name: str
    ext: str
    size: int
    mime_type: str
    image_bytes: bytes


def _clean_ocr_filename(raw_name: str) -> str:
    """清洗路径前缀并将超长文件名保留扩展名截断至 255 字符。"""
    name = Path((raw_name or "").replace("\\", "/")).name.strip()
    if not name:
        return "image"
    if len(name) <= 255:
        return name
    path_obj = Path(name)
    ext = path_obj.suffix[:32]
    stem = path_obj.stem[: 255 - len(ext)]
    return f"{stem}{ext}" or name[:255]


def validate_and_read_ocr_image(uploaded_file) -> ValidatedOCRImage:
    """校验上传图片的大小、扩展名白名单、MIME 安全性与 Pillow 真实图像内容。"""
    if uploaded_file is None:
        raise serializers.ValidationError("请上传图片文件")

    max_size = int(getattr(settings, "MAX_ATTACHMENT_SIZE", 10 * 1024 * 1024))
    file_size = getattr(uploaded_file, "size", 0) or 0
    if file_size <= 0:
        raise serializers.ValidationError("上传图片不能为空")
    if file_size > max_size:
        if max_size >= 1024 * 1024:
            limit_label = f"{max_size // (1024 * 1024)}MB"
        else:
            limit_label = f"{max_size} 字节"
        raise serializers.ValidationError(f"图片文件大小不能超过 {limit_label}")

    clean_name = _clean_ocr_filename(getattr(uploaded_file, "name", ""))
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise serializers.ValidationError(
            f"不支持的图片扩展名：{ext or '无扩展名'}（仅支持 PNG/JPG/GIF/WEBP）"
        )

    raw_ct = (
        (getattr(uploaded_file, "content_type", "") or "").split(";", 1)[0].strip().lower()
    )
    if raw_ct and (
        raw_ct in UNSAFE_MIME_TYPES
        or (not raw_ct.startswith("image/") and raw_ct != "application/octet-stream")
    ):
        raise serializers.ValidationError("不支持的图片 MIME 类型")

    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            img_format = (img.format or "").upper()
            if (
                img_format not in ALLOWED_IMAGE_FORMATS
                or IMAGE_EXT_FORMAT_MAP.get(ext) != img_format
            ):
                raise serializers.ValidationError("图片实际格式与扩展名不匹配或不受支持")
            img.verify()
    except serializers.ValidationError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        struct.error,
        zlib.error,
    ) as exc:
        raise serializers.ValidationError("图片文件内容无效或已损坏") from exc
    finally:
        uploaded_file.seek(0)

    try:
        image_bytes = uploaded_file.read()
    finally:
        uploaded_file.seek(0)

    if not image_bytes:
        raise serializers.ValidationError("上传图片不能为空")
    if len(image_bytes) > max_size:
        raise serializers.ValidationError("图片文件大小超出限制")

    mime_type = EXT_MIME_MAP[ext]
    return ValidatedOCRImage(
        clean_name=clean_name,
        ext=ext,
        size=len(image_bytes),
        mime_type=mime_type,
        image_bytes=image_bytes,
    )


def reset_rapidocr_cache() -> None:
    """重置进程内 RapidOCR 单例缓存（供测试隔离使用）。"""
    global _RAPIDOCR_ENGINE
    with _RAPIDOCR_LOCK:
        _RAPIDOCR_ENGINE = _RAPIDOCR_UNINIT


def get_rapidocr_engine():
    """线程安全懒加载本地 RapidOCR 单例；不可用时返回 None。"""
    global _RAPIDOCR_ENGINE
    if _RAPIDOCR_ENGINE is not _RAPIDOCR_UNINIT:
        return _RAPIDOCR_ENGINE
    with _RAPIDOCR_LOCK:
        if _RAPIDOCR_ENGINE is not _RAPIDOCR_UNINIT:
            return _RAPIDOCR_ENGINE
        try:
            from rapidocr_onnxruntime import RapidOCR

            _RAPIDOCR_ENGINE = RapidOCR()
        except (ImportError, OSError, RuntimeError, ValueError, TypeError) as exc:
            logger.warning("RapidOCR 初始化失败，将标记为不可用: %s", exc)
            _RAPIDOCR_ENGINE = None
        return _RAPIDOCR_ENGINE


def _normalize_rgb_png_bytes(image_bytes: bytes) -> bytes:
    """将动图/调色板/灰度等非常规图像转为标准 RGB PNG 字节以便 RapidOCR 重试。"""
    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb_img = img.convert("RGB")
        buf = io.BytesIO()
        rgb_img.save(buf, format="PNG")
        return buf.getvalue()


def run_local_rapidocr(image_bytes: bytes) -> tuple[str, float]:
    """执行本地 RapidOCR 识别，返回 (识别文本, 平均置信度)。"""
    engine = get_rapidocr_engine()
    if engine is None:
        raise RapidOCRUnavailableError("本地 RapidOCR 引擎不可用")

    try:
        res, _ = engine(image_bytes)
    except (OSError, RuntimeError, ValueError, TypeError) as first_exc:
        try:
            normalized_bytes = _normalize_rgb_png_bytes(image_bytes)
            res, _ = engine(normalized_bytes)
        except (OSError, RuntimeError, ValueError, TypeError, UnidentifiedImageError) as retry_exc:
            logger.warning("RapidOCR 执行失败: %s -> %s", first_exc, retry_exc)
            raise RapidOCRUnavailableError("本地 RapidOCR 识别失败") from retry_exc

    if not res:
        return ("", 0.0)

    lines: list[str] = []
    scores: list[float] = []
    for item in res:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        raw_line = str(item[1] or "").strip()
        if not raw_line:
            continue
        raw_score = item[2] if len(item) >= 3 else 0.0
        try:
            score_val = float(raw_score)
        except (TypeError, ValueError):
            score_val = 0.0
        clamped_score = max(0.0, min(1.0, score_val))
        lines.append(raw_line)
        scores.append(clamped_score)

    if not lines:
        return ("", 0.0)

    avg_confidence = round(sum(scores) / len(scores), 4)
    return ("\n".join(lines), avg_confidence)


def detect_formula_or_handwriting(text: str) -> bool:
    """检测识别文本中是否包含数学公式、LaTeX 表达式或数学符号特征（避免误判常规标识符、日期、配置与 URL）。"""
    raw = str(text or "")
    if not raw.strip():
        return False

    if any(ch in _MATH_UNICODE_CHARS for ch in raw):
        return True
    if _LATEX_CMD_RE.search(raw) or _LATEX_INLINE_OR_BLOCK_RE.search(raw):
        return True
    if _SUPERSCRIPT_RE.search(raw) or _SUBSCRIPT_RE.search(raw):
        return True
    if _MATH_FUNC_EQ_RE.search(raw):
        return True

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if "://" in stripped or "&" in stripped:
            continue
        sanitized = _NON_FORMULA_TOKEN_RE.sub(" IDENT ", stripped)
        if _EQUATION_LINE_RE.search(sanitized) and _ARITH_OP_RE.search(sanitized):
            return True

    return False


def evaluate_upgrade_reason(raw_text: str, confidence: float) -> str:
    """判定是否触发由 RapidOCR 自动升级到 Vision LLM 的规则。"""
    non_ws_len = len("".join((raw_text or "").split()))
    if non_ws_len < OCR_MIN_NON_WS_CHARS:
        return "short_text"
    if float(confidence) < OCR_CONFIDENCE_THRESHOLD:
        return "low_confidence"
    if detect_formula_or_handwriting(raw_text):
        return "formula_detected"
    return ""


def _run_vision_ocr(image_bytes: bytes, mime_type: str, *, user=None) -> str:
    """调用多模态 Vision LLM 并严格拦截空白返回。"""
    raw_text, _model_name = create_vision_completion(
        system_prompt=_VISION_OCR_SYSTEM_PROMPT,
        prompt_text=_VISION_OCR_USER_PROMPT,
        image_bytes=image_bytes,
        mime_type=mime_type,
        temperature=0.1,
        user=user,
    )
    cleaned = (raw_text or "").strip()
    if not cleaned:
        raise AIUpstreamError("视觉模型未返回有效识别文本")
    return cleaned


def _perform_hybrid_ocr(
    image_bytes: bytes,
    mime_type: str,
    *,
    prefer_vision: bool,
    user=None,
) -> dict[str, Any]:
    """执行混合拍照识图路由矩阵：prefer_vision / RapidOCR 优先与无 Key 优雅降级。"""
    configured = is_ai_configured(user=user)

    if prefer_vision:
        if configured:
            vision_text = _run_vision_ocr(image_bytes, mime_type, user=user)
            return {
                "engine": OCREngine.VISION_LLM,
                "confidence": 1.0,
                "upgraded_to_vision": True,
                "upgrade_reason": "prefer_vision",
                "raw_text": vision_text,
                "content": vision_text,
                "warning": "",
            }
        try:
            rapid_text, rapid_conf = run_local_rapidocr(image_bytes)
        except RapidOCRUnavailableError as exc:
            raise OCRServiceUnavailableError(
                "AI 服务未配置且本地 RapidOCR 引擎不可用"
            ) from exc
        return {
            "engine": OCREngine.RAPIDOCR,
            "confidence": rapid_conf,
            "upgraded_to_vision": False,
            "upgrade_reason": "",
            "raw_text": rapid_text,
            "content": rapid_text,
            "warning": "未配置 AI Key，已自动降级为本地免费 RapidOCR 识别",
        }

    try:
        rapid_text, rapid_conf = run_local_rapidocr(image_bytes)
    except RapidOCRUnavailableError as exc:
        if configured:
            vision_text = _run_vision_ocr(image_bytes, mime_type, user=user)
            return {
                "engine": OCREngine.VISION_LLM,
                "confidence": 1.0,
                "upgraded_to_vision": True,
                "upgrade_reason": "rapidocr_unavailable",
                "raw_text": vision_text,
                "content": vision_text,
                "warning": "",
            }
        raise OCRServiceUnavailableError(
            "本地 RapidOCR 引擎不可用且未配置 AI Key"
        ) from exc

    reason = evaluate_upgrade_reason(rapid_text, rapid_conf)
    if not reason:
        return {
            "engine": OCREngine.RAPIDOCR,
            "confidence": rapid_conf,
            "upgraded_to_vision": False,
            "upgrade_reason": "",
            "raw_text": rapid_text,
            "content": rapid_text,
            "warning": "",
        }

    if configured:
        vision_text = _run_vision_ocr(image_bytes, mime_type, user=user)
        return {
            "engine": OCREngine.VISION_LLM,
            "confidence": rapid_conf,
            "upgraded_to_vision": True,
            "upgrade_reason": reason,
            "raw_text": vision_text,
            "content": vision_text,
            "warning": "",
        }

    return {
        "engine": OCREngine.RAPIDOCR,
        "confidence": rapid_conf,
        "upgraded_to_vision": False,
        "upgrade_reason": "",
        "raw_text": rapid_text,
        "content": rapid_text,
        "warning": "检测到置信度偏低、文本过短或包含公式/手写特征，因未配置 AI Key 暂保留本地 RapidOCR 结果",
    }


def _resolve_note_title(explicit_title: str, ocr_content: str) -> str:
    """解析拍照识图笔记标题：用户输入优先，其次取正文首条有效行，最后回落默认标题。"""
    cleaned = (explicit_title or "").strip()[:200]
    if cleaned:
        return cleaned

    for line in (ocr_content or "").splitlines():
        candidate = re.sub(r"^[#>*`\-\s]+", "", line).strip()
        if candidate:
            return candidate[:60]

    return DEFAULT_NOTE_TITLE


def _build_ocr_detail_payload(record: NoteOCRRecord) -> dict[str, Any]:
    """构造 ocr-info / reocr-vision 共用的 OCR 元数据响应结构。"""
    attachment = record.attachment
    image_url = attachment.file.url if attachment and attachment.file else ""
    return {
        "engine": record.engine,
        "confidence": float(record.confidence),
        "upgraded_to_vision": bool(record.upgraded_to_vision),
        "upgrade_reason": record.upgrade_reason or "",
        "attachment_id": record.attachment_id,
        "image_url": image_url,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def create_note_from_image(
    *,
    user,
    uploaded_file,
    validated_image: ValidatedOCRImage,
    title: str = "",
    category: Category | None = None,
    prefer_vision: bool = False,
) -> tuple[Note, dict[str, Any]]:
    """拍照识图创建笔记（事务外识别，事务内建笔记/附件/OCR记录与双链，回滚清理孤儿文件）。"""
    ocr_res = _perform_hybrid_ocr(
        validated_image.image_bytes,
        validated_image.mime_type,
        prefer_vision=prefer_vision,
        user=user,
    )
    resolved_title = _resolve_note_title(title, ocr_res["content"])

    saved_file_name = ""
    saved_storage = None
    try:
        with transaction.atomic():
            note = Note.objects.create(
                owner=user,
                category=category,
                title=resolved_title,
                content=ocr_res["content"],
            )
            uploaded_file.seek(0)
            attachment = Attachment(
                owner=user,
                note=note,
                original_name=validated_image.clean_name,
                size=validated_image.size,
                mime_type=validated_image.mime_type,
                is_image=True,
            )
            attachment.file.save(
                validated_image.clean_name,
                uploaded_file,
                save=False,
            )
            saved_file_name = attachment.file.name or ""
            saved_storage = attachment.file.storage
            attachment.save()

            NoteOCRRecord.objects.create(
                owner=user,
                note=note,
                attachment=attachment,
                engine=ocr_res["engine"],
                confidence=ocr_res["confidence"],
                upgraded_to_vision=ocr_res["upgraded_to_vision"],
                upgrade_reason=ocr_res["upgrade_reason"],
                raw_text=ocr_res["raw_text"],
            )
            sync_note_links(note)
            resolve_dangling_links(note)
    except Exception:
        if saved_file_name and saved_storage is not None:
            try:
                saved_storage.delete(saved_file_name)
            except OSError:
                logger.warning("事务回滚后清理孤儿图片失败: %s", saved_file_name)
        raise

    fresh_note = (
        Note.objects.select_related("category")
        .prefetch_related("tags")
        .get(pk=note.pk)
    )
    ocr_payload = {
        "engine": ocr_res["engine"],
        "confidence": float(ocr_res["confidence"]),
        "upgraded_to_vision": bool(ocr_res["upgraded_to_vision"]),
        "upgrade_reason": ocr_res["upgrade_reason"],
        "attachment_id": attachment.id,
        "image_url": attachment.file.url if attachment.file else "",
        "warning": ocr_res["warning"],
    }
    return fresh_note, ocr_payload


def _get_valid_ocr_record(note: Note, user) -> NoteOCRRecord | None:
    """校验并返回同时具备有效图片附件及物理文件的 NoteOCRRecord。"""
    record = (
        NoteOCRRecord.objects.select_related("attachment")
        .filter(note=note, owner=user)
        .first()
    )
    if record is None:
        return None
    attachment = record.attachment
    if (
        attachment is None
        or not attachment.is_image
        or not attachment.file
        or not attachment.file.name
    ):
        return None
    try:
        if not attachment.file.storage.exists(attachment.file.name):
            return None
    except OSError:
        return None
    return record


def get_note_ocr_info(note: Note, *, user) -> dict[str, Any]:
    """查询指定笔记的原图与 OCR 元数据（无有效原图时统一返回 has_source_image=False）。"""
    record = _get_valid_ocr_record(note, user)
    if record is None:
        return {"has_source_image": False, "ocr": None}
    return {
        "has_source_image": True,
        "ocr": _build_ocr_detail_payload(record),
    }


def reocr_note_with_vision(note: Note, *, user) -> tuple[Note, dict[str, Any]]:
    """使用 Vision LLM 重识关联原图：严格校验原图(400)->Key(503)->上游(502)，并留存 M5 版本快照。"""
    record = _get_valid_ocr_record(note, user)
    if record is None or record.attachment is None:
        raise SourceImageMissingError("当前笔记没有可重识的关联原图")

    attachment = record.attachment
    try:
        with attachment.file.storage.open(attachment.file.name, "rb") as fp:
            image_bytes = fp.read()
    except OSError as exc:
        raise SourceImageMissingError("原图文件无法读取或已丢失") from exc

    if not image_bytes:
        raise SourceImageMissingError("原图文件内容为空，无法重识")

    if not is_ai_configured(user=user):
        raise AIConfigurationError("AI 服务未配置，请先配置 LLM_API_KEY")

    mime_type = attachment.mime_type or "image/png"
    new_content = _run_vision_ocr(image_bytes, mime_type, user=user)

    with transaction.atomic():
        locked_note = Note.objects.select_for_update().get(
            pk=note.pk,
            owner=user,
            is_deleted=False,
        )
        old_title_norm = (locked_note.title or "").strip() or DEFAULT_NOTE_TITLE
        old_content = locked_note.content or ""
        old_content_hash = compute_note_content_hash(old_title_norm, old_content)

        locked_note.content = new_content
        locked_note.save()

        record_note_version_on_update(
            locked_note,
            old_title=old_title_norm,
            old_content=old_content,
            old_content_hash=old_content_hash,
            change_summary="AI 高精度重识",
        )

        locked_record = NoteOCRRecord.objects.select_for_update().get(pk=record.pk)
        locked_record.engine = OCREngine.VISION_LLM
        locked_record.confidence = 1.0
        locked_record.upgraded_to_vision = True
        locked_record.upgrade_reason = "manual_reocr"
        locked_record.raw_text = new_content
        locked_record.save(
            update_fields=[
                "engine",
                "confidence",
                "upgraded_to_vision",
                "upgrade_reason",
                "raw_text",
                "updated_at",
            ]
        )

        sync_note_links(locked_note)
        resolve_dangling_links(locked_note)

    fresh_note = (
        Note.objects.select_related("category")
        .prefetch_related("tags")
        .get(pk=note.pk)
    )
    fresh_record = NoteOCRRecord.objects.select_related("attachment").get(pk=record.pk)
    return fresh_note, _build_ocr_detail_payload(fresh_record)
