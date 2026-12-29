"""Native FIT-AP point fields shared by the Catalog and Static snapshot."""

import re

from netconsole.utils.mileage import TRACK_MILEAGE_PREFIXES

MAX_POINT_MILEAGE_LENGTH = 64
MAX_POINT_LOCATION_NOTE_LENGTH = 2000
FIT_AP_POINT_DIRECTIONS = ("UP", "DOWN")

_POINT_MILEAGE = re.compile(
    r"(?:(?P<prefix>[A-Z]+)?(?P<km>[0-9]+)\+)?(?P<meters>[0-9]+)(?:\.(?P<fraction>[0-9]+))?",
)


def _normalize_point_mileage(value: str) -> str:
    match = _POINT_MILEAGE.fullmatch(value.strip().replace(" ", "").upper())
    if match is None:
        raise ValueError("FIT-AP mileage must be metres or kilometre-plus-metres")
    prefix = match["prefix"] or "K"
    if prefix != "K" and prefix not in TRACK_MILEAGE_PREFIXES:
        raise ValueError("unknown FIT-AP mileage prefix")
    carry, metres = divmod(int(match["meters"]), 1000)
    kilometre = int(match["km"] or 0) + carry
    fraction = (match["fraction"] or "").rstrip("0")
    canonical = f"{prefix}{kilometre}+{metres:03d}"
    if fraction:
        canonical += f".{fraction}"
    if len(canonical) > MAX_POINT_MILEAGE_LENGTH:
        raise ValueError("FIT-AP mileage exceeds its length limit")
    return canonical


def validate_fit_ap_point_fields(fields: object) -> dict[str, str | None]:
    """Normalize a patch. An explicit null clears only the supplied field."""
    if type(fields) is not dict or not fields or set(fields) - {"mileage", "location_note", "direction"}:
        raise ValueError("expected a FIT-AP mileage, location note, or direction patch")
    result = {}
    for key, value in fields.items():
        if value is None:
            result[key] = None
            continue
        if key == "direction":
            if type(value) is not str or value not in FIT_AP_POINT_DIRECTIONS:
                raise ValueError("invalid FIT-AP point direction")
            result[key] = value
            continue
        limit = MAX_POINT_MILEAGE_LENGTH if key == "mileage" else MAX_POINT_LOCATION_NOTE_LENGTH
        if type(value) is not str or len(value) > limit or "\0" in value or not value.strip():
            raise ValueError("invalid FIT-AP point text")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("invalid FIT-AP point text") from exc
        result[key] = _normalize_point_mileage(value) if key == "mileage" else value.strip()
    return result
