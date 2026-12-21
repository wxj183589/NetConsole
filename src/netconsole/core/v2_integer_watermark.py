"""Pure V2 integer watermark decisions backed by an external witness.

The witness is canonical JSON whose SHA-256 must be supplied by an authority
outside the local store.  This module never persists either side of the
decision: callers must commit ``next_state`` and the business write together.
Two locally restorable files are not an independent rollback proof.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
import json

from netconsole.core.v2_integer_identity import (
    SQLITE_MAX_ID,
    decode_id,
    encode_id,
    require_id,
)

MAX_WITNESS_BYTES = 512
_KIND = "netconsole-v2-integer-watermark"
_SCHEMA = 1
_FIELDS = {"generation", "high_watermark", "kind", "schema", "site_id"}


class WatermarkError(ValueError):
    """Base error for rejected watermark evidence or decisions."""


class UntrustedWatermarkError(WatermarkError):
    """The witness is not bound to the supplied independent trust anchor."""


class StaleWatermarkError(WatermarkError):
    """The witness would move a site backwards in generation or ID space."""


class WatermarkExhaustedError(WatermarkError):
    """The site has no remaining positive SQLite integer ID."""


class WatermarkAction(Enum):
    ADVANCE = "ADVANCE"
    RECOVER = "RECOVER"


def _require_high_watermark(value: object) -> int:
    if type(value) is not int or not 0 <= value <= SQLITE_MAX_ID:
        raise ValueError("expected a non-negative SQLite integer watermark")
    return value


def _encode_high_watermark(value: int) -> int | str:
    return 0 if value == 0 else encode_id(value)


def _decode_high_watermark(value: object) -> int:
    if type(value) is int and value == 0:
        return 0
    return _require_high_watermark(decode_id(value))


@dataclass(frozen=True, slots=True)
class IntegerWatermarkState:
    """The locally committed last ID and its external witness generation."""

    site_id: int
    generation: int
    high_watermark: int = 0

    def __post_init__(self) -> None:
        require_id(self.site_id)
        require_id(self.generation)
        _require_high_watermark(self.high_watermark)


@dataclass(frozen=True, slots=True)
class IntegerWatermarkWitness:
    """The bounded, canonical value published by the independent authority."""

    site_id: int
    generation: int
    high_watermark: int = 0

    def __post_init__(self) -> None:
        require_id(self.site_id)
        require_id(self.generation)
        _require_high_watermark(self.high_watermark)


@dataclass(frozen=True, slots=True)
class WatermarkPlan:
    """An immutable decision; applying it remains the caller's atomic write."""

    action: WatermarkAction
    current: IntegerWatermarkState
    witness: IntegerWatermarkWitness
    next_state: IntegerWatermarkState
    allocated_id: int | None

    def __post_init__(self) -> None:
        if type(self.action) is not WatermarkAction:
            raise ValueError("typed watermark action required")
        if type(self.current) is not IntegerWatermarkState or type(self.witness) is not IntegerWatermarkWitness:
            raise ValueError("typed watermark state and witness required")
        if type(self.next_state) is not IntegerWatermarkState or self.next_state.site_id != self.current.site_id:
            raise ValueError("watermark plan has the wrong site")
        if self.action is WatermarkAction.RECOVER:
            if self.allocated_id is not None or self.next_state != IntegerWatermarkState(
                self.witness.site_id, self.witness.generation, self.witness.high_watermark
            ):
                raise ValueError("recovery plans cannot allocate an ID")
        elif (
            type(self.allocated_id) is not int
            or self.allocated_id != self.next_state.high_watermark
            or self.next_state.generation != self.current.generation
            or self.next_state.high_watermark != self.current.high_watermark + 1
        ):
            raise ValueError("advance plan must allocate the next ID")
        else:
            require_id(self.allocated_id)


def encode_watermark_witness(witness: IntegerWatermarkWitness) -> bytes:
    if type(witness) is not IntegerWatermarkWitness:
        raise ValueError("typed integer watermark witness required")
    raw = json.dumps(
        {
            "generation": encode_id(witness.generation),
            "high_watermark": _encode_high_watermark(witness.high_watermark),
            "kind": _KIND,
            "schema": _SCHEMA,
            "site_id": encode_id(witness.site_id),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    if len(raw) > MAX_WITNESS_BYTES:
        raise ValueError("integer watermark witness exceeds its byte limit")
    return raw


def watermark_witness_sha256(witness: IntegerWatermarkWitness) -> str:
    return sha256(encode_watermark_witness(witness)).hexdigest()


def _unique_pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise UntrustedWatermarkError("duplicate integer watermark field")
        result[key] = value
    return result


def _reject_non_integer(value: str) -> None:
    raise ValueError("non-integer value in integer watermark witness")


def _expected_sha256(value: object) -> str:
    if type(value) is not str or len(value) != 64 or not value.isascii() or any(
        char not in "0123456789abcdef" for char in value
    ):
        raise UntrustedWatermarkError("expected a lowercase SHA-256 trust anchor")
    return value


def decode_trusted_watermark_witness(
    raw: bytes, *, expected_sha256: str, expected_site_id: int
) -> IntegerWatermarkWitness:
    """Decode only canonical bytes matching an independently supplied digest."""

    expected_sha256 = _expected_sha256(expected_sha256)
    require_id(expected_site_id)
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_WITNESS_BYTES:
        raise UntrustedWatermarkError("integer watermark witness is outside its byte limit")
    if sha256(raw).hexdigest() != expected_sha256:
        raise UntrustedWatermarkError("integer watermark witness SHA-256 mismatch")
    try:
        body = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_pairs,
            parse_float=_reject_non_integer,
            parse_constant=_reject_non_integer,
        )
    except (UnicodeError, RecursionError, ValueError) as exc:
        if isinstance(exc, UntrustedWatermarkError):
            raise
        raise UntrustedWatermarkError("invalid integer watermark witness JSON") from exc
    if (
        type(body) is not dict
        or set(body) != _FIELDS
        or body["kind"] != _KIND
        or type(body["schema"]) is not int
        or body["schema"] != _SCHEMA
    ):
        raise UntrustedWatermarkError("unrecognized integer watermark witness contract")
    try:
        witness = IntegerWatermarkWitness(
            decode_id(body["site_id"]),
            decode_id(body["generation"]),
            _decode_high_watermark(body["high_watermark"]),
        )
    except (TypeError, ValueError) as exc:
        raise UntrustedWatermarkError("invalid integer watermark witness values") from exc
    if witness.site_id != expected_site_id:
        raise UntrustedWatermarkError("integer watermark witness belongs to another site")
    if encode_watermark_witness(witness) != raw:
        raise UntrustedWatermarkError("integer watermark witness is not canonical")
    return witness


def decide_and_advance(
    current: IntegerWatermarkState, raw_witness: bytes, *, expected_sha256: str
) -> WatermarkPlan:
    """Plan one safe ID or an isolated recovery step without mutating storage.

    A witness that is ahead of local state yields ``RECOVER`` only.  The caller
    must persist that returned state before requesting a later ``ADVANCE``.
    """

    if type(current) is not IntegerWatermarkState:
        raise ValueError("typed integer watermark state required")
    witness = decode_trusted_watermark_witness(
        raw_witness, expected_sha256=expected_sha256, expected_site_id=current.site_id
    )
    if witness.generation < current.generation or witness.high_watermark < current.high_watermark:
        raise StaleWatermarkError("integer watermark witness is stale")
    if witness.generation > current.generation or witness.high_watermark > current.high_watermark:
        return WatermarkPlan(
            WatermarkAction.RECOVER,
            current,
            witness,
            IntegerWatermarkState(witness.site_id, witness.generation, witness.high_watermark),
            None,
        )
    if current.high_watermark == SQLITE_MAX_ID:
        raise WatermarkExhaustedError("site-local integer IDs are exhausted")
    next_state = IntegerWatermarkState(
        current.site_id, current.generation, current.high_watermark + 1
    )
    return WatermarkPlan(WatermarkAction.ADVANCE, current, witness, next_state, next_state.high_watermark)
