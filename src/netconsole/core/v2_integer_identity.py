"""Fresh V2 identities. No legacy identity translations."""

from dataclasses import dataclass

SQLITE_MAX_ID = (1 << 63) - 1
JSON_MAX_SAFE_ID = (1 << 53) - 1


def require_id(value: object) -> int:
    if type(value) is not int or not 1 <= value <= SQLITE_MAX_ID:
        raise ValueError("expected a positive SQLite integer ID")
    return value


def encode_id(value: int) -> int | str:
    """Keep ordinary IDs numeric and larger ones exact in JavaScript."""
    value = require_id(value)
    return value if value <= JSON_MAX_SAFE_ID else str(value)


def decode_id(value: object) -> int:
    if type(value) is int and value <= JSON_MAX_SAFE_ID:
        return require_id(value)
    if type(value) is str and 16 <= len(value) <= 19 and value.isascii() and value.isdecimal():
        parsed = int(value)
        if str(parsed) == value and parsed > JSON_MAX_SAFE_ID:
            return require_id(parsed)
    raise ValueError("noncanonical V2 wire ID")


@dataclass(frozen=True, slots=True)
class SourceDeviceKey:
    """An incoming device number has meaning only in one source generation."""

    source_id: int
    generation_id: int
    local_device_id: int

    def __post_init__(self) -> None:
        for value in (self.source_id, self.generation_id, self.local_device_id):
            require_id(value)
