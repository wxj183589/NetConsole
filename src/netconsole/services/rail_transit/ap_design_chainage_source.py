"""Preserve an explicit mileage system from historical workbook sections."""

import re
import unicodedata


_PREFIXED_DISTANCE = re.compile(r"([A-Z]*DK)-?\d+(?:\+\d+(?:\.\d+)?|\.\d+)?\Z")


def _prefix(value: object) -> str:
    if not isinstance(value, str):
        return ""
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).upper()
    match = _PREFIXED_DISTANCE.fullmatch(compact)
    return match[1] if match else ""


def preserve_legacy_auxiliary_chainage(points: list[dict], title: str, rows: list[list]) -> None:
    """Derive prefix only from a named origin or a point's explicit source chainage cell."""
    header = next((row for row in rows if row and row[0] == "里程" and "AP编号" in row), None)
    if header is None:
        return
    header_number = rows.index(header) + 1
    by_row = {point["source_row"]: point for point in points
              if point.get("source_sheet") == title and point.get("auxiliary_id")}
    segment_origin: tuple[str, int, str] | None = None
    for row_number, row in enumerate(rows[header_number:], header_number + 1):
        if not row:
            continue
        value = row[0]
        description = row[1] if len(row) > 1 and isinstance(row[1], str) else ""
        if "设计终点" in description:
            segment_origin = None
        point = by_row.get(row_number)
        prefix = _prefix(value)
        if point is None:
            if "设计起点" in description:
                segment_origin = (prefix, row_number, value) if prefix else None
            elif isinstance(value, str) and not prefix and not any(item is not None for item in row[1:]):
                segment_origin = None
            continue
        evidence = (prefix, row_number, value) if prefix else segment_origin
        if evidence is not None:
            point["chainage_prefix"], origin_row, marker = evidence
            point["chainage_prefix_source"] = {"sheet": title, "cell": f"A{origin_row}", "raw": marker}
