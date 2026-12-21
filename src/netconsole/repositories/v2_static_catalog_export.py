"""Read-only schema-3 Static export from an already authorized Catalog scope."""

from __future__ import annotations

from contextlib import closing
import json

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories.v2_integer_catalog import CatalogReadScope
from netconsole.repositories.v2_integer_foundation import (
    _STATIC_EXPORT_BYTES,
    _STATIC_EXPORT_LIMIT,
    _STATIC_EXPORT_PROJECTIONS,
    _STATIC_RAIL_PROJECTIONS,
    _STATIC_SITE_PROJECTIONS,
    _SCHEMA_VERSION,
)


def export_static_catalog(scope: CatalogReadScope, *, site_id: int) -> bytes:
    """Produce the complete schema-3 Static payload without writing to scope.

    The caller must supply an active result of ``open_pinned_catalog_scope``;
    this seam does not discover, enroll, or select a site. Raw, Facts, Tasks,
    History, credentials, and every non-Static table are intentionally absent.
    """
    requested_site_id = require_id(site_id)
    if getattr(scope, "site_id", None) != requested_site_id:
        raise ValueError("Static export scope belongs to a different site")
    active = getattr(scope, "active", None)
    if not callable(active) or not active():
        raise ValueError("Static export Catalog scope is no longer active")
    opener = getattr(scope, "_open", None)
    if not callable(opener):
        raise ValueError("an authorized read-only Catalog scope is required")

    records: dict[str, list[dict[str, object]]] = {}
    remaining = _STATIC_EXPORT_LIMIT
    with closing(opener("static")) as connection:
        connection.execute("PRAGMA query_only=ON")
        if connection.execute("PRAGMA query_only").fetchone() != (1,):
            raise ValueError("Static export requires a read-only Catalog connection")
        connection.execute("BEGIN")
        if connection.execute(
            "SELECT site_id,domain,version FROM site_meta"
        ).fetchall() != [(requested_site_id, "static", _SCHEMA_VERSION)]:
            raise ValueError("Static export scope has an unexpected site identity")
        for table, columns, integer_ids in (
            _STATIC_EXPORT_PROJECTIONS + _STATIC_RAIL_PROJECTIONS + _STATIC_SITE_PROJECTIONS
        ):
            order_by = ",".join(columns) if table == "fit_ap_segments" else columns[0]
            rows = connection.execute(
                f"SELECT {','.join(columns)} FROM {table} ORDER BY {order_by} LIMIT ?",
                (remaining + 1,),
            ).fetchall()
            if len(rows) > remaining:
                raise ValueError("Static snapshot exceeds its total record limit")
            remaining -= len(rows)
            items = []
            for row in rows:
                item = dict(zip(columns, row, strict=True))
                for index in integer_ids:
                    if row[index] is not None:
                        item[columns[index]] = encode_id(row[index])
                if table == "devices":
                    item["retired"] = bool(item["retired"])
                items.append(item)
            records[table] = items

    payload = {
        "kind": "netconsole-v2-static-snapshot",
        "schema": 3,
        "site_id": encode_id(requested_site_id),
        "records": records,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(raw) > _STATIC_EXPORT_BYTES:
        raise ValueError("Static snapshot exceeds its byte limit")
    preflight_static_snapshot(raw, expected_site_id=requested_site_id)
    return raw


__all__ = ["export_static_catalog"]
