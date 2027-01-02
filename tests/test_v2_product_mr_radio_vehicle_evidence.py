"""Vendor Radio counters retain their original device evidence across address reuse."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from threading import Event

from openpyxl import load_workbook

from netconsole.backend.v2_cross_source_vehicle_quality import _position_evidence
from netconsole.backend.v2_persistent_vehicle_history import _assignment_status_ns, _read_assignment
from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_integer_foundation import _create_vehicle_assignment_schema
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_rail_base_data import add_vehicle_device_address_assignment
from test_v2_native_launch_lifecycle_child import _HEADERS
from test_v2_product_cross_source_managed_drain import _seed
from test_v2_product_fit_ap_optical_managed_restart import _request
from test_v2_product_mr_radio_cycle_managed_restart import (
    _ADDRESS, _API, _CYCLE, _DOMAIN, _RAW, _ROUTE, _running,
)
from test_v2_product_periodic_probe_managed_restart import _await
from test_v2_product_quick_ping_native_control import control_temp, windows_control  # noqa: F401
from test_v2_product_trackside_optical_parent_route import route_runtime  # noqa: F401


_HISTORY = f"{_API}/history-index/{_ROUTE}"
_DEVICES = f"{_API}/catalog/devices"
_ASSIGNMENTS = f"{_API}/catalog/rail-base-data/vehicle-assignments"
_QUALITY = f"{_API}/vehicle-quality/cross-source"
_EXPORTS = f"{_API}/vehicle-quality/exports"


def _stamp(moment):
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@windows_control
def test_radio_counters_preserve_exact_vehicle_time_and_raw_after_address_reuse(control_temp, route_runtime):  # noqa: F811
    source, _ = route_runtime
    device = source.register_device("Original radio MR", kind="mr")
    address = source.register_management_address(device, "BACKUP", _ADDRESS)
    old_vehicle = source.register_vehicle("original train")
    new_vehicle = source.register_vehicle("replacement train")
    with closing(source._open("static", writable=True)) as db, db:
        _create_vehicle_assignment_schema(db)
    start = _stamp(datetime.now(UTC) - timedelta(minutes=1))
    old_assignment = add_vehicle_device_address_assignment(
        source, vehicle_id=old_vehicle, device_id=device, address_id=address,
        role="BACKUP", expected_address=_ADDRESS, effective_from=start,
    )
    operator, renderer, env, site = _seed(control_temp, source)
    ids = (device, address)
    target = {"device_id": str(device), "address_id": str(address), "role": "BACKUP", "address": _ADDRESS, "radio": 2}
    before = _stamp(datetime.now(UTC) + timedelta(hours=1))
    window = {"from_ns": str(history_epoch_millis(start) * 1_000_000),
              "before_ns": str(history_epoch_millis(before) * 1_000_000)}
    quality_scope = {"vehicle_id": str(old_vehicle), "assignment_id": str(old_assignment),
                     "received_from": start, "received_before": before}

    def query(event, path, *, method="GET", body=None, **params):
        return _request(event, method, path,
                        {"site_id": str(source.site_id), "requested_launch_id": event["launch_id"], **params}, body,
                        _HEADERS | {"Content-Type": "application/json"} if body is not None else _HEADERS)

    def evidence(event, endpoint, outcome):
        selected_device, selected_address = endpoint
        return query(event, _HISTORY, device_id=str(selected_device), address_id=str(selected_address),
                     role="BACKUP", outcome=outcome, **window)

    def start_cycle(child, events, event, cycle_id):
        message = {"command": "start-mesh-cycle", "request_id": cycle_id, "site_id": str(source.site_id),
                   "launch_id": event["launch_id"], "operation": _ROUTE, "target": target, "period_seconds": 30}
        child.stdin.write(json.dumps(message) + "\n")
        child.stdin.flush()
        assert events.get(timeout=10) == {"event": "mesh-cycle-start", "request_id": cycle_id, "status": "accepted"}

    def close(child, events):
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert events.get(timeout=5) == {"event": "closed"}

    with _running(operator, renderer, env, ids, "raw-before-facts", boundary="after-raw") as (child, events, first):
        start_cycle(child, events, first, "c" * 32)
        _await((operator.parent / "radio-raw-sealed").is_file)
        child.kill()
        assert child.wait(timeout=10) != 0

    with _running(operator, renderer, env, ids, "evidence-before-retirement") as (child, events, cold):
        start_cycle(child, events, cold, "d" * 32)
        _await(lambda: query(cold, _CYCLE)[1]["rounds_completed"] == 1)
        assert query(cold, _CYCLE + "/stop", method="POST", cycle_id="d" * 32)[0] in (200, 202)
        _await(lambda: query(cold, _CYCLE)[1]["state"] == "stopped")
        code, page = evidence(cold, ids, "OBSERVED")
        assert code == 200, page
        observed, = page["items"]
        code, page = evidence(cold, ids, "RAW_ONLY")
        assert code == 200, page
        raw_only, = page["items"]
        assert observed["observation_semantics"] == "DEVICE_REPORTED_RADIO_COUNTERS"
        assert [(row["radio"], row["counter"], row["value"], row["unit"]) for row in observed["observations"]] == [
            (2, "TxFrameAllCnt", "12", "frames"), (2, "RxFrameAllBytes", "901", "bytes"),
        ]
        assert raw_only["observation_semantics"] == "RAW_ONLY_UNPARSED" and raw_only["observations"] == []
        assert raw_only["task_id"] != observed["task_id"] and raw_only["session_id"] != observed["session_id"]
        for item in (observed, raw_only):
            assert (item["device_id"], item["address_id"], item["historical_role"], item["observed_address"], item["radio"]) == (
                encode_id(device), encode_id(address), "BACKUP", _ADDRESS, 2,
            )
            assert query(cold, f"{_API}/tasks/history/{item['task_id']}/raw", session_id=item["session_id"],
                         receipt_sha256=item["raw_receipt_sha256"]) == (200, _RAW)

        end = _stamp(datetime.now(UTC))
        code, result = query(cold, f"{_ASSIGNMENTS}/{old_assignment}", method="PUT",
                             body={"expected_effective_until": None, "effective_until": end})
        assert code == 200, result
        scope = {"site_id": str(source.site_id)}
        code, retired = _request(cold, "DELETE", f"{_DEVICES}/{device}", scope)
        assert code == 200 and retired["retired"] is True, retired
        code, registered = _request(cold, "POST", _DEVICES, scope, {
            "name": "Replacement radio MR", "kind": "mr", "org_id": "1",
            "primary_address": "192.0.2.13", "backup_address": _ADDRESS,
        }, _HEADERS | {"Content-Type": "application/json"})
        assert code == 200, registered
        new_device = registered["device_id"]
        code, detail = _request(cold, "GET", f"{_DEVICES}/{new_device}", scope)
        assert code == 200, detail
        new_endpoint, = (row for row in detail["addresses"]["items"] if row["role"] == "BACKUP")
        new_address = new_endpoint["address_id"]
        assert new_endpoint["address"] == _ADDRESS and new_device != encode_id(device) and new_address != encode_id(address)
        code, result = query(cold, _ASSIGNMENTS, method="POST", body={
            "vehicle_id": str(new_vehicle), "device_id": str(new_device), "address_id": str(new_address),
            "role": "BACKUP", "expected_address": _ADDRESS, "effective_from": _stamp(datetime.now(UTC)),
        })
        assert code == 200, result
        new_assignment = int(result["assignment_id"])
        close(child, events)

    with _running(operator, renderer, env, ids, "evidence-after-address-reuse") as (child, events, reopened):
        for outcome, expected in (("OBSERVED", observed), ("RAW_ONLY", raw_only)):
            code, page = evidence(reopened, ids, outcome)
            assert code == 200 and page["items"] == [expected], page
            code, page = evidence(reopened, (new_device, new_address), outcome)
            assert code == 200 and page["items"] == [], page

        code, quality = query(reopened, _QUALITY, limit=1, sources="MR", **quality_scope)
        assert code == 200 and quality["has_more"], quality
        stats = quality["stats"]["MR"]
        assert (stats["count"], stats["valid_observations"], stats["replies"], stats["no_replies"]) == (2, 1, 0, 0)
        assert stats["position_evidence"] == {"matched": 0, "ambiguous": 0, "unknown": 2}
        assert stats["metrics"] == {}
        code, next_page = query(reopened, _QUALITY, limit=1, sources="MR", after=quality["next_cursor"],
                                include_stats=False, **quality_scope)
        assert code == 200 and not next_page["has_more"] and not next_page["stats_complete"], next_page
        radio = quality["events"] + next_page["events"]
        for row, expected in zip(radio, (raw_only, observed), strict=True):
            assert row["event_type"] == "mr_radio_statistics"
            assert row["timestamp_ns"] == expected["received_ns"]
            assert row["details"]["radio"] == 2
            assert row["details"]["vehicle_location"]["vehicle_id"] == encode_id(old_vehicle)
            assert row["details"]["position_evidence"]["status"] == "UNKNOWN"
            assert row["observations"] == expected["observations"]
            ref = row["raw_reference"]
            assert (ref["task_id"], ref["collection_id"], ref["receipt_sha256"]) == (
                expected["task_id"], expected["session_id"], expected["raw_receipt_sha256"],
            )
        assert [row["outcome"] for row in radio] == ["RAW_ONLY", "OBSERVED"]

        code, new_quality = query(reopened, _QUALITY, sources="MR", **(quality_scope | {
            "vehicle_id": str(new_vehicle), "assignment_id": str(new_assignment),
        }))
        assert code == 200 and new_quality["events"] == [] and new_quality["stats"]["MR"]["count"] == 0, new_quality

        code, submitted = query(reopened, _EXPORTS, method="POST", body=quality_scope | {
            "device_id": str(device), "address_id": str(address), "role": "BACKUP",
            "effective_from": start, "effective_until": end, "kind": "CROSS_SOURCE", "request_key": "e" * 32,
        })
        assert code == 202, submitted
        task_path = f"{_EXPORTS}/{submitted['task_id']}"
        _await(lambda: query(reopened, task_path)[1].get("status") in {"COMPLETED", "FAILED", "CANCELLED"})
        code, task = query(reopened, task_path)
        assert code == 200 and task["status"] == "COMPLETED", task
        artifact = task["artifact_download"]
        code, payload = _request(reopened, "GET", artifact["api_path"], artifact["query"])
        assert code == 200, payload
        with closing(load_workbook(BytesIO(payload), read_only=True)) as workbook:
            columns, *rows = workbook["跨来源时间轴"].values
            assert [row[columns.index("事件类型")] for row in rows] == ["mr_radio_statistics"] * 2
            assert [row[columns.index("实际位置状态")] for row in rows] == ["UNKNOWN"] * 2
            assert [json.loads(row[columns.index("任务/Raw 证据")]) for row in rows] == [
                row["raw_reference"] for row in radio
            ]
        close(child, events)

    static = _ReadOnlySite(site, source.site_id, Event())
    original = _read_assignment(static, vehicle_id=old_vehicle, assignment_id=old_assignment)
    replacement = _read_assignment(static, vehicle_id=new_vehicle, assignment_id=new_assignment)
    exact_scope = {"device_id": device, "address_id": address, "role": "BACKUP"}
    for item in (observed, raw_only):
        stamp = int(item["received_ns"])
        matched = _assignment_status_ns((original, replacement), vehicle_id=old_vehicle, received_ns=stamp, **exact_scope)
        assert matched["status"] == "MATCHED" and matched["vehicle_id"] == encode_id(old_vehicle)
        assert _assignment_status_ns((replacement,), vehicle_id=new_vehicle, received_ns=stamp, **exact_scope)["status"] == "UNASSIGNED"
        assert _position_evidence({"vehicle_location": matched})["status"] == "UNKNOWN"
    assert _assignment_status_ns((original,), vehicle_id=old_vehicle, **exact_scope,
                                 received_ns=history_epoch_millis(end) * 1_000_000)["status"] == "UNASSIGNED"

    corrupted = site / "raw" / _DOMAIN / f"session-{observed['session_id']}" / "1.raw"
    corrupted.write_bytes(_RAW.replace(b"TxFrameAllCnt: 12", b"TxFrameAllCnt: 13"))
    with _running(operator, renderer, env, ids, "damaged-evidence") as (child, events, reopened):
        code, page = evidence(reopened, ids, "OBSERVED")
        assert code in (403, 503) and "items" not in page, page
        code, page = evidence(reopened, ids, "RAW_ONLY")
        assert code == 200 and page["items"] == [raw_only], page
        code, quality = query(reopened, _QUALITY, sources="MR", **quality_scope)
        assert code == 200 and quality["source_status"]["MR"]["state"] == "UNAVAILABLE", quality
        assert all(row["raw_reference"]["task_id"] != observed["task_id"] for row in quality["events"])
        observed_at = radio[1]["timestamp"][:23] + "Z"
        code, earlier = query(reopened, _QUALITY, sources="MR", **(quality_scope | {"received_before": observed_at}))
        assert code == 200 and earlier["events"] == radio[:1], earlier
        close(child, events)
