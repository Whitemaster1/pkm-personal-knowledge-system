"""用户敏感密钥的零依赖对称加密与脱敏工具（纯 Python 标准库）。"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets

from django.conf import settings

_TOKEN_PREFIX = "enc:v1:"
_NONCE_SIZE = 16
_MAC_SIZE = 32
_HKDF_SALT = b"pkm.user_ai_config.hkdf.v1"
_ENC_INFO = b"pkm-user-ai-secret-enc-v1"
_MAC_INFO = b"pkm-user-ai-secret-mac-v1"


def _derive_keys() -> tuple[bytes, bytes]:
    """基于 Django SECRET_KEY 动态使用 HKDF-SHA256 域分离派生加密密钥与 MAC 密钥。"""
    secret = str(getattr(settings, "SECRET_KEY", "") or "")
    if not secret:
        raise ValueError("Django SECRET_KEY 未配置，无法执行密钥加解密")

    prk = hmac.new(_HKDF_SALT, secret.encode("utf-8"), hashlib.sha256).digest()
    enc_key = hmac.new(prk, _ENC_INFO + b"\x01", hashlib.sha256).digest()
    mac_key = hmac.new(prk, _MAC_INFO + b"\x01", hashlib.sha256).digest()
    return enc_key, mac_key


def _ctr_keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    """生成基于 SHA-256 CTR 模式的密钥流。"""
    blocks: list[bytes] = []
    produced = 0
    counter = 0
    while produced < length:
        block = hashlib.sha256(
            enc_key + nonce + counter.to_bytes(4, "big")
        ).digest()
        blocks.append(block)
        produced += len(block)
        counter += 1
    return b"".join(blocks)[:length]


def _xor_bytes(data: bytes, keystream: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, keystream, strict=True))


def encrypt_secret(plaintext: str) -> str:
    """使用 16B 随机 Nonce + SHA-256 CTR + HMAC-SHA256 加密明文密钥，空串返回空串。"""
    if not isinstance(plaintext, str):
        raise ValueError("明文密钥必须为字符串")

    cleaned = plaintext.strip()
    if not cleaned:
        return ""

    enc_key, mac_key = _derive_keys()
    nonce = secrets.token_bytes(_NONCE_SIZE)
    plain_bytes = cleaned.encode("utf-8")
    keystream = _ctr_keystream(enc_key, nonce, len(plain_bytes))
    ciphertext = _xor_bytes(plain_bytes, keystream)

    mac = hmac.new(
        mac_key,
        _TOKEN_PREFIX.encode("ascii") + nonce + ciphertext,
        hashlib.sha256,
    ).digest()

    payload_b64 = base64.urlsafe_b64encode(nonce + ciphertext + mac).decode("ascii")
    return f"{_TOKEN_PREFIX}{payload_b64}"


def decrypt_secret(token: str) -> str:
    """校验 MAC 并解密 enc:v1 密文，空串返回空串，格式非法或被篡改时抛出 ValueError。"""
    if not isinstance(token, str):
        raise ValueError("密文必须为字符串")

    cleaned = token.strip()
    if not cleaned:
        return ""

    if not cleaned.startswith(_TOKEN_PREFIX):
        raise ValueError("密文格式非法：缺少有效版本前缀")

    payload_b64 = cleaned[len(_TOKEN_PREFIX) :]
    if not payload_b64:
        raise ValueError("密文格式非法：内容为空")

    try:
        raw = base64.b64decode(
            payload_b64.encode("ascii"),
            altchars=b"-_",
            validate=True,
        )
    except (binascii.Error, UnicodeEncodeError) as exc:
        raise ValueError("密文 Base64 解码失败") from exc

    if len(raw) < _NONCE_SIZE + _MAC_SIZE + 1:
        raise ValueError("密文长度非法")

    nonce = raw[:_NONCE_SIZE]
    ciphertext = raw[_NONCE_SIZE:-_MAC_SIZE]
    actual_mac = raw[-_MAC_SIZE:]

    enc_key, mac_key = _derive_keys()
    expected_mac = hmac.new(
        mac_key,
        _TOKEN_PREFIX.encode("ascii") + nonce + ciphertext,
        hashlib.sha256,
    ).digest()

    if not hmac.compare_digest(expected_mac, actual_mac):
        raise ValueError("密文完整性校验失败")

    keystream = _ctr_keystream(enc_key, nonce, len(ciphertext))
    plain_bytes = _xor_bytes(ciphertext, keystream)
    try:
        return plain_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("密文 UTF-8 解码失败") from exc


def mask_secret(plaintext: str | None) -> str:
    """对明文密钥进行脱敏展示，严禁泄露完整密钥。"""
    if plaintext is None:
        return ""
    if not isinstance(plaintext, str):
        raise ValueError("密钥必须为字符串")

    cleaned = plaintext.strip()
    if not cleaned:
        return ""
    if len(cleaned) >= 8:
        return f"{cleaned[:3]}****{cleaned[-4:]}"
    return f"****{cleaned[-1]}"
