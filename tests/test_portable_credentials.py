from __future__ import annotations

import pytest

from netconsole.core.portable_credentials import (
    decrypt_portable_data,
    encrypt_portable_data,
)


PASSWORD = "跨环境-包密码-2026"
AAD = b"netconsole-site-package:site-a:device-credentials:v1"
PAYLOAD = b'{"device_uuid":"device-a","password":"fixture-secret"}'


def test_portable_credentials_use_random_salt_and_nonce() -> None:
    first = encrypt_portable_data(PAYLOAD, PASSWORD, AAD)
    second = encrypt_portable_data(PAYLOAD, PASSWORD, AAD)

    assert first != second
    assert PAYLOAD not in first
    assert decrypt_portable_data(first, PASSWORD, AAD) == PAYLOAD
    assert decrypt_portable_data(second, PASSWORD, AAD) == PAYLOAD


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("wrong-password", "包密码错误"),
        ("", "包密码至少需要 8 个字符"),
        ("1234567", "包密码至少需要 8 个字符"),
        ("x" * 4097, "包密码长度不能超过 4096 个字符"),
    ],
)
def test_portable_credentials_reject_invalid_passwords(password: str, message: str) -> None:
    encrypted = encrypt_portable_data(PAYLOAD, PASSWORD, AAD)
    if password == "wrong-password":
        with pytest.raises(ValueError, match="包密码错误或凭据封装已损坏"):
            decrypt_portable_data(encrypted, password, AAD)
    else:
        with pytest.raises(ValueError, match=message):
            decrypt_portable_data(encrypted, password, AAD)


@pytest.mark.parametrize("offset", [0, 7, 8, 23, 24, -1])
def test_portable_credentials_reject_header_or_ciphertext_tampering(offset: int) -> None:
    encrypted = bytearray(encrypt_portable_data(PAYLOAD, PASSWORD, AAD))
    encrypted[offset] ^= 0x01

    with pytest.raises(ValueError):
        decrypt_portable_data(bytes(encrypted), PASSWORD, AAD)


def test_portable_credentials_bind_package_context_and_target_reencryption() -> None:
    source_envelope = encrypt_portable_data(PAYLOAD, PASSWORD, AAD)
    target_aad = b"netconsole-site-package:site-b:device-credentials:v1"

    with pytest.raises(ValueError):
        decrypt_portable_data(source_envelope, PASSWORD, target_aad)

    target_envelope = encrypt_portable_data(PAYLOAD, PASSWORD, target_aad)
    assert target_envelope != source_envelope
    assert decrypt_portable_data(target_envelope, PASSWORD, target_aad) == PAYLOAD


@pytest.mark.parametrize(
    "malformed",
    [b"", b"NCCRED1", b"NCCRED1" + b"0" * 28, b"NOTCRED" + b"0" * 64],
)
def test_portable_credentials_reject_missing_or_malformed_envelopes(malformed: bytes) -> None:
    with pytest.raises(ValueError):
        decrypt_portable_data(malformed, PASSWORD, AAD)
