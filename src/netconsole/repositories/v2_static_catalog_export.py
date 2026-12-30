"""Read-only Static export from an already authorized Catalog scope."""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
import json
import sqlite3

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories.v2_integer_catalog import CatalogReadScope
from netconsole.repositories.v2_persistent_device_replacement import (
    DEVICE_REPLACEMENT_PROJECTIONS, replacement_schema_present,
)
from netconsole.repositories.v2_persistent_unattended_plan import (
    _STATIC_UNATTENDED_AC_PROJECTION, _STATIC_UNATTENDED_PLAN_PROJECTIONS, _STATIC_UNATTENDED_MESH_PROJECTION,
    DEDICATED_PLAN_TABLE, _STATIC_UNATTENDED_DEDICATED_PROJECTION, _STATIC_UNATTENDED_SWITCH_PROJECTION,
    _STATIC_UNATTENDED_GENERATION_PROJECTION, _STATIC_UNATTENDED_RADIO_PROJECTION, _radio_plan_schema_present,
    _ac_plan_schema_present, _dedicated_plan_schema_present, _plan_generation_schema_present, _switch_plan_schema_present,
    _unattended_schema_present, _read_plan,
)
from netconsole.core.v2_static_snapshot_validation import (
    AC_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA, FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA,
    DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_CONTROLLER_HISTORY_SNAPSHOT_SCHEMA, FIT_AP_MAC_PERIOD_SNAPSHOT_SCHEMA,
    DEVICE_ORGANIZATION_PERIOD_SNAPSHOT_SCHEMA, MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA,
    MANAGEMENT_ADDRESS_ROLE_SWAP_SNAPSHOT_SCHEMA, MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA,
    PLAN_GENERATION_SNAPSHOT_SCHEMA, SWITCH_UNATTENDED_SNAPSHOT_SCHEMA, VEHICLE_OPERATING_SCOPE_FIELDS,
    VEHICLE_OPERATING_SCOPE_SNAPSHOT_SCHEMA,
)
from netconsole.repositories.v2_persistent_device_organization_periods import (
    DEVICE_ORGANIZATION_PERIOD_PROJECTIONS, device_organization_period_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_controller_history import (
    FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS, fit_ap_controller_history_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
    FIT_AP_MAC_PERIOD_PROJECTIONS, fit_ap_mac_period_schema_present,
)
from netconsole.repositories.v2_persistent_management_address import (
    MANAGEMENT_ADDRESS_PERIOD_PROJECTIONS, MANAGEMENT_ADDRESS_ROLE_SWAP_PROJECTIONS,
    management_address_period_schema_present, management_address_role_swap_schema_present,
)
from netconsole.repositories.v2_integer_foundation import (
    fit_ap_point_metadata_projections, fit_ap_point_metadata_schema,
    VEHICLE_OPERATING_SCOPE_PROJECTIONS, vehicle_operating_scope_schema_present,
    _STATIC_COLLECTION_PROJECTIONS, _STATIC_METADATA_PROJECTIONS, _DEVICE_METADATA_DDL, _STATIC_ORG_RETIREMENT_PROJECTIONS,
    _STATIC_ENGINEERING_PROJECTIONS, _verify_org_retirement_schema, _verify_exact_table,
    _DEVICE_ENGINEERING_REASON_DDL, _STATIC_ENGINEERING_REASON_PROJECTIONS,
    _STATIC_VEHICLE_ASSIGNMENT_PROJECTIONS, _verify_vehicle_assignment_schema,
    _STATIC_EXPORT_BYTES,
    _STATIC_EXPORT_LIMIT,
    _STATIC_EXPORT_PROJECTIONS,
    _STATIC_FIT_AP_ASSIGNMENT_PROJECTION, _fit_ap_assignment_schema_present,
    _STATIC_FIT_AP_SEGMENT_PERIOD_PROJECTION, fit_ap_segment_period_schema_present,
    _STATIC_RAIL_PROJECTIONS,
    _STATIC_SITE_PROJECTIONS,
    _SCHEMA_VERSION,
)


# The schema-3/4/5 projections contain at most one 255-character text field
# plus small enums and IDs per row. Leave room for UTF-8 and SQLite overhead.
_MAX_STATIC_ROW_BYTES = 8 * 1024


def export_static_catalog(scope: CatalogReadScope, *, site_id: int) -> bytes:
    """Produce the complete Static payload without writing to scope.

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

    output = BytesIO()
    remaining = _STATIC_EXPORT_LIMIT

    def append(data: bytes) -> None:
        if output.tell() + len(data) > _STATIC_EXPORT_BYTES:
            raise ValueError("Static snapshot exceeds its byte limit")
        output.write(data)

    def canonical(value: object) -> bytes:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")

    # Emit the same sorted-key JSON as before, without accumulating every row.
    try:
        with closing(opener("static")) as connection:
            # Reject giant individual SQLite values before Python copies them.
            # Do not raise a stricter limit already imposed by the opener.
            length_limit = sqlite3.SQLITE_LIMIT_LENGTH
            maximum_row = min(connection.getlimit(length_limit), _MAX_STATIC_ROW_BYTES, _STATIC_EXPORT_BYTES)
            connection.setlimit(length_limit, maximum_row)
            connection.execute("PRAGMA query_only=ON")
            if connection.execute("PRAGMA query_only").fetchone() != (1,):
                raise ValueError("Static export requires a read-only Catalog connection")
            connection.execute("BEGIN")
            if connection.execute(
                "SELECT site_id,domain,version FROM site_meta LIMIT 2"
            ).fetchall() != [(requested_site_id, "static", _SCHEMA_VERSION)]:
                raise ValueError("Static export scope has an unexpected site identity")
            include_collection_config = connection.execute(
                "SELECT 1 FROM syslog_settings WHERE site_id=? LIMIT 1", (requested_site_id,)
            ).fetchone() is not None
            include_device_metadata = connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_metadata'"
            ).fetchone() is not None
            if include_device_metadata:
                if not include_collection_config:
                    raise ValueError("device metadata snapshot requires initialized V2 site configuration")
                _verify_exact_table(connection,"device_metadata",_DEVICE_METADATA_DDL,"Static device metadata")
            include_organization_retirement = connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'"
            ).fetchone() is not None
            if include_organization_retirement:
                if not include_device_metadata:
                    raise ValueError("organization retirement requires schema-6 complete Static export")
                _verify_org_retirement_schema(connection)
            include_unattended_plan=_unattended_schema_present(connection)
            include_unattended_mesh=include_unattended_plan and connection.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone() is not None
            include_unattended_ac = _ac_plan_schema_present(connection)
            include_unattended_switch = _switch_plan_schema_present(connection)
            include_unattended_dedicated = _dedicated_plan_schema_present(connection)
            include_plan_generation = _plan_generation_schema_present(connection)
            include_radio_plan = _radio_plan_schema_present(connection)
            if include_unattended_plan:
                if not include_collection_config:
                    raise ValueError("unattended plan requires initialized V2 collection configuration")
                _read_plan(connection,requested_site_id,present=True)
            include_device_engineering = connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_attributes'"
            ).fetchone() is not None
            if include_device_engineering:
                from netconsole.repositories.v2_integer_foundation import _DEVICE_ENGINEERING_DDL
                _verify_exact_table(connection,"device_engineering_attributes",_DEVICE_ENGINEERING_DDL,"Static device engineering attributes")
            include_vehicle_assignments = connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'"
            ).fetchone() is not None
            if include_vehicle_assignments:
                _verify_vehicle_assignment_schema(connection)
            include_replacements = replacement_schema_present(connection)
            include_fit_ap_assignment = _fit_ap_assignment_schema_present(connection)
            include_fit_ap_segment_periods = fit_ap_segment_period_schema_present(connection)
            include_address_periods = management_address_period_schema_present(connection)
            include_address_role_swaps = management_address_role_swap_schema_present(connection)
            point_schema = fit_ap_point_metadata_schema(connection)
            include_vehicle_scope = vehicle_operating_scope_schema_present(connection)
            include_device_org_periods = device_organization_period_schema_present(connection)
            include_controller_history = fit_ap_controller_history_schema_present(connection)
            include_mac_periods = fit_ap_mac_period_schema_present(connection)
            include_engineering_reasons = (
                include_replacements or include_unattended_ac or include_fit_ap_assignment or include_unattended_switch
                or include_fit_ap_segment_periods or include_address_periods or point_schema
            ) and connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_reasons'"
            ).fetchone() is not None
            if include_engineering_reasons:
                _verify_exact_table(connection, "device_engineering_reasons", _DEVICE_ENGINEERING_REASON_DDL,
                                    "Static device engineering reasons")
            projections = (
                _STATIC_EXPORT_PROJECTIONS + _STATIC_RAIL_PROJECTIONS + _STATIC_SITE_PROJECTIONS
                + (_STATIC_COLLECTION_PROJECTIONS if include_collection_config else ())
                + (_STATIC_METADATA_PROJECTIONS if include_device_metadata else ())
                + (_STATIC_ORG_RETIREMENT_PROJECTIONS if include_organization_retirement else ())
                + (_STATIC_UNATTENDED_PLAN_PROJECTIONS if include_unattended_plan else ())
                + (_STATIC_UNATTENDED_MESH_PROJECTION if include_unattended_mesh else ())
                + (_STATIC_UNATTENDED_AC_PROJECTION if include_unattended_ac else ())
                + (_STATIC_UNATTENDED_SWITCH_PROJECTION if include_unattended_switch else ())
                + (_STATIC_UNATTENDED_DEDICATED_PROJECTION if include_unattended_dedicated else ())
                + (_STATIC_UNATTENDED_GENERATION_PROJECTION if include_plan_generation else ())
                + (_STATIC_UNATTENDED_RADIO_PROJECTION if include_radio_plan else ())
                + (_STATIC_ENGINEERING_PROJECTIONS if include_device_engineering else ())
                + (_STATIC_VEHICLE_ASSIGNMENT_PROJECTIONS if include_vehicle_assignments else ())
                + (_STATIC_ENGINEERING_REASON_PROJECTIONS if include_engineering_reasons else ())
                + (DEVICE_REPLACEMENT_PROJECTIONS if include_replacements else ())
                + (_STATIC_FIT_AP_ASSIGNMENT_PROJECTION if include_fit_ap_assignment else ())
                + (_STATIC_FIT_AP_SEGMENT_PERIOD_PROJECTION if include_fit_ap_segment_periods else ())
                + (MANAGEMENT_ADDRESS_PERIOD_PROJECTIONS if include_address_periods else ())
                + (MANAGEMENT_ADDRESS_ROLE_SWAP_PROJECTIONS if include_address_role_swaps else ())
                + fit_ap_point_metadata_projections(point_schema)
                + (VEHICLE_OPERATING_SCOPE_PROJECTIONS if include_vehicle_scope else ())
                + (DEVICE_ORGANIZATION_PERIOD_PROJECTIONS if include_device_org_periods else ())
                + (FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS if include_controller_history else ())
                + (FIT_AP_MAC_PERIOD_PROJECTIONS if include_mac_periods else ())
            )
            schema = (point_schema if point_schema else
                      MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA if include_address_periods else
                      FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA if include_fit_ap_segment_periods else
                      SWITCH_UNATTENDED_SNAPSHOT_SCHEMA if include_unattended_switch else
                      FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA if include_fit_ap_assignment else
                      AC_UNATTENDED_SNAPSHOT_SCHEMA if include_unattended_ac else
                      12 if include_replacements else 10 if include_unattended_mesh else 9 if include_vehicle_assignments else
                      8 if include_device_engineering else 7 if include_unattended_plan else 6 if include_organization_retirement else
                      5 if include_device_metadata else 4 if include_collection_config else 3)
            if (include_vehicle_scope or include_device_org_periods or include_controller_history
                    or include_unattended_dedicated or include_mac_periods or include_plan_generation
                    or include_address_role_swaps or include_radio_plan):
                append(b'{"base_schema":' + canonical(schema) + b',')
                schema = (MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA if include_radio_plan
                          else MANAGEMENT_ADDRESS_ROLE_SWAP_SNAPSHOT_SCHEMA if include_address_role_swaps
                          else PLAN_GENERATION_SNAPSHOT_SCHEMA if include_plan_generation
                          else FIT_AP_MAC_PERIOD_SNAPSHOT_SCHEMA if include_mac_periods
                          else DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA if include_unattended_dedicated
                          else FIT_AP_CONTROLLER_HISTORY_SNAPSHOT_SCHEMA if include_controller_history
                          else DEVICE_ORGANIZATION_PERIOD_SNAPSHOT_SCHEMA if include_device_org_periods
                          else VEHICLE_OPERATING_SCOPE_SNAPSHOT_SCHEMA)
            else:
                append(b'{')
            append(b'"kind":"netconsole-v2-static-snapshot","records":{')
            for table_index, (table, columns, integer_ids) in enumerate(sorted(projections)):
                if table_index:
                    append(b",")
                append(canonical(table))
                append(b":[")
                order_by = ",".join(columns[:2]) if table in {"fit_ap_segments", "unattended_plan_targets",
                                                           DEDICATED_PLAN_TABLE, *VEHICLE_OPERATING_SCOPE_FIELDS} else columns[0]
                rows = connection.execute(
                    f"SELECT {','.join(columns)} FROM {table} ORDER BY {order_by} LIMIT ?",
                    (remaining + 1,),
                )
                for row_index, row in enumerate(rows):
                    if not remaining:
                        raise ValueError("Static snapshot exceeds its total record limit")
                    remaining -= 1
                    item = dict(zip(columns, row, strict=True))
                    for index in integer_ids:
                        if row[index] is not None and not (table in {"fit_ap_controller_transitions", "fit_ap_mac_periods"}
                                                           and columns[index] == "assignment_period" and row[index] == 0):
                            item[columns[index]] = encode_id(row[index])
                    if table == "devices":
                        item["retired"] = bool(item["retired"])
                    if table == "syslog_settings":
                        for key in ("tcp_enabled", "udp_enabled"):
                            item[key] = bool(item[key])
                    if table=="unattended_plan_options":
                        item["syslog_enabled"]=bool(item["syslog_enabled"])
                    if row_index:
                        append(b",")
                    append(canonical(item))
                append(b"]")
    except sqlite3.DataError as exc:
        if exc.sqlite_errorcode == sqlite3.SQLITE_TOOBIG:
            raise ValueError("Static snapshot exceeds its byte limit") from exc
        raise
    append(b'},"schema":')
    append(str(schema).encode("ascii"))
    append(b',"site_id":')
    append(canonical(encode_id(requested_site_id)))
    append(b"}")
    raw = output.getvalue()
    preflight_static_snapshot(raw, expected_site_id=requested_site_id)
    return raw


__all__ = ["export_static_catalog"]
