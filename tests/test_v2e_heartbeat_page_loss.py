"""Same-fixture HTTP characterization of paging the Heartbeat loss detail."""

from __future__ import annotations

import json
import os
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories import ground_unattended_repository as store
from netconsole.services.rail_transit import engineering_context_query_service
from netconsole.services.rail_transit.trackside_ap_business_snapshot import (
    content_sha256,
)
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService

ROUTE = "/api/rail-transit/ground-unattended/heartbeat"
RUN = "historical-heartbeat-e10"
LOW, CLEAR, TIE, HIGH = (
    "2026-12-02T00:00:01+00:00",
    "2026-12-02T00:00:02+00:00",
    "2026-12-02T00:00:03+00:00",
    "2026-12-02T00:00:04+00:00",
)
TRAIN_COUNT = 54


def _seed(repository):
    repository.create_or_get_run(
        run_id=RUN,
        run_date=LOW[:10],
        state="COMPLETED",
        scheduled_start_at=LOW,
        scheduled_end_at=HIGH,
    )
    repository.update_run(RUN, actual_started_at=LOW, actual_ended_at=HIGH)
    revision = repository.heartbeat_inventory_state()["revision"]
    repository.apply_heartbeat_inventory_action(
        "CLEAR_DATA", expected_revision=revision
    )
    trains, endpoints, pictures, losses = [], [], [], []
    for index in range(1, TRAIN_COUNT + 1):
        train_id = f"train-{index:02}"
        trains.append({"train_id": train_id, "train_no": str(index)})
        member_states = {}
        for member_index, role in enumerate(("CT", "CW"), 1):
            mr_id = f"fixture-{index:02}-{role}"
            status = (
                "ONLINE"
                if role == "CT"
                else ("GAP" if index == TRAIN_COUNT else "UNKNOWN")
            )
            member_states[role] = status
            primary, backup = (
                f"192.0.2.{index * 2 + member_index}",
                f"198.51.100.{index * 2 + member_index}",
            )
            endpoints.append(
                {
                    "device_uuid": mr_id,
                    "train_id": train_id,
                    "device_name": mr_id,
                    "mr_role": role,
                    "management_ip": primary,
                    "backup_management_ip": backup,
                    "backup_monitoring_strategy": "MONITOR",
                }
            )
            payload = {
                "mr_uuid": mr_id,
                "train_id": train_id,
                "role": role,
                "status": status,
                "ip_states": [
                    {
                        "ip": primary,
                        "connection_state": "UNKNOWN" if status == "GAP" else status,
                        "sent_count": 9,
                        "received_count": 8 if role == "CT" else 0,
                        "lost_count": 1 if role == "CT" else 0,
                        "last_probe_at": HIGH,
                    },
                    {"ip": backup, "connection_state": "UNKNOWN"},
                ],
            }
            pictures.append(
                {"entity_type": "MR", "entity_id": mr_id, "snapshot": payload}
            )
            if index == 1 and role == "CT":
                # Legacy durable payloads can duplicate a logical MR under a
                # distinct stored key; B must still query it as one identity.
                pictures.append(
                    {
                        "entity_type": "MR",
                        "entity_id": mr_id + "-legacy",
                        "snapshot": payload,
                    }
                )
            count = 206 if index == 1 else 7
            for number, started in enumerate([LOW, CLEAR] + [TIE] * count):
                losses.append(
                    {
                        "event_key": f"{mr_id}:{number:03}",
                        "run_id": RUN,
                        "mr_id": mr_id,
                        "train_id": train_id,
                        "mr_role": role,
                        "action": "OPEN",
                        "started_at": started,
                        "observed_at": started,
                        "loss_count": 1,
                        "target_ip": primary if number % 2 else backup,
                    }
                )
            if index == 2 and role == "CW":
                losses.append(
                    {
                        **losses[-1],
                        "event_key": "wrong-run",
                        "run_id": "unrelated",
                        "started_at": HIGH,
                        "observed_at": HIGH,
                    }
                )
        if index != 1:  # first train is the legacy missing-aggregate case
            pictures.append(
                {
                    "entity_type": "TRAIN",
                    "entity_id": train_id,
                    "snapshot": {
                        "train_id": train_id,
                        "status": "UNKNOWN",
                        "mr_states": member_states,
                    },
                }
            )
    repository.sync_inventory(trains=trains, endpoints=endpoints)
    repository.upsert_heartbeat_snapshots(RUN, pictures, updated_at=HIGH)
    repository.apply_ping_loss_events(losses)
    # Other site and same run/MR in the same durable table test predicate ownership.
    foreign = store.GroundUnattendedRepository(
        repository.db_path, site_id="foreign-test"
    )
    foreign.apply_ping_loss_events(
        [{**losses[2], "event_key": "wrong-site", "started_at": HIGH}]
    )


class FixtureClock(datetime):
    @classmethod
    def now(cls, tz=None):
        fixed = datetime.fromisoformat(HIGH)
        return fixed.astimezone(tz) if tz else fixed.astimezone().replace(tzinfo=None)


def _fixture_root(tmp_path, mode):
    # Optional serial A/B against the same exact fixture; ordinary pytest always
    # uses its own empty directory. Selector is strictly an E10 disposable tmpdir.
    if not (shared := os.environ.get("NETCONSOLE_E10_SHARED_FIXTURE")):
        return tmp_path
    folder = Path(shared).resolve(strict=True)
    assert folder.parent == Path("/tmp") and folder.name.startswith("netconsole-e10.")
    assert (folder / ".fixture-owner").read_text(
        encoding="utf-8"
    ) == "disposable-e10-test"
    chosen = folder / mode
    assert chosen.resolve().parent == folder and not chosen.is_symlink()
    return chosen


def _fixture_digest(repo):
    inventory = repo.inventory_snapshot()
    return content_sha256(
        {
            "run": repo.get_run(RUN),
            "clear_boundary": inventory.state,
            "inventory": inventory.inventory(include_removed=True),
            "history_snapshots": repo.list_heartbeat_snapshots(RUN),
            "resident_snapshots": repo.list_heartbeat_snapshots("heartbeat-resident"),
            "loss_history": repo.list_ping_loss_intervals(RUN, limit=5000),
            "loss_resident": repo.list_ping_loss_intervals(
                "heartbeat-resident", limit=5000
            ),
        }
    )


@pytest.mark.parametrize("mode", ["historical", "resident_empty"])
def test_actual_heartbeat_loss_detail_after_paging(tmp_path, monkeypatch, mode):
    baseline = os.environ.get("NETCONSOLE_E10_BASELINE") == "1"
    root = _fixture_root(tmp_path, mode)
    paths = PathResolver(app_root=root / "app", data_root=root / "data")
    for key, value in (
        ("RUNTIME_MODE", "test"),
        ("DATA_ROOT", str(paths.data_root)),
        ("COLLECTION_MODE", "disabled"),
        ("ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(f"NETCONSOLE_{key}", value)
    monkeypatch.setattr(store, "_now", lambda: CLEAR)
    monkeypatch.setattr(engineering_context_query_service, "datetime", FixtureClock)
    app = create_app(
        RuntimeMode.TEST,
        paths=paths,
        agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "not-a-frontend",
    )
    repo = app.state.ground_unattended_repository
    if repo.get_run(RUN) is None:
        _seed(repo)
    input_digest = _fixture_digest(repo)
    counts = Counter()
    current = ""
    original_decode = store._decode_row
    original_conn = store.GroundUnattendedRepository._read_connection
    original_loss = store.GroundUnattendedRepository.list_ping_loss_intervals_by_mr

    def decoded(row):
        result = original_decode(row)
        if "row_number" in result and "event_key" in result:
            counts[current, "decoded"] += 1
        return result

    def read_details(self, run_id, mr_ids, **kwargs):
        values = tuple(mr_ids)
        counts[current, "distinct_requested_mrs"] += len(set(values))
        return original_loss(self, run_id, values, **kwargs)

    @contextmanager
    def traced(self):
        with original_conn(self) as conn:
            if self.db_path == repo.db_path:
                key = current

                def trace(sql):
                    if (
                        "ROW_NUMBER() OVER" in sql
                        and "ground_unattended_ping_loss_intervals" in sql
                    ):
                        counts[key, "selects"] += 1

                factory = conn.row_factory

                def count_rows(cursor, row):
                    if any(c[0] == "row_number" for c in cursor.description) and any(
                        c[0] == "event_key" for c in cursor.description
                    ):
                        counts[key, "sqlite_rows"] += 1
                    return factory(cursor, row)

                conn.set_trace_callback(trace)
                conn.row_factory = count_rows
            yield conn

    monkeypatch.setattr(store, "_decode_row", decoded)
    monkeypatch.setattr(store.GroundUnattendedRepository, "_read_connection", traced)
    monkeypatch.setattr(
        store.GroundUnattendedRepository, "list_ping_loss_intervals_by_mr", read_details
    )
    output = {}
    with TestClient(app) as client:
        if mode == "resident_empty":
            current = "resident"
            response = client.get(ROUTE)
            assert response.status_code == 200
            live = response.json()
            assert live["run_id"] == "heartbeat-resident"
            assert live["mr_counts"]["UNKNOWN"] == 108
            assert not any(x["loss_events"] for x in live["mrs"])
            assert counts[current, "distinct_requested_mrs"] == (
                108 if baseline else 100
            )
            output[current] = {"digest": content_sha256(live)}
        else:
            for current, params in (
                ("defaults", {}),
                ("p1", {"page_size": 1}),
                ("p2", {"page": 2, "page_size": 1}),
                (
                    "role",
                    {
                        "role": "CW",
                        "query": "fixture-01-CW",
                        "status": "UNKNOWN",
                        "abnormal_only": True,
                    },
                ),
                ("legacy_mode", {"data_mode": None, "page_size": 1}),
                ("empty", {"page": 55, "page_size": 1}),
                ("filtered_out", {"query": "nonexistent"}),
                ("all", {"page_size": 200}),
            ):
                payload = {"run_id": RUN, "data_mode": "HISTORICAL_PLAYBACK", **params}
                response = client.get(
                    ROUTE, params={k: v for k, v in payload.items() if v is not None}
                )
                assert response.status_code == 200
                body = response.json()
                assert body["total_mrs"] == 109 and body["mr_counts"]["UNKNOWN"] == 53
                assert body["mr_counts"]["GAP"] == 1
                global_stats = (
                    body["heartbeat_statistics"],
                    body["mr_counts"],
                    body["train_counts"],
                )
                if current == "defaults":
                    totals = global_stats
                    assert body["page_size"] == 50 and len(body["trains"]) == 50
                assert global_stats == totals
                assert totals[0]["lost_count"] == 55
                if current in {"p1", "role", "legacy_mode"}:
                    assert body["trains"][0]["status"] == "UNKNOWN"
                    assert [m["role"] for m in body["mrs"]] == ["CT", "CT", "CW"]
                    first, duplicate, remote = body["mrs"]
                    assert remote["status"] == "UNKNOWN"
                    assert [i["connection_state"] for i in first["ip_states"]] == [
                        "ONLINE",
                        "UNKNOWN",
                    ]
                    assert (
                        len(first["loss_events"])
                        == len(duplicate["loss_events"])
                        == len(remote["loss_events"])
                        == 200
                    )
                    assert first["loss_events"] == duplicate["loss_events"]
                    assert [e["event_key"] for e in first["loss_events"]] == [
                        f"fixture-01-CT:{i:03}" for i in range(207, 7, -1)
                    ]
                    assert {e["target_ip"] for e in first["loss_events"]} == {
                        first["management_ip"],
                        first["backup_management_ip"],
                    }
                    assert {e["started_at"] for e in first["loss_events"]} == {TIE}
                if current == "p2":
                    assert {m["role"] for m in body["mrs"]} == {"CT", "CW"}
                    assert {m["train_id"] for m in body["mrs"]} == {"train-02"}
                    assert all(len(m["loss_events"]) == 7 for m in body["mrs"])
                if current == "all":
                    gap = next(
                        m for m in body["mrs"] if m["mr_uuid"] == "fixture-54-CW"
                    )
                    assert (
                        gap["status"] == "GAP"
                        and gap["ip_states"][1]["connection_state"] == "UNKNOWN"
                    )
                if current in {"empty", "filtered_out"}:
                    assert not body["mrs"] and not body["trains"]
                assert not any(
                    e["event_key"] in {"wrong-site", "wrong-run"}
                    or e["started_at"] in {LOW, CLEAR}
                    for mr in body["mrs"]
                    for e in mr["loss_events"]
                )
                output[current] = {"digest": content_sha256(body)}
            assert (
                client.get(ROUTE, params={"run_id": RUN, "page_size": 201}).status_code
                == 422
            )
    assert _fixture_digest(repo) == input_digest
    for key in output:
        measurements = {
            name: counts[key, name]
            for name in ("selects", "sqlite_rows", "decoded", "distinct_requested_mrs")
        }
        assert measurements["sqlite_rows"] == measurements["decoded"]
        output[key].update(measurements)
    if mode == "historical":
        for key, expected_mrs, expected_rows in (
            ("defaults", 100, 1086),
            ("p1", 2, 400),
            ("p2", 2, 14),
            ("role", 2, 400),
            ("legacy_mode", 2, 400),
            ("empty", 0, 0),
            ("filtered_out", 0, 0),
            ("all", 108, 1142),
        ):
            assert output[key]["distinct_requested_mrs"] == (
                108 if baseline else expected_mrs
            )
            assert output[key]["sqlite_rows"] == (1142 if baseline else expected_rows)
            assert output[key]["selects"] == int(baseline or expected_rows > 0)
    print(
        "E10",
        json.dumps(
            {"mode": mode, "input_digest": input_digest, "cases": output},
            sort_keys=True,
        ),
    )
