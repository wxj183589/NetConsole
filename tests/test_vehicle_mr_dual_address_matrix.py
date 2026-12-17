from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.models.ap_identity_index import ApIdentityBatchResult, ApIdentityMatch
from netconsole.models.device import Device
from netconsole.models.online_mr_models import OnlineMrConnectionConfig
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.syslog_runtime import SyslogUdpReceiver
from netconsole.services.vehicle_mr_online import (
    H3CComwareV9VehicleMrMeshLinkParser,
    ONLINE_POLICY_DUAL_ACTIVE,
    TRAIN_STATUS_ABNORMAL_SINGLE,
    TRAIN_STATUS_OFFLINE,
    TRAIN_STATUS_ONLINE,
    VehicleMrOnlineCollector,
    VehicleMrOnlineStore,
    VehicleMrTrainState,
    normalize_mac_key,
)


@dataclass(frozen=True)
class _Frame:
    ac_time: str
    ends: tuple[str, ...]


class _LocalAcSimulator:
    """Deterministic local AC output source; no network or device is used."""

    def __init__(self, frames: list[_Frame]) -> None:
        self.frames = frames
        self.index = 0
        self.commands: list[str] = []
        self.closed = False

    def send_command(self, command: str, _timeout: int) -> str:
        self.commands.append(command)
        frame = self.frames[min(self.index, len(self.frames) - 1)]
        if command == "display clock":
            return f"{frame.ac_time} Beijing Thu 12/17/2026"
        if command != "display wlan mesh-link ap":
            return ""
        rows = ["<SIM-AC>display wlan mesh-link ap"]
        for end in frame.ends:
            local_ap, local_mac, peer_mac = {
                "CT": ("AP-CT", "30f5-277a-844f", "74ad-cb9d-3321"),
                "CW": ("AP-CW", "74ad-cb9d-317f", "74ad-cb9d-3171"),
            }[end]
            rows.extend(
                [
                    f"AP name: {local_ap}",
                    " Peer Name              Peer Mac       Local Mac      Status     RSSI Packets(Rx/Tx)",
                    f" 列车01-MR-{end}       {peer_mac}  {local_mac} Forwarding 41   1/1",
                ]
            )
        if self.index < len(self.frames) - 1:
            self.index += 1
        return "\n".join(rows)

    def close(self) -> None:
        self.closed = True


class _IdentitySimulator:
    def resolve_peer_macs(self, macs: list[str], *, ap_role: str) -> ApIdentityBatchResult:
        assert ap_role == "trackside"
        matches = {
            normalize_mac_key(mac): ApIdentityMatch(
                status="matched",
                identity_revision=11,
                query_mac=normalize_mac_key(mac) or "",
                matched_entity_id=f"ap:{normalize_mac_key(mac)}",
                effective_ap_name="AP-" + ("CT" if "844f" in mac else "CW"),
                effective_ap_mac=normalize_mac_key(mac) or "",
                station="模拟站",
                station_source="test_fixture",
                matched_alias_type="exact",
                matched_source="test_fixture",
                match_confidence=100,
            )
            for mac in macs
            if normalize_mac_key(mac)
        }
        return ApIdentityBatchResult(
            revision=11,
            index_status="ready",
            requested_count=len(macs),
            normalized_count=len(matches),
            distinct_count=len(matches),
            matched_count=len(matches),
            unresolved_count=0,
            ambiguous_count=0,
            invalid_count=0,
            matches=matches,
        )


def test_dual_address_mr_state_matrix_persists_and_replays_isolated_history(tmp_path: Path) -> None:
    paths = PathResolver(tmp_path)
    store = VehicleMrOnlineStore(paths, "site-a")
    simulator = _LocalAcSimulator(
        [
            _Frame("10:00:00", ("CT", "CW")),  # both online
            _Frame("10:00:01", ()),  # both offline
            _Frame("10:00:02", ("CT",)),  # one address offline
            _Frame("10:00:03", ("CT", "CW")),  # recovery
        ]
    )
    ac = Device(id=7, name="SIM-AC", device_type="AC", primary_address="192.0.2.10")
    config = OnlineMrConnectionConfig(
        site="site-a", mr_id="train-01", mr_name="列车01", safe_mr_name="train-01",
        device_id=7, device_name="SIM-AC", host="192.0.2.10", reconnect_interval=0,
    )
    collector = VehicleMrOnlineCollector(
        ac=ac,
        site_name="site-a",
        interval_seconds=3,
        store=store,
        registered_trains={
            "列车01": VehicleMrTrainState(
                "列车01", "01", True, online_policy=ONLINE_POLICY_DUAL_ACTIVE
            )
        },
        identity_query_service=_IdentitySimulator(),
        mapping_lookup={},
        connection_config=config,
        connection_factory=lambda _config: simulator,
        parser=H3CComwareV9VehicleMrMeshLinkParser(),
    )
    collector.session_id = store.create_session(ac, 3)
    collector.connection = simulator

    snapshots = [collector.run_once() for _ in range(4)]
    states = [snapshot.trains[0] for snapshot in snapshots]

    assert [state.status for state in states] == [
        TRAIN_STATUS_ONLINE,
        TRAIN_STATUS_OFFLINE,
        TRAIN_STATUS_ABNORMAL_SINGLE,
        TRAIN_STATUS_ONLINE,
    ]
    assert states[2].status_reason == "tc2_missing"
    assert states[0].tc1.seen and states[0].tc2.seen
    assert not states[1].tc1.seen and not states[1].tc2.seen
    assert states[3].tc1.seen and states[3].tc2.seen
    assert simulator.commands.count("display wlan mesh-link ap") == 4

    replay = VehicleMrOnlineStore(paths, "site-a")
    current = replay.list_current_states()
    events = replay.list_events("列车01", limit=20)
    with sqlite3.connect(replay.db_path) as connection:
        snapshot_count = connection.execute(
            "SELECT COUNT(*) FROM vehicle_mr_online_snapshots"
        ).fetchone()[0]
        link_count = connection.execute(
            "SELECT COUNT(*) FROM vehicle_mr_online_links"
        ).fetchone()[0]

    assert current[0].status == TRAIN_STATUS_ONLINE
    assert snapshot_count == 4
    assert link_count == 5
    assert {event["event_type"] for event in events} >= {"online", "offline"}
    assert replay.query_events(
        "列车01", "2026-12-17 09:59:00", "2026-12-17 10:01:00"
    )


def test_dual_address_syslog_sources_conflicts_changes_and_site_scope(tmp_path: Path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "site-a" / "index.sqlite", site_id="site-a")
    receiver = SyslogUdpReceiver(repository=repository, site_id="site-a")
    ct = {
        "device_uuid": "mr-ct",
        "device_id": 1,
        "device_name": "MR-01-CT",
        "train_id": "train-01",
        "train_no": "01",
        "mr_role": "CT",
    }
    cw = {
        "device_uuid": "mr-cw",
        "device_id": 2,
        "device_name": "MR-01-CW",
        "train_id": "train-01",
        "train_no": "01",
        "mr_role": "CW",
    }
    receiver._endpoint_by_ip = {
        "192.0.2.1": [{**ct, "management_ip": "192.0.2.1", "backup_management_ip": "192.0.2.3"}],
        "192.0.2.3": [{**ct, "management_ip": "192.0.2.1", "backup_management_ip": "192.0.2.3"}],
        "192.0.2.2": [{**cw, "management_ip": "192.0.2.2", "backup_management_ip": "192.0.2.4"}],
        "192.0.2.4": [{**cw, "management_ip": "192.0.2.2", "backup_management_ip": "192.0.2.4"}],
        "192.0.2.99": [ct, cw],
    }
    receiver._endpoint_by_hostname = {
        "mr-01-ct": [ct],
        "mr-01-cw": [cw],
        "mr-other": [{"device_uuid": "mr-other", "train_id": "train-other"}],
    }

    ct_by_primary, ct_status = receiver._resolve_identity("192.0.2.1", "MR-01-CT")
    ct_by_backup, backup_status = receiver._resolve_identity("192.0.2.3", "MR-01-CT")
    cw_by_backup, cw_status = receiver._resolve_identity("192.0.2.4", "MR-01-CW")
    conflict, conflict_status = receiver._resolve_identity("192.0.2.99", "MR-OTHER")
    changed, changed_status = receiver._resolve_identity("192.0.2.5", "UNKNOWN-HOST")

    assert ct_by_primary and ct_by_primary["device_uuid"] == "mr-ct"
    assert ct_by_backup and ct_by_backup["device_uuid"] == "mr-ct"
    assert cw_by_backup and cw_by_backup["device_uuid"] == "mr-cw"
    assert (ct_status, backup_status, cw_status) == (
        "VERIFIED", "VERIFIED", "VERIFIED"
    )
    assert conflict is None and conflict_status == "IDENTITY_CONFLICT"
    assert changed is None and changed_status == "UNIDENTIFIED"

    receiver._endpoint_by_ip["192.0.2.5"] = [ct]
    changed_after_update, updated_status = receiver._resolve_identity("192.0.2.5", "MR-01-CT")
    assert changed_after_update and changed_after_update["device_uuid"] == "mr-ct"
    assert updated_status == "VERIFIED"
    assert receiver.site_id == "site-a"
