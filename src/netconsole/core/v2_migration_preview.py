"""Bounded read-only fingerprints over an already authorized snapshot handle.

This module does not open paths or SQLite connections and cannot publish a
migration. Caller supplies a registered, quiescent read-only snapshot and an
exact, reviewed projection plan; no arbitrary SQL is accepted.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from dataclasses import dataclass

_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_MAX_ROWS = 2_000_000
_MAX_VALUE = 4 * 1024 * 1024
_MAX_ROW = 16 * 1024 * 1024


def _name(name: str) -> str:
    if type(name) is not str or not _IDENTIFIER.fullmatch(name) or name.lower().startswith("sqlite_"):
        raise ValueError("unsupported table/column identifier")
    return '"' + name + '"'


@dataclass(frozen=True, slots=True)
class PreviewPlan:
    table: str
    columns: tuple[str, ...]
    key: tuple[str, ...]
    max_rows: int

    def __post_init__(self) -> None:
        _name(self.table)
        if type(self.columns) is not tuple or not 1 <= len(self.columns) <= 64:
            raise ValueError("explicit bounded projection required")
        if type(self.key) is not tuple or not 1 <= len(self.key) <= 8:
            raise ValueError("explicit bounded stable key required")
        for name in (*self.columns, *self.key):
            _name(name)
        if len({x.lower() for x in self.columns}) != len(self.columns) or len(set(self.key)) != len(self.key):
            raise ValueError("duplicate columns or key")
        if not set(self.key) <= set(self.columns):
            raise ValueError("key must be projected")
        if type(self.max_rows) is not int or not 1 <= self.max_rows <= _MAX_ROWS:
            raise ValueError("preview row bound out of range")


@dataclass(frozen=True, slots=True)
class TableFingerprint:
    table: str
    columns: tuple[str, ...]
    row_count: int
    schema_sha256: str
    projection_sha256: str


def _packed(value):
    kind = type(value)
    if value is None:
        return ["null"]
    if kind is int:
        return ["int", str(value)]
    if kind is float:
        if not math.isfinite(value):
            raise ValueError("nonfinite SQLite value")
        return ["float", value.hex()]
    if kind is str:
        if len(value.encode("utf-8")) > _MAX_VALUE:
            raise ValueError("text value exceeds preview bound")
        return ["text", value]
    if kind is bytes:
        if len(value) > _MAX_VALUE:
            raise ValueError("blob exceeds preview bound")
        return ["blob", base64.b64encode(value).decode("ascii")]
    raise ValueError("unsupported SQLite value type")


def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _check_order(key, previous):
    if any(type(part) not in {int, str} or (type(part) is str and not part.isascii()) for part in key):
        raise ValueError("preview keys must be non-null integers or ASCII strings")
    if previous is None:
        return
    if any(type(now) is not type(old) for now, old in zip(key, previous, strict=True)):
        raise ValueError("inconsistent preview key types")
    if key <= previous:
        raise ValueError("duplicate or unsorted preview key")


def fingerprint_table(connection, plan: PreviewPlan) -> TableFingerprint:
    if type(plan) is not PreviewPlan:
        raise ValueError("explicit typed migration preview required")
    if connection.execute("PRAGMA query_only").fetchone()[0] != 1:
        raise ValueError("migration preview requires a query-only handle")
    record = connection.execute(
        "SELECT sql FROM main.sqlite_schema WHERE type = 'table' AND name = ?",
        (plan.table,),
    ).fetchone()
    # Read and classify existing DDL tokens; this code executes no DDL.
    if record is None or type(record[0]) is not str or record[0].upper().split(None, 2)[:2] != ["CREATE", "TABLE"]:
        raise ValueError("ordinary legacy table not found")
    schema = hashlib.sha256(b"netconsole:v2:legacy-table-ddl:v1\0" + record[0].encode("utf-8"))
    digest = hashlib.sha256(b"netconsole:v2:typed-projection:v1\0" + _json([plan.columns, plan.key]))
    projected = ", ".join(map(_name, plan.columns))
    order = ", ".join(_name(x) + " COLLATE BINARY" for x in plan.key)
    # Quoted SQLite names can be interpreted as string literals if absent.
    # Verify the selected table declares each name, using zero-row metadata.
    table_sql = "main." + _name(plan.table)
    column_info = connection.execute("SELECT * FROM " + table_sql + " LIMIT 0").description
    if not set(plan.columns) <= {x[0] for x in column_info}:
        raise ValueError("projection contains an unknown column")
    cursor = connection.execute(
        f"SELECT {projected} FROM {table_sql} ORDER BY {order} LIMIT ?",
        (plan.max_rows + 1,),
    )
    positions = tuple(plan.columns.index(x) for x in plan.key)
    count = 0
    previous = None
    for row in cursor:
        if count == plan.max_rows:
            raise ValueError("table exceeds approved preview row bound")
        key = tuple(row[i] for i in positions)
        _check_order(key, previous)
        if sum(len(x) for x in row if type(x) in {str, bytes}) > _MAX_ROW:
            raise ValueError("row exceeds preview bound")
        packed = _json([_packed(x) for x in row])
        if len(packed) > _MAX_ROW:
            raise ValueError("encoded row exceeds preview bound")
        digest.update(len(packed).to_bytes(8, "big"))
        digest.update(packed)
        previous = key
        count += 1
    return TableFingerprint(plan.table, plan.columns, count, schema.hexdigest(), digest.hexdigest())
