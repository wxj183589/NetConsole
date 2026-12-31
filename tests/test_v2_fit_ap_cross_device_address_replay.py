"""B214/D12-06: isolated G0 Product proof, not Dot field chronology or G2.

Native handles and SSH are emulated by B213's fixtures. Registration, DHCP,
collection, Current and cold History/Raw reads retain the real Product paths.
Optical facts are receipt-reparsed observations, not an assumed Facts table.
"""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
from time import time_ns
from types import SimpleNamespace

from netconsole.backend import v2_product_fit_ap_optical_approval as optical_approval
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_collection_raw_evidence, read_collection_task,
)
from test_v2_fit_ap_retired_dhcp_replay import _OPTICAL, _optical_product
from test_v2_product_fit_ap_discovery import (
    _AC_RESOURCES, _AP_IP, _HEADERS, _place_registered_fit_ap, _stores,
    discovered,  # noqa: F401
)
from test_v2_runtime_metadata_write import admitted  # noqa: F401


def test_new_physical_ap_reuses_closed_address_without_inheriting_history(discovered, monkeypatch):  # noqa: F811
    f = discovered
    original_outputs = dict(f.outputs)
    started = time_ns()
    evidence = {}
    calls = []
    power = -7.55

    @contextmanager
    def transport(slot, *, credential_provider, **_options):
        assert credential_provider(slot.target).target == slot.target
        calls.append((slot.target.request.fit_ap_id, slot.target.request.address_id, slot.target.approved_address))

        def send(command, **_kwargs):
            assert command == "display transceiver diagnosis interface"
            return (
                "GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
                "Current diagnostic parameters:\r\n"
                "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
                f"43       3.31       6.10     {power}         -6.09\r\n"
            )

        yield SimpleNamespace(host=slot.target.approved_address, send_command_timing=send)

    monkeypatch.setattr(optical_approval, "open_native_fit_ap_ssh_session", transport)

    def remember(task):
        with f.owner.hold_site() as (site, _, __):
            saved = (read_collection_task(site, task), read_collection_history_task(site, task),
                     read_collection_raw_evidence(site, task))
        assert saved[0].outcome == saved[1].outcome == "OBSERVED"
        assert saved[2][1] and saved[0].fact_count > 0
        evidence[task] = saved
        return task

    def observe(key):
        task, picked = f.collect(key * 32)
        remember(task)
        return picked

    def raw_files():
        return {path.relative_to(f.site.directory): path.read_bytes()
                for path in (f.site.directory / "raw").rglob("*") if path.is_file()}

    def scope(device, address, owner):
        return {"site_id": "8", "requested_launch_id": owner.launch_id,
                "fit_ap_id": str(device), "address_id": str(address)}

    def collect_optical(device, address, key):
        with _optical_product(f.owner) as (client, coordinator):
            query = scope(device, address, f.owner)
            empty = client.get(_OPTICAL, params=query, headers=_HEADERS)
            assert empty.status_code == 200 and empty.json()["items"] == [], empty.text
            prepared = coordinator.prepare(device, address, key * 32)
            coordinator.provide(key * 32, prepared, 22, "fixture", "synthetic")
            result = client.post(_OPTICAL + "/collect", params=query, headers=_HEADERS | {
                "x-netconsole-optical-request": key * 32,
            })
            assert result.status_code == 200 and result.json()["status"] == "observed", result.text
            current = client.get(_OPTICAL, params=query, headers=_HEADERS)
            assert current.status_code == 200 and current.json()["items"][0]["rx_dbm"] == power, current.text
        return remember(int(result.json()["task_id"]))

    initial = observe("b")
    first = f.register(initial)
    assert first.status_code == 200, first.text
    ap1, x1 = (int(first.json()[key]) for key in ("device_id", "address_id"))
    task1 = collect_optical(ap1, x1, "1")

    def second_ap_outputs():
        return {key: value.replace("AP-01", "AP-02").replace(initial["serial_number"], "SN-SECOND").replace(
            "0011-2233-4455", "0011-2233-4466",
        ) for key, value in original_outputs.items()}

    f.outputs.update(second_ap_outputs())
    occupied = observe("c")
    before, raw_before = _stores(f.site), raw_files()
    receipt_before = f.owner.static_receipt
    rejected = f.register(occupied)
    assert rejected.status_code == 409 and "同一地址" in rejected.json()["detail"], rejected.text
    assert _stores(f.site) == before and raw_files() == raw_before
    assert f.owner.static_receipt == receipt_before

    moved_ip = "192.0.2.42"
    f.outputs.update({key: value.replace(_AP_IP, moved_ip) for key, value in original_outputs.items()})
    moved = observe("d")
    response = f.client.post(_AC_RESOURCES + "/change-address", params=f.query, headers=_HEADERS, json=moved | {
        "fit_ap_id": str(ap1), "expected_address_id": str(x1),
        "expected_address": _AP_IP, "replacement_address": moved_ip,
    })
    assert response.status_code == 200, response.text
    y1 = int(response.json()["address_id"])
    station, segment = _place_registered_fit_ap(f, ap1)

    f.outputs.update(second_ap_outputs())
    fresh = observe("e")
    registered = f.register(fresh)
    assert registered.status_code == 200 and registered.json()["status"] == "registered", registered.text
    ap2, x2 = (int(registered.json()[key]) for key in ("device_id", "address_id"))
    assert ap2 > ap1 and x2 > y1 > x1
    power = -12.25
    task2 = collect_optical(ap2, x2, "2")
    assert task1 != task2

    with f.owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT device_id,name,org_id,retired FROM devices WHERE device_id IN (?,?) ORDER BY device_id",
                          (ap1, ap2)).fetchall() == [
            (ap1, "Registered AP Name", station, 0), (ap2, "AP-02", None, 0),
        ]
        assert db.execute("SELECT address_id,device_id,address FROM management_addresses WHERE device_id IN (?,?) ORDER BY address_id",
                          (ap1, ap2)).fetchall() == [(x1, ap1, _AP_IP), (y1, ap1, moved_ip), (x2, ap2, _AP_IP)]
        periods = db.execute("SELECT address_id,opened_at_ns,closed_at_ns,successor_address_id "
                             "FROM management_address_periods ORDER BY address_id").fetchall()
        assert len(periods) == 2
        assert periods[0] == (x1, None, periods[1][1], y1)
        assert periods[1] == (y1, periods[0][2], None, None)
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='device_replacements'").fetchone():
            assert db.execute("SELECT * FROM device_replacements").fetchall() == []
        assert db.execute("SELECT fit_ap_id,segment_id FROM fit_ap_segments WHERE fit_ap_id IN (?,?)",
                          (ap1, ap2)).fetchall() == [(ap1, segment)]
        assert db.execute("SELECT fit_ap_id FROM fit_ap_point_metadata WHERE fit_ap_id IN (?,?)",
                          (ap1, ap2)).fetchall() == [(ap1,)]
        assert db.execute("SELECT fit_ap_id,mac FROM fit_ap_mac_periods ORDER BY fit_ap_id").fetchall() == [
            (ap1, "001122334455"), (ap2, "001122334466"),
        ]

    cold = f.admission()
    before, raw_before = _stores(f.site), raw_files()
    with _optical_product(cold) as (client, _):
        query = {"site_id": "8", "requested_launch_id": cold.launch_id}
        old = client.get(_OPTICAL, params=scope(ap1, x1, cold), headers=_HEADERS)
        assert old.status_code == 403, old.text
        moved_current = client.get(_OPTICAL, params=scope(ap1, y1, cold), headers=_HEADERS)
        assert moved_current.status_code == 200 and moved_current.json()["items"] == [], moved_current.text
        current = client.get(_OPTICAL, params=scope(ap2, x2, cold), headers=_HEADERS)
        assert current.status_code == 200 and current.json()["items"][0]["rx_dbm"] == -12.25, current.text
        for device, address, task, expected_power in ((ap1, x1, task1, -7.55), (ap2, x2, task2, -12.25)):
            selected = scope(device, address, cold)
            history = client.get(_OPTICAL + "/local-history", params=selected | {
                "from_ns": str(started), "before_ns": str(time_ns() + 1),
            }, headers=_HEADERS)
            assert history.status_code == 200, history.text
            row, = history.json()["items"]
            item, raw, receipt = evidence[task][2]
            assert (int(row["task_id"]), int(row["session_id"]), int(row["source_id"]), int(row["generation_id"]),
                    row["address"], row["raw_receipt_sha256"]) == (
                task, item.session_id, item.source_id, item.generation_id, _AP_IP, sha256(receipt).hexdigest(),
            )
            assert row["observations"][0]["rx_dbm"] == expected_power
            metadata = json.loads(receipt)
            target = metadata["capture"]["target"]
            assert (target["fit_ap_id"], target["address_id"], metadata["address"]) == (device, address, _AP_IP)
            assert metadata["raw_sha256"] == sha256(raw).hexdigest()
            raw_scope = selected | {"ac_id": str(f.ac_id), "session_id": str(item.session_id),
                                    "receipt_sha256": item.raw_receipt_sha256}
            path = f"{_OPTICAL}/local-history/{task}/raw"
            replay = client.get(path, params=raw_scope, headers=_HEADERS)
            assert replay.status_code == 200 and replay.content == raw, replay.text
            for wrong in ({"fit_ap_id": str(ap2 if device == ap1 else ap1)},
                          {"address_id": str(x2 if address == x1 else x1)},
                          {"session_id": str(item.session_id + 1000)},
                          {"receipt_sha256": "f" * 64}):
                assert client.get(path, params=raw_scope | wrong, headers=_HEADERS).status_code in (404, 503)
        for task, (_, _, (item, raw, _receipt)) in evidence.items():
            summary = client.get(f"/api/v2/integer/tasks/{task}", params=query, headers=_HEADERS)
            assert summary.status_code == 200, summary.text
            saved = summary.json()["task"]
            assert (int(saved["session_id"]), saved["outcome"]) == (item.session_id, "OBSERVED")
            replay = client.get(f"/api/v2/integer/tasks/history/{task}/raw", params=query | {
                "session_id": str(item.session_id), "receipt_sha256": item.raw_receipt_sha256,
            }, headers=_HEADERS)
            assert replay.status_code == 200 and replay.content == raw, replay.text
    with cold.hold_site() as (site, _, __):
        for task, expected in evidence.items():
            assert (read_collection_task(site, task), read_collection_history_task(site, task),
                    read_collection_raw_evidence(site, task)) == expected
    assert _stores(f.site) == before and raw_files() == raw_before
    assert calls == [(ap1, x1, _AP_IP), (ap2, x2, _AP_IP)]
