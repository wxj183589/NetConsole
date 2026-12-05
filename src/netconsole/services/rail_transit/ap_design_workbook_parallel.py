"""Read parallel, independently numbered tracks in historical auxiliary tables."""

import re

from netconsole.utils.mileage import parse_mileage_to_meters


_HEADER = (
    "左线里程", "车站", "距上个ap(米)", "数量", "ap编号", "轨旁ap归属区间",
    "右线里程", "车站", "距上个ap(米)", "数量", "ap编号", "备注",
)
_CODE = re.compile(r"[A-Za-z][A-Za-z0-9._-]*-\d+")
_STATION = re.compile(r"\d+[.．、]\s*\S+")


def _header_cell(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).casefold().replace("（", "(").replace("）", ")")


def _value_at(row: list, index: int):
    return row[index] if len(row) > index else None


def read_parallel_auxiliary_rows(rows: list[list], *, include_unnumbered: bool = False) -> list[dict] | None:
    """Return separately numbered left/right points when both header bands are present."""
    header_index = next((
        index for index, row in enumerate(rows)
        if tuple(_header_cell(value) for value in row[:len(_HEADER)]) == _HEADER
    ), None)
    if header_index is None:
        return None

    points = []
    for side, columns in (("left", (0, 1, 2, 3, 4, 5)), ("right", (6, 7, 8, 9, 10, None))):
        mileage_col, station_col, distance_col, quantity_col, code_col, owner_col = columns
        station = ""
        for number, row in enumerate(rows[header_index + 1:], start=header_index + 2):
            station_value = str(_value_at(row, station_col) or "").strip()
            if _STATION.fullmatch(station_value):
                station = station_value
            code = str(_value_at(row, code_col) or "").strip()
            mileage = parse_mileage_to_meters(_value_at(row, mileage_col))
            quantity = _value_at(row, quantity_col)
            has_quantity = type(quantity) in (int, float) and quantity > 0
            if not _CODE.fullmatch(code) and not (include_unnumbered and not code and mileage is not None and has_quantity):
                continue
            distance = _value_at(row, distance_col)
            owner = _value_at(row, owner_col) if owner_col is not None else None
            item = {
                "source_row": number, "code": code, "side": side, "direction": "not_applicable",
                "mileage_m": mileage, "remark": str(_value_at(row, 11) or "").strip(),
                "source_station_label": station,
            }
            if type(quantity) in (int, float):
                item["quantity"] = quantity
            if owner or station:
                item["original_interval_label"] = str(owner or station).strip()
            if owner:
                item["source_owner_label"] = str(owner).strip()
            if distance is not None:
                item["distance_to_prev_m"] = parse_mileage_to_meters(distance)
                item["source_extra_fields"] = {"距上个AP(米)": distance}
            points.append(item)
    return points
