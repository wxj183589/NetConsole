"""脱敏杭州10号线规模回归。

基准来自只读旧资料 ``E:/1/1.5.29-old-hzl10-data.7z`` 的统计摘要；测试只在
临时 V2 局点构造等价规模，不读取、迁移或改写旧版数据库，也不复制原始标识。
"""

from __future__ import annotations

from contextlib import closing
from threading import Event
from time import perf_counter

import pytest

from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_trackside_ap import (
    read_trackside_ap_business,
    read_trackside_ap_inventory_summary,
)
from test_v2_integer_foundation import isolated  # noqa: F401


HZ10_REFERENCE = {
    "ac": 3,
    "switch": 31,
    "mr": 42,
    "fit_ap": 950,
    "fit_ap_online": 949,
    "fit_ap_offline": 1,
    "planned_ap": 669,
    "ports": 3264,
    "lldp_neighbors": 1041,
    "optical_modules": 2530,
    "task_snapshots": 67,
    "task_events": 9759,
}


@pytest.fixture
def hz10_scale(isolated):  # noqa: F811
    site = foundation.initialize_integer_site(isolated, 10)
    line = site.register_organization("HZ10脱敏线路", "line")
    facilities = [
        site.register_organization(f"HZ10站点-{index:02d}", "station", line)
        for index in range(1, 14)
    ]
    # Same display name across different facility kinds must remain separable
    # by integer organization identity.
    same_name_station = site.register_organization("HZ10共名设施", "station", line)
    depot = site.register_organization("HZ10车辆段", "depot", line)
    same_name_depot = site.register_organization("HZ10共名设施", "depot", line)
    parking = site.register_organization("HZ10停车场", "parking_yard", line)
    facilities.extend((same_name_station, depot, same_name_depot, parking))

    segment = site.register_rail_segment(facilities[0], facilities[1], "up")
    with closing(site._open("static", writable=True)) as static, static:
        static.execute("BEGIN IMMEDIATE")
        static.executemany(
            "INSERT INTO devices(name, kind, org_id) VALUES (?, ?, ?)",
            [(f"HZ10-AC-{index:02d}", "ac", line) for index in range(1, HZ10_REFERENCE["ac"] + 1)]
            + [
                (f"HZ10-SW-{index:02d}", "switch", facilities[index % len(facilities)])
                for index in range(1, HZ10_REFERENCE["switch"] + 1)
            ]
            + [
                (f"HZ10-MR-{index:02d}", "mr", depot if index % 2 else parking)
                for index in range(1, HZ10_REFERENCE["mr"] + 1)
            ]
            + [
                (
                    f"HZ10-FIT-AP-{index:04d}",
                    "fit_ap",
                    facilities[(index - 1) % len(facilities)],
                )
                for index in range(1, HZ10_REFERENCE["fit_ap"] + 1)
            ],
        )
        ac_ids = [
            row[0]
            for row in static.execute(
                "SELECT device_id FROM devices WHERE kind='ac' ORDER BY device_id"
            )
        ]
        ap_ids = [
            row[0]
            for row in static.execute(
                "SELECT device_id FROM devices WHERE kind='fit_ap' ORDER BY device_id"
            )
        ]
        switch_ids = [
            row[0]
            for row in static.execute(
                "SELECT device_id FROM devices WHERE kind='switch' ORDER BY device_id"
            )
        ]
        static.executemany(
            "INSERT INTO fit_ap_ac(fit_ap_id, ac_id) VALUES (?, ?)",
            [(ap_id, ac_ids[index % len(ac_ids)]) for index, ap_id in enumerate(ap_ids)],
        )
        static.executemany(
            "INSERT INTO fit_ap_segments(fit_ap_id, segment_id) VALUES (?, ?)",
            [(ap_id, segment) for ap_id in ap_ids[: HZ10_REFERENCE["planned_ap"]]],
        )
        port_rows = []
        for index, switch_id in enumerate(switch_ids):
            count = 114 if index == 0 else 105
            port_rows.extend((switch_id, f"Ten-GigabitEthernet1/0/{port}") for port in range(1, count + 1))
        assert len(port_rows) == HZ10_REFERENCE["ports"]
        static.executemany("INSERT INTO ports(device_id, name) VALUES (?, ?)", port_rows)

    scope = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    return site, scope, facilities, ap_ids


def test_hz10_static_scale_keeps_facility_identity_and_resource_counts(hz10_scale):
    site, scope, facilities, ap_ids = hz10_scale
    summary = read_trackside_ap_inventory_summary(scope)
    assert summary == {
        "inventory_count": HZ10_REFERENCE["fit_ap"],
        "planned_count": HZ10_REFERENCE["planned_ap"],
        "assigned_station_count": HZ10_REFERENCE["fit_ap"],
        "linked_ac_count": HZ10_REFERENCE["fit_ap"],
    }

    with closing(site._open("static")) as static:
        assert static.execute("SELECT count(*) FROM ports").fetchone()[0] == HZ10_REFERENCE["ports"]
        assert static.execute("SELECT count(*) FROM fit_ap_ac").fetchone()[0] == HZ10_REFERENCE["fit_ap"]
        assert static.execute("SELECT count(*) FROM fit_ap_segments").fetchone()[0] == HZ10_REFERENCE["planned_ap"]

    same_name_counts = {
        org_id: read_trackside_ap_inventory_summary(scope, station_id=org_id)["inventory_count"]
        for org_id in (facilities[-4], facilities[-2])
    }
    assert set(same_name_counts) == {facilities[-4], facilities[-2]}
    assert sum(same_name_counts.values()) > 0

    pages = []
    cursor = None
    started = perf_counter()
    while True:
        page = read_trackside_ap_business(scope, after_id=cursor, limit=40)
        pages.extend(page["items"])
        if page["next_cursor"] is None:
            break
        cursor = decode_id(page["next_cursor"])
    elapsed = perf_counter() - started

    ids = [row["fit_ap_id"] for row in pages]
    assert len(pages) == HZ10_REFERENCE["fit_ap"]
    assert ids == sorted(ids, key=decode_id)
    assert len(set(ids)) == HZ10_REFERENCE["fit_ap"]
    assert len({row["ac_id"] for row in pages}) == HZ10_REFERENCE["ac"]
    assert sum(row["planning_state"] == "segment_recorded" for row in pages) == HZ10_REFERENCE["planned_ap"]
    assert all(
        row["association_state"] == row["ap_optical_state"] == "unavailable"
        and row["updated_at"] is None
        for row in pages
    )
    print(
        f"HZ10 V2 static scale: resources={len(pages)} pages={(len(pages) + 39) // 40} "
        f"planned={HZ10_REFERENCE['planned_ap']} ports={HZ10_REFERENCE['ports']} "
        f"elapsed_ms={elapsed * 1000:.2f}"
    )

