"""Read a bounded Native vehicle History slice under the active Catalog lease."""

import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_history_index import (
    read_enrolled_heartbeat_fact,
    read_enrolled_history_index,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    read_enrolled_quick_ping_completion,
)
from netconsole.core.v2_history_index_scope import (
    HistoryIndexCursor,
    HistoryIndexSelection,
    history_epoch_millis,
    history_utc_millis,
)
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_foundation import (
    _verify_vehicle_assignment_schema,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import (
    read_native_mesh_history_page,
)
from netconsole.repositories.v2_vehicle_online_mr_rounds import read_vehicle_online_mr_rounds

_PATH = "/api/v2/integer/history-index/vehicle-assignment"
_NO_STORE = {"Cache-Control": "no-store"}
_MAX_ASSIGNMENTS_PER_WINDOW = 100
_MAX_PAGE = 32


def _id(value: str) -> int:
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise ValueError("canonical positive integer identity required")
    return require_id(int(value))


def _read_assignment(site, *, vehicle_id: int, assignment_id: int) -> dict | None:
    if not site.active() or "static" not in site.domains:
        raise PermissionError("Native vehicle History requires the active Static lease")
    with closing(site._open("static")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        present = db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'"
        ).fetchone()
        if present is None:
            return None
        _verify_vehicle_assignment_schema(db)
        rows = db.execute(
            """SELECT a.assignment_id,a.vehicle_id,v.fleet_code,a.device_id,a.address_id,a.role,
                      a.effective_from,a.effective_until
               FROM vehicle_device_address_assignments a JOIN vehicles v USING(vehicle_id)
               WHERE a.assignment_id=? AND a.vehicle_id=? LIMIT 2""",
            (assignment_id, vehicle_id),
        ).fetchall()
    if not site.active():
        raise PermissionError("Native vehicle History Static lease ended")
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("vehicle assignment identity is not unique")
    assignment, vehicle, fleet, device, address, role, start, finish = rows[0]
    for value in (assignment, vehicle, device, address):
        require_id(value)
    if role not in {"PRIMARY", "BACKUP"} or type(start) is not str or (finish is not None and type(finish) is not str):
        raise ValueError("vehicle assignment has an invalid exact identity or effective interval")
    return {
        "assignment_id": assignment, "vehicle_id": vehicle, "fleet_code": fleet,
        "device_id": device, "address_id": address, "role": role,
        "effective_from": start, "effective_until": finish,
    }


def _read_overlapping_assignments(
    site, *, device_id: int, address_id: int, role: str, received_from: str, received_before: str,
) -> tuple[dict, ...]:
    if not site.active() or "static" not in site.domains:
        raise PermissionError("Native vehicle History requires the active Static lease")
    with closing(site._open("static")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        present = db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'"
        ).fetchone()
        if present is None:
            return ()
        _verify_vehicle_assignment_schema(db)
        rows = db.execute(
            """SELECT a.assignment_id,a.vehicle_id,v.fleet_code,a.device_id,a.address_id,a.role,
                      a.effective_from,a.effective_until
               FROM vehicle_device_address_assignments a JOIN vehicles v USING(vehicle_id)
               WHERE a.device_id=? AND a.address_id=? AND a.role=?
                 AND a.effective_from < ? AND (a.effective_until IS NULL OR a.effective_until > ?)
               ORDER BY a.effective_from,a.assignment_id LIMIT 101""",
            (device_id, address_id, role, received_before, received_from),
        ).fetchall()
    if not site.active():
        raise PermissionError("Native vehicle History Static lease ended")
    if len(rows) > _MAX_ASSIGNMENTS_PER_WINDOW:
        raise ValueError("vehicle assignment history exceeds its bounded read limit")
    return tuple({
        "assignment_id": row[0], "vehicle_id": row[1], "fleet_code": row[2],
        "device_id": row[3], "address_id": row[4], "role": row[5],
        "effective_from": row[6], "effective_until": row[7],
    } for row in rows)


def _assignment_status(
    assignments, *, vehicle_id: int, device_id: int, address_id: int, role: str, received_at: str,
) -> dict:
    observed = history_utc_millis(received_at)
    matches = tuple(
        row for row in assignments
        if (row["device_id"], row["address_id"], row["role"]) == (device_id, address_id, role)
        and row["effective_from"] <= observed
        and (row["effective_until"] is None or observed < row["effective_until"])
    )
    if len(matches) > 1:
        return {
            "status": "AMBIGUOUS", "vehicle_id": None, "fleet_code": None,
            "assignment_ids": [encode_id(row["assignment_id"]) for row in matches],
        }
    if not matches:
        return {"status": "UNASSIGNED", "vehicle_id": None, "fleet_code": None, "assignment_ids": []}
    match = matches[0]
    if match["vehicle_id"] != vehicle_id:
        return {
            "status": "AMBIGUOUS", "vehicle_id": None, "fleet_code": None,
            "assignment_ids": [encode_id(match["assignment_id"])],
        }
    return {
        "status": "MATCHED", "vehicle_id": encode_id(vehicle_id),
        "fleet_code": match["fleet_code"], "assignment_ids": [encode_id(match["assignment_id"])],
    }


def _assignment_status_ns(assignments, *, vehicle_id: int, device_id: int, address_id: int, role: str,
                          received_ns: int) -> dict:
    matches = tuple(
        row for row in assignments
        if (row["device_id"], row["address_id"], row["role"]) == (device_id, address_id, role)
        and history_epoch_millis(row["effective_from"]) * 1_000_000 <= received_ns
        and (row["effective_until"] is None
             or received_ns < history_epoch_millis(row["effective_until"]) * 1_000_000)
    )
    if len(matches) > 1:
        return {
            "status": "AMBIGUOUS", "vehicle_id": None, "fleet_code": None,
            "assignment_ids": [encode_id(row["assignment_id"]) for row in matches],
        }
    if not matches:
        return {"status": "UNASSIGNED", "vehicle_id": None, "fleet_code": None, "assignment_ids": []}
    match = matches[0]
    if match["vehicle_id"] != vehicle_id:
        return {
            "status": "AMBIGUOUS", "vehicle_id": None, "fleet_code": None,
            "assignment_ids": [encode_id(match["assignment_id"])],
        }
    return {
        "status": "MATCHED", "vehicle_id": encode_id(vehicle_id),
        "fleet_code": match["fleet_code"], "assignment_ids": [encode_id(match["assignment_id"])],
    }


def _history_utc_from_ns(received_ns: int) -> str:
    seconds, nanos = divmod(received_ns, 1_000_000_000)
    value = datetime.fromtimestamp(seconds, tz=UTC)
    return f"{value.strftime('%Y-%m-%dT%H:%M:%S')}.{nanos:09d}Z"


def _read_fact(site, root, held, item, *, kind: str, quick_ping_cache=None) -> dict:
    if kind == "QUICK_PING":
        if item.task_id is None or item.capture_launch_id is None:
            raise ValueError("Quick Ping History item lacks its exact task and capture launch")
        completion_key = (item.task_id, item.collection_id, item.capture_launch_id)
        completion = quick_ping_cache.get(completion_key) if quick_ping_cache is not None else None
        if completion is None:
            completion = read_enrolled_quick_ping_completion(
                site, root, held, task_id=item.task_id, session_id=item.collection_id,
                capture_launch_id=item.capture_launch_id, include_origin=True,
            )
            if quick_ping_cache is not None:
                quick_ping_cache[completion_key] = completion
        elif not site.active():
            # The cold completion reader checks the lease on every call. A
            # page-local cache must retain that boundary when it reuses a
            # verified completion for another probe in the same session.
            raise PermissionError("Native vehicle History lease ended during Quick Ping Fact read")
        (target, probes, _address), origin = completion
        if (target.device_id, target.address_id, target.role, target.source_id, target.generation_id) != (
            item.device_id, item.address_id, item.role, item.source_id, item.generation_id,
        ) or not 0 <= item.sequence < len(probes) or probes[item.sequence].received_at != item.received_at:
            raise ValueError("Quick Ping Facts differ from the exact History index item")
        fact = probes[item.sequence]
        return {
            "kind": kind, "outcome": fact.outcome, "rtt_ms": fact.rtt_ms,
            "receipt_sha256": fact.receipt_sha256, "origin": origin,
            "task_id": encode_id(item.task_id), "session_id": encode_id(item.collection_id),
            "capture_launch_id": item.capture_launch_id, "sequence": item.sequence,
        }
    selection = dict(
        run_id=item.collection_id, sequence=item.sequence, source_id=item.source_id,
        generation_id=item.generation_id, device_id=item.device_id, address_id=item.address_id,
        role=item.role, received_utc=item.received_utc,
    )
    # The certified binding carries the actual Raw locator for both native
    # and machine-return observations.
    (row, binding, _, _), origin = read_enrolled_heartbeat_fact(
        site, root, held, **selection, include_raw=True, include_origin=True,
    )
    if not site.active():
        raise PermissionError("Native vehicle History lease ended during Fact read")
    return {
        "kind": kind, "outcome": row[11], "rtt_ms": row[12],
        "receipt_sha256": row[-1], "origin": origin,
        "task_id": encode_id(binding.task_id), "run_id": encode_id(item.collection_id),
        "sequence": encode_id(item.sequence),
    }


def _read_vehicle_history_page(
    site, root, held, *, site_id: int, launch_id: str, vehicle_id: int, assignment_id: int,
    kind: str, received_from: str, received_before: str, cursor: HistoryIndexCursor | None, limit: int,
) -> dict:
    with site.transaction_guard():
        assignment = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
        if assignment is None:
            raise HTTPException(404, "exact vehicle address assignment is unavailable", headers=_NO_STORE)
        lower = max(received_from, assignment["effective_from"])
        upper = min(received_before, assignment["effective_until"] or received_before)
        if lower >= upper:
            return {
                "site_id": encode_id(site_id), "launch_id": launch_id,
                "vehicle_id": encode_id(vehicle_id), "assignment_id": encode_id(assignment_id),
                "kind": kind, "received_from": received_from, "received_before": received_before,
                "items": [], "has_more": False, "next_cursor": None,
            }
        try:
            selection = HistoryIndexSelection(
                kind, assignment["device_id"], assignment["address_id"], assignment["role"], lower, upper,
            )
        except ValueError:
            raise HTTPException(400, "Native vehicle History range must be at most 31 days", headers=_NO_STORE) from None
        if cursor is not None:
            try:
                cursor.validate(selection)
            except ValueError:
                raise HTTPException(400, "Native vehicle History cursor is outside the selected interval", headers=_NO_STORE) from None
        items, more = read_enrolled_history_index(site, selection, after=cursor, limit=limit)
        assignments = _read_overlapping_assignments(
            site, device_id=assignment["device_id"], address_id=assignment["address_id"],
            role=assignment["role"], received_from=lower, received_before=upper,
        )
        rows = []
        # A completed Quick Ping session is immutable and contains all of its
        # probes. Keep only the bounded sessions represented by this page so
        # that each session's Raw/Tasks/History proof is cold-read once rather
        # than once per probe.
        quick_ping_cache = {} if kind == "QUICK_PING" else None
        for item in items:
            fact = _read_fact(site, root, held, item, kind=kind, quick_ping_cache=quick_ping_cache)
            rows.append({
                "received_at": item.received_at, "received_utc": item.received_utc,
                "source_id": encode_id(item.source_id), "generation_id": encode_id(item.generation_id),
                "device_id": encode_id(item.device_id), "address_id": encode_id(item.address_id),
                "role": item.role, "vehicle_location": _assignment_status(
                    assignments, vehicle_id=vehicle_id, device_id=item.device_id,
                    address_id=item.address_id, role=item.role, received_at=item.received_utc,
                ),
                "fact": fact,
                "raw_ref": {
                    "kind": kind, "task_id": fact["task_id"],
                    "collection_id": fact.get("session_id", fact.get("run_id")),
                    "sequence": fact["sequence"], "receipt_sha256": fact["receipt_sha256"],
                    **({"capture_launch_id": fact["capture_launch_id"]} if kind == "QUICK_PING" else {}),
                },
            })
        next_cursor = None
        if more and items:
            last = items[-1].cursor()
            next_cursor = {
                "received_utc": last.received_utc, "collection_id": encode_id(last.collection_id),
                "sequence": encode_id(last.sequence) if last.sequence else 0,
            }
        return {
            "site_id": encode_id(site_id), "launch_id": launch_id,
            "vehicle_id": encode_id(vehicle_id), "assignment_id": encode_id(assignment_id),
            "kind": kind, "received_from": lower, "received_before": upper,
            "items": rows, "has_more": more, "next_cursor": next_cursor,
        }


def _read_vehicle_mr_history_page(
    site, root, *, source_id: int, generation_id: int, site_id: int, launch_id: str,
    vehicle_id: int, assignment_id: int, kind: str, received_from: str, received_before: str,
    cursor: tuple[int, int] | None, limit: int,
) -> dict:
    with site.transaction_guard():
        assignment = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
        if assignment is None:
            raise HTTPException(404, "exact vehicle address assignment is unavailable", headers=_NO_STORE)
        lower = max(received_from, assignment["effective_from"])
        upper = min(received_before, assignment["effective_until"] or received_before)
        if lower >= upper:
            return {
                "site_id": encode_id(site_id), "launch_id": launch_id,
                "vehicle_id": encode_id(vehicle_id), "assignment_id": encode_id(assignment_id),
                "kind": kind, "received_from": received_from, "received_before": received_before,
                "items": [], "has_more": False, "next_cursor": None,
            }
        start_ns = history_epoch_millis(lower) * 1_000_000
        before_ns = history_epoch_millis(upper) * 1_000_000
        if before_ns - start_ns > 31 * 86_400 * 1_000_000_000:
            raise HTTPException(400, "Native vehicle MR History range must be at most 31 days", headers=_NO_STORE)
        assignments = _read_overlapping_assignments(
            site, device_id=assignment["device_id"], address_id=assignment["address_id"],
            role=assignment["role"], received_from=lower, received_before=upper,
        )
        items, more = read_native_mesh_history_page(
            site, operation=kind, device_id=assignment["device_id"], address_id=assignment["address_id"],
            role=assignment["role"], source_id=source_id, generation_id=generation_id,
            start=start_ns, before=before_ns, after=cursor, limit=limit, outcome=None,
        )
        from netconsole.backend.v2_product_runtime_mr_history import _verified_command
        rows = []
        for item in items:
            command = _verified_command(site, root, item, allow_raw_only=True, allow_retired=True)
            received_utc = _history_utc_from_ns(item.observed_at_ns)
            rows.append({
                "received_at": received_utc, "received_utc": received_utc,
                "source_id": encode_id(item.source_id), "generation_id": encode_id(item.generation_id),
                "device_id": encode_id(item.device_id), "address_id": encode_id(item.address_id),
                "role": item.role,
                "vehicle_location": _assignment_status_ns(
                    assignments, vehicle_id=vehicle_id, device_id=item.device_id,
                    address_id=item.address_id, role=item.role, received_ns=item.observed_at_ns,
                ),
                "fact": {
                    "kind": kind, "outcome": item.outcome, "origin": command["origin"],
                    "observation_semantics": command["observation_semantics"],
                    "task_id": encode_id(item.task_id), "session_id": encode_id(item.session_id),
                    "source_id": encode_id(item.source_id), "generation_id": encode_id(item.generation_id),
                    "receipt_sha256": item.raw_receipt_sha256,
                    "observations": command["observations"],
                    **({"radio": command["radio"]} if kind == "MR_RADIO_STATISTICS" else {}),
                },
                "raw_ref": {
                    "kind": kind, "task_id": encode_id(item.task_id),
                    "collection_id": encode_id(item.session_id),
                    "receipt_sha256": item.raw_receipt_sha256, "raw_locator": item.raw_locator,
                },
            })
        next_cursor = None if not more or not items else {
            "kind": kind, "received_ns": str(items[-1].observed_at_ns),
            "task_id": encode_id(items[-1].task_id),
        }
        return {
            "site_id": encode_id(site_id), "launch_id": launch_id,
            "vehicle_id": encode_id(vehicle_id), "assignment_id": encode_id(assignment_id),
            "kind": kind, "received_from": lower, "received_before": upper,
            "items": rows, "has_more": more, "next_cursor": next_cursor,
        }


def install_persistent_vehicle_history_route(
    app: FastAPI, enrollment, launch_id: str, *, lease_active, runtime_admission,
) -> None:
    """Install exact-assignment History reads under the existing runtime lease."""
    if runtime_admission is None:
        return

    @app.get(_PATH)
    def vehicle_assignment_history(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        vehicle_id: str, assignment_id: str, kind: str, received_from: str, received_before: str,
        after_received_utc: str | None = None, after_collection_id: str | None = None,
        after_sequence: str | None = None, after_received_ns: str | None = None,
        after_task_id: str | None = None, limit: int = Query(default=32, ge=1, le=_MAX_PAGE),
    ) -> dict:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(enrollment.site_id), launch_id):
            raise HTTPException(409, "persistent V2 vehicle History scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - {
            "site_id", "requested_launch_id", "vehicle_id", "assignment_id", "kind",
            "received_from", "received_before", "after_received_utc", "after_collection_id",
            "after_sequence", "after_received_ns", "after_task_id", "limit",
        }:
            raise HTTPException(400, "invalid Native vehicle History query", headers=_NO_STORE)
        try:
            selected_vehicle, selected_assignment = _id(vehicle_id), _id(assignment_id)
            start, before = history_utc_millis(received_from), history_utc_millis(received_before)
            if (start, before) != (received_from, received_before) or start >= before:
                raise ValueError("canonical half-open UTC range required")
            cursor = None
            if kind in {"MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY"}:
                if any(value is not None for value in (after_received_utc, after_collection_id, after_sequence)):
                    raise ValueError("MR History cursor fields required")
                values = (after_received_ns, after_task_id)
                if any(value is not None for value in values):
                    if any(value is None for value in values) or re.fullmatch(r"[1-9][0-9]{0,19}", after_received_ns) is None:
                        raise ValueError("complete MR History cursor required")
                    cursor_ns = require_id(int(after_received_ns))
                    if not history_epoch_millis(start) * 1_000_000 <= cursor_ns < history_epoch_millis(before) * 1_000_000:
                        raise ValueError("MR History cursor is outside the requested interval")
                    cursor = (cursor_ns, _id(after_task_id))
            else:
                if after_received_ns is not None or after_task_id is not None:
                    raise ValueError("non-MR History cursor fields are invalid")
                values = (after_received_utc, after_collection_id, after_sequence)
                if any(value is not None for value in values):
                    if any(value is None for value in values):
                        raise ValueError("complete History cursor required")
                    normalized_cursor_time = history_utc_millis(after_received_utc)
                    if normalized_cursor_time != after_received_utc:
                        raise ValueError("canonical UTC cursor required")
                    cursor_sequence = 0 if kind == "QUICK_PING" and after_sequence == "0" else _id(after_sequence)
                    cursor = HistoryIndexCursor(normalized_cursor_time, _id(after_collection_id), cursor_sequence)
        except (TypeError, ValueError):
            raise HTTPException(400, "invalid Native vehicle History identity, range, or cursor", headers=_NO_STORE) from None
        if kind not in {"QUICK_PING", "HEARTBEAT", "MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY"}:
            raise HTTPException(400, "unsupported Native vehicle History Fact kind", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            with runtime_admission.hold_site() as (site, root, held):
                if kind in {"MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY"}:
                    with runtime_admission.hold_local_source(site) as identity:
                        page = _read_vehicle_mr_history_page(
                            site, root, source_id=identity.source_id, generation_id=identity.generation_id,
                            site_id=enrollment.site_id, launch_id=launch_id, vehicle_id=selected_vehicle,
                            assignment_id=selected_assignment, kind=kind, received_from=start,
                            received_before=before, cursor=cursor, limit=limit,
                        )
                else:
                    page = _read_vehicle_history_page(
                        site, root, held, site_id=enrollment.site_id, launch_id=launch_id,
                        vehicle_id=selected_vehicle, assignment_id=selected_assignment, kind=kind,
                        received_from=start, received_before=before, cursor=cursor, limit=limit,
                    )
        except HTTPException:
            raise
        except PermissionError:
            raise HTTPException(403, "Native vehicle History target or lease is not authorized", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError) as exc:
            raise HTTPException(503, "Native vehicle History Facts unavailable", headers=_NO_STORE) from exc
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return page

    @app.get(_PATH + "/online-mr-rounds")
    def vehicle_assignment_online_mr_rounds(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        vehicle_id: str, assignment_id: str, admitted_from: str, admitted_before: str,
        after_admitted_ns: str | None = None, after_task_id: str | None = None,
        limit: int = Query(default=32, ge=1, le=_MAX_PAGE),
    ) -> dict:
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(enrollment.site_id), launch_id):
            raise HTTPException(409, "persistent V2 vehicle History scope changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - {
            "site_id", "requested_launch_id", "vehicle_id", "assignment_id", "admitted_from", "admitted_before",
            "after_admitted_ns", "after_task_id", "limit",
        }:
            raise HTTPException(400, "invalid vehicle Online MR round query", headers=_NO_STORE)
        try:
            selected_vehicle, selected_assignment = _id(vehicle_id), _id(assignment_id)
            start, before = history_utc_millis(admitted_from), history_utc_millis(admitted_before)
            start_ns = history_epoch_millis(start) * 1_000_000
            before_ns = history_epoch_millis(before) * 1_000_000
            if ((start, before) != (admitted_from, admitted_before) or start_ns < 0
                    or not 0 < before_ns - start_ns <= 31 * 86_400 * 1_000_000_000):
                raise ValueError("canonical 31-day half-open UTC range required")
            require_id(before_ns)
            after = None
            if after_admitted_ns is not None or after_task_id is not None:
                after = (_id(after_admitted_ns), _id(after_task_id))
                if not start_ns <= after[0] < before_ns:
                    raise ValueError("Online MR round cursor is outside the requested range")
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, "invalid vehicle Online MR identity, range, or cursor", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            with runtime_admission.hold_site() as (site, _, __), runtime_admission.hold_local_source(site) as identity:
                page = _read_vehicle_online_mr_round_page(
                    site, launch_id=launch_id, vehicle_id=selected_vehicle, assignment_id=selected_assignment,
                    source_id=identity.source_id, generation_id=identity.generation_id, start=start, before=before,
                    after=after, limit=limit,
                )
        except HTTPException:
            raise
        except PermissionError:
            raise HTTPException(403, "vehicle Online MR round scope is not authorized", headers=_NO_STORE) from None
        except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError) as exc:
            raise HTTPException(503, "vehicle Online MR round evidence unavailable", headers=_NO_STORE) from exc
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        response.headers.update(_NO_STORE)
        return {"site_id": encode_id(enrollment.site_id), "launch_id": launch_id, **page}


def _read_vehicle_online_mr_round_page(
    site, *, launch_id, vehicle_id, assignment_id, source_id, generation_id, start, before, after, limit,
):
    with site.transaction_guard():
        assignment = _read_assignment(site, vehicle_id=vehicle_id, assignment_id=assignment_id)
        if assignment is None:
            raise HTTPException(404, "exact vehicle address assignment is unavailable", headers=_NO_STORE)
        device_id, address_id, role = assignment["device_id"], assignment["address_id"], assignment["role"]
        page = {
            "vehicle_id": encode_id(vehicle_id), "assignment_id": encode_id(assignment_id),
            "device_id": encode_id(device_id), "address_id": encode_id(address_id), "role": role,
            "admitted_from": start, "admitted_before": before, "items": [], "next_cursor": None,
        }
        lower, upper = max(start, assignment["effective_from"]), min(before, assignment["effective_until"] or before)
        if lower >= upper:
            if after is not None:
                raise HTTPException(400, "Online MR round cursor is outside the selected assignment", headers=_NO_STORE)
            return page
        start_ns, before_ns = history_epoch_millis(lower) * 1_000_000, history_epoch_millis(upper) * 1_000_000
        if after is not None and not start_ns <= after[0] < before_ns:
            raise HTTPException(400, "Online MR round cursor is outside the selected assignment", headers=_NO_STORE)
        assignments = _read_overlapping_assignments(
            site, device_id=device_id, address_id=address_id, role=role, received_from=lower, received_before=upper,
        )
        rounds, more = read_vehicle_online_mr_rounds(
            site, launch_id=launch_id, device_id=device_id, address_id=address_id, role=role,
            source_id=source_id, generation_id=generation_id, start_ns=start_ns, before_ns=before_ns,
            after=after, limit=limit,
        )
        for row in rounds:
            page["items"].append({
                "online_session_id": encode_id(row.online_session_id), "session_state": row.session_state,
                "round_number": row.round_number, "task_id": encode_id(row.task_id),
                "session_id": encode_id(row.session_id), "admitted_ns": str(row.admitted_ns),
                "task_state": row.task_state, "outcome": row.outcome, "raw_receipt_sha256": row.raw_receipt_sha256,
                "vehicle_location": _assignment_status_ns(
                    assignments, vehicle_id=vehicle_id, device_id=device_id, address_id=address_id,
                    role=role, received_ns=row.admitted_ns,
                ),
            })
        if more:
            page["next_cursor"] = {"admitted_ns": str(rounds[-1].admitted_ns), "task_id": encode_id(rounds[-1].task_id)}
        return page
