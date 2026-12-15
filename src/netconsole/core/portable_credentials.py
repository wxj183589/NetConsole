from __future__ import annotations

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


_MAGIC = b"NCCRED1"
_SALT_BYTES = 16
_NONCE_BYTES = 12
_KEY_BYTES = 32
_MIN_PASSWORD_LENGTH = 8
_MAX_PASSWORD_LENGTH = 4096


def encrypt_portable_data(data: bytes, password: str, associated_data: bytes) -> bytes:
    normalized = _password_bytes(password)
    salt = os.urandom(_SALT_BYTES)
    nonce = os.urandom(_NONCE_BYTES)
    key = _derive_key(normalized, salt)
    ciphertext = AESGCM(key).encrypt(nonce, data, associated_data)
    return _MAGIC + salt + nonce + ciphertext


def decrypt_portable_data(data: bytes, password: str, associated_data: bytes) -> bytes:
    normalized = _password_bytes(password)
    header_size = len(_MAGIC) + _SALT_BYTES + _NONCE_BYTES
    if len(data) <= header_size or not data.startswith(_MAGIC):
        raise ValueError("凭据封装格式无效")
    salt_start = len(_MAGIC)
    nonce_start = salt_start + _SALT_BYTES
    salt = data[salt_start:nonce_start]
    nonce = data[nonce_start:header_size]
    key = _derive_key(normalized, salt)
    try:
        return AESGCM(key).decrypt(nonce, data[header_size:], associated_data)
    except InvalidTag as exc:
        raise ValueError("包密码错误或凭据封装已损坏") from exc


def _password_bytes(password: str) -> bytes:
    value = str(password or "")
    if len(value) < _MIN_PASSWORD_LENGTH:
        raise ValueError("包密码至少需要 8 个字符")
    if len(value) > _MAX_PASSWORD_LENGTH:
        raise ValueError("包密码长度不能超过 4096 个字符")
    return value.encode("utf-8")


def _derive_key(password: bytes, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=_KEY_BYTES, n=2**14, r=8, p=1).derive(password)


__all__ = ["decrypt_portable_data", "encrypt_portable_data"]
