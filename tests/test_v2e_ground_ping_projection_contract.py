"""Product ASGI Ping projection contract on persisted synthetic inputs."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

from fastapi.testclient import TestClient

from netconsole.backend.api import ground_unattended_router as router
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories import ground_unattended_repository as repository_module
from netconsole.services.ground_unattended import raw_query
from netconsole.services.ground_unattended.identity import encode_ping_query_identity
from netconsole.services.rail_transit.trackside_ap_business_snapshot import (
    content_sha256,
)
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService

ROOT = "/api/rail-transit/ground-unattended"
RUN, CONFLICT = "synthetic-e12", "synthetic-conflict"
START, END = "2026-12-03T08:00:00+00:00", "2026-12-03T08:00:10+00:00"
MID, LATER = "2026-12-03T08:00:01+00:00", "2026-12-03T08:00:02+00:00"
PRIMARY, BACKUP = "192.0.2.12", "198.51.100.12"


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        value = datetime.fromisoformat(END)
        return value.astimezone(tz) if tz else value.astimezone().replace(tzinfo=None)


def _run(repo, run_id):
    repo.create_or_get_run(
        run_id=run_id,
        run_date=START[:10],
        state="COMPLETED",
        scheduled_start_at=START,
        scheduled_end_at=END,
    )
    repo.update_run(run_id, actual_started_at=START, actual_ended_at=END)


def _record(
    n, *, timestamp, ip=PRIMARY, train="train-12", mr="mr-ct", role="CT", **state
):
    return {
        "sample_id": f"sample-{n}",
        "seq": n,
        "ts": timestamp,
        "target_ip": ip,
        "train_id": train,
        "mr_id": mr,
        "device_uuid": mr,
        "mr_position_code": role,
        **state,
    }


def _persist(repo, file_id, records, *, run_id=RUN, append=False, count=None):
    target = (
        repo.db_path.parent / "active" / START[:10] / "fleet_ping" / f"{file_id}.ndjson"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    data = "".join(json.dumps(row, sort_keys=True) + "\n" for row in records)
    with target.open("a" if append else "w", encoding="utf-8", newline="") as stream:
        stream.write(data)
    first = records[0]
    repo.upsert_raw_file(
        {
            "file_id": file_id,
            "run_id": run_id,
            "data_type": "ping",
            "train_id": first["train_id"],
            "device_uuid": first["mr_id"],
            "mr_role": first["mr_position_code"],
            "relative_path": target.relative_to(repo.db_path.parent).as_posix(),
            "start_time": START if run_id == RUN else first["ts"],
            "end_time": max(row["ts"] for row in records),
            "record_count": count or len(records),
            "size_bytes": target.stat().st_size,
            "status": "OPEN",
            "archive_status": "PENDING",
        }
    )


def _event(repo, key, when, seen_when, *, line, old, new):
    return repo.record_control_syslog_event(
        {
            "run_id": RUN,
            "device_uuid": "mr-ct",
            "mr_role": "CT",
            "train_id": "train-12",
            "event_type": "MESH_ACTIVELINK_SWITCH",
            "event_family": "WMESH",
            "receive_time": seen_when,
            "event_time": when,
            "source_ip": PRIMARY,
            "peer_mac": new,
            "previous_peer_mac": old,
            "dedup_key": key,
            "raw_file_id": "synthetic-switch",
            "raw_line_number": line,
            "details": {
                "old_peer_mac": old,
                "new_peer_mac": new,
                "old_rssi": -65,
                "new_rssi": -73,
                "source_receive_sequence": line,
            },
        }
    )


def test_product_ground_ping_initial_incremental_sample_and_errors(
    tmp_path, monkeypatch
):
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    for key, value in (
        ("RUNTIME_MODE", "test"),
        ("DATA_ROOT", str(paths.data_root)),
        ("COLLECTION_MODE", "disabled"),
        ("ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(f"NETCONSOLE_{key}", value)
    monkeypatch.setattr(raw_query, "datetime", _Clock)
    monkeypatch.setattr(repository_module, "_now", lambda: START)
    # Freeze the request ID producer in this router only, including both
    # HTTP response header and response-body diagnostics.
    monkeypatch.setattr(
        router,
        "uuid",
        SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="e12-fixture")),
    )
    app = create_app(
        RuntimeMode.TEST,
        paths=paths,
        agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "missing",
    )
    repo = app.state.ground_unattended_repository
    _run(repo, RUN)
    _run(repo, CONFLICT)
    shared = _record(
        2, timestamp="2026-12-03T08:00:00.999+00:00", ok=False, timeout=True
    )
    _persist(
        repo,
        "probe-primary",
        [
            _record(1, timestamp=START, ok=True, rtt_ms=0.0),
            shared,
            shared,
            _record(3, timestamp=MID, status="UNKNOWN", ok=False, rtt_ms=None),
        ],
    )
    _persist(
        repo,
        "probe-backup",
        [_record(101, timestamp=START, ip=BACKUP, ok=True, rtt_ms=12.0)],
    )
    # Another durable CT/CW pair reuses the exact same IP during one run.
    _persist(
        repo,
        "raise-one",
        [
            _record(
                105,
                timestamp=START,
                train="train-13",
                mr="mr-cw",
                role="CW",
                ok=True,
                rtt_ms=1,
            )
        ],
        run_id=CONFLICT,
    )
    _persist(
        repo,
        "raise-two",
        [_record(106, timestamp=MID, train="train-14", mr="mr-ct2", ok=True, rtt_ms=1)],
        run_id=CONFLICT,
    )
    other0, other1, other2 = (
        "02-00-00-00-01-00",
        "02-00-00-00-01-01",
        "02-00-00-00-01-02",
    )
    early = "2026-12-03T08:00:00.500+00:00"
    _event(repo, "first", early, early, line=1, old=other0, new=other1)
    _event(repo, "first", early, early, line=1, old=other0, new=other1)
    summaries = {}
    params = {
        "run_id": RUN,
        "train_id": "train-12",
        "mr_id": "mr-ct",
        "target_ip": PRIMARY,
    }
    bounds = {"start_time": START, "end_time": MID}
    with TestClient(app) as client:

        def http(name, endpoint, case, *, code=200):
            response = client.get(
                f"{ROOT}/{endpoint}",
                params=case,
                headers={"X-Request-ID": "e12-fixture"},
            )
            assert response.status_code == code, response.text
            body = response.json()
            receipt = {
                "status": response.status_code,
                "request_id": response.headers.get("X-Request-ID"),
                "json": body,
            }
            summaries[name] = content_sha256(receipt)
            return body

        init = http("initial", "ping-series", {**params, **bounds})
        assert init["diagnostics"]["request_id"] == "e12-fixture"
        assert init["next_cursor"] and init["latest_sequence"] == 3
        assert [p["sample_id"] for p in init["points"]] == [
            "sample-1",
            "sample-2",
            "sample-2",
            "sample-3",
        ]
        assert [p["status"] for p in init["points"]] == [
            "SUCCESS",
            "TIMEOUT",
            "TIMEOUT",
            "UNKNOWN",
        ]
        assert init["points"][0]["rtt_display_ms"] == 0
        assert init["points"][-1]["rtt_display_ms"] is None
        assert len(init["ap_transitions"]) == 1
        assert init["ap_transitions"][0]["new_ap_raw"] == other1
        assert len(init["second_loss_buckets"]) == 2
        assert init["second_loss_buckets"][0]["ping_total"] == 2
        assert init["second_loss_buckets"][0]["ping_lost"] == 1
        backup = http(
            "backup", "ping-series", {**params, **bounds, "target_ip": BACKUP}
        )
        assert {p["target_ip"] for p in backup["points"]} == {BACKUP}
        samples = http(
            "samples_1", "ping-samples", {**params, **bounds, "page_size": 2}
        )
        second_page = http(
            "samples_2", "ping-samples", {**params, **bounds, "page_size": 2, "page": 2}
        )
        assert samples["total"] == second_page["total"] == 4
        assert [p["sample_id"] for p in samples["items"] + second_page["items"]] == [
            "sample-3",
            "sample-2",
            "sample-2",
            "sample-1",
        ]
        edge = http(
            "inclusive_edge",
            "ping-samples",
            {**params, "start_time": MID, "end_time": MID},
        )
        assert [p["sample_id"] for p in edge["items"]] == ["sample-3"]
        pending = http(
            "pending",
            "ping-series/incremental",
            {**params, "cursor": init["next_cursor"]},
        )
        assert pending["points"] == [] and pending["next_cursor"]

        _persist(
            repo,
            "probe-primary",
            [
                _record(4, timestamp=LATER, ok=True, rtt_ms=8.25),
                _record(5, timestamp="2026-12-03T08:00:00.750+00:00", ok=False),
            ],
            append=True,
            count=6,
        )
        # Persist independent late switch evidence, with different observe and receive clocks.
        _event(
            repo,
            "late",
            "2026-12-03T08:00:01.500+00:00",
            END,
            line=2,
            old=other1,
            new=other2,
        )
        _event(
            repo,
            "late",
            "2026-12-03T08:00:01.500+00:00",
            END,
            line=2,
            old=other1,
            new=other2,
        )
        next_page = http(
            "cursor_page_1",
            "ping-series/incremental",
            {**params, "cursor": pending["next_cursor"], "max_points": 1},
        )
        assert [x["sample_id"] for x in next_page["points"]] == [
            "sample-4"
        ] and next_page["has_more"]
        later_page = http(
            "cursor_page_2",
            "ping-series/incremental",
            {**params, "cursor": next_page["next_cursor"], "max_points": 1},
        )
        assert [x["sample_id"] for x in later_page["points"]] == ["sample-5"]
        tail = http(
            "cursor_tail",
            "ping-series/incremental",
            {**params, "cursor": later_page["next_cursor"]},
        )
        assert tail["points"] == []
        updated = http(
            "initial_after_append",
            "ping-series",
            {**params, "start_time": START, "end_time": LATER},
        )
        assert [x["new_ap_raw"] for x in updated["ap_transitions"]] == [other1, other2]
        assert [x["sample_id"] for x in updated["points"]] == [
            "sample-1",
            "sample-5",
            "sample-2",
            "sample-2",
            "sample-3",
            "sample-4",
        ]
        for endpoint in ("ping-series", "ping-series/incremental", "ping-samples"):
            err = http(
                f"conflict:{endpoint}",
                endpoint,
                {"run_id": CONFLICT, "target_ip": PRIMARY},
                code=409,
            )
            assert err["detail"]["code"] == "PING_TARGET_IDENTITY_CONFLICT"
            bad = http(
                f"identity_mismatch:{endpoint}",
                endpoint,
                {**params, "query_identity": encode_ping_query_identity(RUN, BACKUP)},
                code=422,
            )
            assert bad["detail"]["code"] != "PING_TARGET_IDENTITY_CONFLICT"
        cursor_error = http(
            "wrong_cursor",
            "ping-series/incremental",
            {**params, "target_ip": BACKUP, "cursor": init["next_cursor"]},
            code=422,
        )
        assert cursor_error["detail"]["code"] == "RAW_CURSOR_INVALID"
        stale_site = http(
            "site_fence",
            "ping-samples",
            {**params, "expected_site_id": "other-test-site"},
            code=409,
        )
        assert stale_site["detail"]["code"] == "GROUND_SITE_CHANGED"
        empty = http(
            "empty", "ping-samples", {**params, "target_ip": "192.0.2.254", **bounds}
        )
        assert empty["items"] == [] and empty["total"] == 0

        def read_failed(**filters):
            raise RuntimeError("synthetic internal failure")

        for method, endpoint in (
            ("ping_series", "ping-series"),
            ("ping_series_incremental", "ping-series/incremental"),
        ):
            with monkeypatch.context() as scoped:
                scoped.setattr(
                    app.state.ground_unattended_application_service.raw_query,
                    method,
                    read_failed,
                )
                failed = http(f"failed:{endpoint}", endpoint, params, code=500)
                assert failed["detail"]["code"] == "GROUND_PING_QUERY_FAILED"
                assert "synthetic internal failure" not in failed["detail"]["message"]
    print("E12", json.dumps(summaries, sort_keys=True))
