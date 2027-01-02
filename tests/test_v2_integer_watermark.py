"""Pure tests for the independently witnessed V2 integer watermark."""

from hashlib import sha256

import pytest

from netconsole.core.v2_integer_watermark import (
    IntegerWatermarkState,
    IntegerWatermarkWitness,
    StaleWatermarkError,
    UntrustedWatermarkError,
    WatermarkAction,
    WatermarkExhaustedError,
    decode_trusted_watermark_witness,
    decide_and_advance,
    encode_watermark_witness,
    watermark_witness_sha256,
)
from netconsole.core.v2_integer_identity import JSON_MAX_SAFE_ID, SQLITE_MAX_ID


def _witness(*, site_id: int = 9, generation: int = 1, high_watermark: int = 0) -> tuple[bytes, str]:
    value = IntegerWatermarkWitness(site_id, generation, high_watermark)
    raw = encode_watermark_witness(value)
    return raw, watermark_witness_sha256(value)


def test_trusted_witness_is_canonical_and_site_bound() -> None:
    raw, digest = _witness(high_watermark=JSON_MAX_SAFE_ID + 1)
    assert decode_trusted_watermark_witness(raw, expected_sha256=digest, expected_site_id=9) == (
        IntegerWatermarkWitness(9, 1, JSON_MAX_SAFE_ID + 1)
    )
    with pytest.raises(UntrustedWatermarkError, match="SHA-256"):
        decode_trusted_watermark_witness(raw[:-1] + b" ", expected_sha256=digest, expected_site_id=9)
    with pytest.raises(UntrustedWatermarkError, match="another site"):
        decode_trusted_watermark_witness(raw, expected_sha256=digest, expected_site_id=10)


def test_matching_witness_advances_without_reusing_a_site_local_id() -> None:
    current = IntegerWatermarkState(9, 1, 0)
    raw, digest = _witness()
    first = decide_and_advance(current, raw, expected_sha256=digest)
    assert (first.action, first.allocated_id, first.next_state.high_watermark) == (
        WatermarkAction.ADVANCE,
        1,
        1,
    )

    next_raw, next_digest = _witness(high_watermark=1)
    second = decide_and_advance(first.next_state, next_raw, expected_sha256=next_digest)
    assert second.allocated_id == 2
    with pytest.raises(StaleWatermarkError):
        decide_and_advance(first.next_state, raw, expected_sha256=digest)


def test_ahead_witness_requires_recovery_before_the_next_allocation() -> None:
    current = IntegerWatermarkState(9, 1, 2)
    raw, digest = _witness(high_watermark=7)
    recovery = decide_and_advance(current, raw, expected_sha256=digest)
    assert (recovery.action, recovery.allocated_id, recovery.next_state.high_watermark) == (
        WatermarkAction.RECOVER,
        None,
        7,
    )
    advanced = decide_and_advance(recovery.next_state, raw, expected_sha256=digest)
    assert (advanced.action, advanced.allocated_id) == (WatermarkAction.ADVANCE, 8)


def test_stale_generation_or_high_watermark_is_rejected() -> None:
    current = IntegerWatermarkState(9, 2, 7)
    old_generation, old_generation_digest = _witness(generation=1, high_watermark=8)
    old_high, old_high_digest = _witness(generation=2, high_watermark=6)
    with pytest.raises(StaleWatermarkError):
        decide_and_advance(current, old_generation, expected_sha256=old_generation_digest)
    with pytest.raises(StaleWatermarkError):
        decide_and_advance(current, old_high, expected_sha256=old_high_digest)


def test_invalid_digest_and_integer_exhaustion_fail_closed() -> None:
    raw, _ = _witness()
    with pytest.raises(UntrustedWatermarkError):
        decide_and_advance(IntegerWatermarkState(9, 1), raw, expected_sha256="0" * 64)

    maximum, maximum_digest = _witness(high_watermark=SQLITE_MAX_ID)
    with pytest.raises(WatermarkExhaustedError):
        decide_and_advance(
            IntegerWatermarkState(9, 1, SQLITE_MAX_ID), maximum, expected_sha256=maximum_digest
        )


def test_digest_helper_is_the_digest_of_exact_wire_bytes() -> None:
    value = IntegerWatermarkWitness(9, 3, 4)
    assert watermark_witness_sha256(value) == sha256(encode_watermark_witness(value)).hexdigest()
