"""One synthetic Product chain: DHCP round trip, replacement, retirement, cold replay.

Reuse native-handle emulation and synthetic SSH only; all business mutations and
captures use the enrolled Catalog/Owner paths. This is not a Windows crash test.
"""

from contextlib import closing, contextmanager
from hashlib import sha256
from time import time_ns
from types import SimpleNamespace

from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_fit_ap_optical_approval as optical_approval
from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_collection_raw_evidence, read_collection_task,
)
from test_v2_product_fit_ap_discovery import (
    _AC_RESOURCES, _AP_IP, _AP_MAC, _CATALOG, _HEADERS,
    _place_registered_fit_ap, discovered,  # noqa: F401
)
from test_v2_runtime_metadata_write import admitted  # noqa: F401


_OPTICAL = _CATALOG + "/fit-ap-optical"


@contextmanager
def _optical_product(owner):
    budget = ResourceBudget()
    coordinator = ProductRuntimeOpticalCoordinator(
        owner, "FIT_AP_OPTICAL", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
        runtime_finite_owners={"FIT_AP_OPTICAL": coordinator},
    ) as app, TestClient(app) as client:
        yield client, coordinator


def test_dhcp_round_trip_replacement_and_retirement_preserve_exact_history(discovered, monkeypatch):  # noqa: F811
    f = discovered
    calls = []
    payload = (
        "GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
        "Current diagnostic parameters:\r\n"
        "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
        "43       3.31       6.10     -7.55         -6.09\r\n"
    )

    @contextmanager
    def optical_transport(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot.target).target == slot.target
        calls.append(slot.target.approved_address)

        def send(command, **_options):
            assert command == "display transceiver diagnosis interface"
            return payload

        yield SimpleNamespace(host=slot.target.approved_address, send_command_timing=send)

    monkeypatch.setattr(optical_approval, "open_native_fit_ap_ssh_session", optical_transport)
    started = time_ns()
    evidence = {}
    captures = []

    def remember(task_id):
        with f.owner.hold_site() as (site, _, __):
            evidence[task_id] = (
                read_collection_task(site, task_id), read_collection_history_task(site, task_id),
                read_collection_raw_evidence(site, task_id),
            )
        assert evidence[task_id][0].outcome == evidence[task_id][1].outcome == "OBSERVED"
        assert evidence[task_id][2][1]

    def observe(request_id):
        task, picked = f.collect(request_id * 32)
        remember(task)
        return picked

    def optical(device, address, request_id):
        scope = f.query | {"fit_ap_id": str(device), "address_id": str(address)}
        with _optical_product(f.owner) as (client, coordinator):
            prepared = coordinator.prepare(device, address, request_id * 32)
            coordinator.provide(request_id * 32, prepared, 22, "fixture", "synthetic")
            response = client.post(_OPTICAL + "/collect", params=scope, headers=_HEADERS | {
                "x-netconsole-optical-request": request_id * 32,
            })
            assert response.status_code == 200 and response.json()["status"] == "observed", response.text
            task = int(response.json()["task_id"])
            current = client.get(_OPTICAL, params=scope, headers=_HEADERS)
            assert current.status_code == 200 and current.json()["items"][0]["rx_dbm"] == -7.55, current.text
        remember(task)
        captures.append((device, address, task))

    initial = observe("b")
    registered = f.register(initial)
    assert registered.status_code == 200, registered.text
    old_device, first_address = (int(registered.json()[key]) for key in ("device_id", "address_id"))
    optical(old_device, first_address, "1")

    addresses = [first_address]
    previous_ip = _AP_IP
    for ip, request_id, optical_request in (("192.0.2.42", "c", "2"), (_AP_IP, "d", "3")):
        f.outputs.update({key: value.replace(previous_ip, ip) for key, value in f.outputs.items()})
        picked = observe(request_id)
        response = f.client.post(_AC_RESOURCES + "/change-address", params=f.query, headers=_HEADERS, json=picked | {
            "fit_ap_id": str(old_device), "expected_address_id": str(addresses[-1]),
            "expected_address": previous_ip, "replacement_address": ip,
        })
        assert response.status_code == 200, response.text
        address = int(response.json()["address_id"])
        assert address > addresses[-1]
        addresses.append(address)
        optical(old_device, address, optical_request)
        previous_ip = ip

    station, segment = _place_registered_fit_ap(f, old_device)
    # Retire through the authenticated Product route, then require exact physical
    # predecessor confirmation. Reused A must select its latest address ID, not A's first ID.
    retired = f.client.delete(f"{_CATALOG}/devices/{old_device}", params={"site_id": "8"}, headers=_HEADERS)
    assert retired.status_code == 200, retired.text
    f.outputs.update({key: value.replace(initial["serial_number"], "SN-REPLACEMENT").replace(
        "0011-2233-4455", "0011-2233-4466",
    ).replace(_AP_IP, "192.0.2.43") for key, value in f.outputs.items()})
    replacement = observe("e")
    preview = f.register(replacement | {"retired_device_id": str(old_device)})
    assert preview.status_code == 200, preview.text
    assert preview.json()["status"] == "replacement_confirmation_required"
    assert int(preview.json()["retired_address_id"]) == addresses[-1]
    predecessor = {"retired_device_id": str(old_device), "retired_address_id": str(addresses[-1]),
                   "retired_mac": _AP_MAC, "retired_serial_number": initial["serial_number"]}
    assert f.register(replacement | predecessor | {"retired_address_id": str(first_address)}).status_code == 409
    confirmed = f.register(replacement | predecessor)
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "registered", confirmed.text
    new_device, new_address = (int(confirmed.json()[key]) for key in ("device_id", "address_id"))
    assert new_device > old_device and new_address > addresses[-1]
    optical(new_device, new_address, "4")
    retired = f.client.delete(f"{_CATALOG}/devices/{new_device}", params={"site_id": "8"}, headers=_HEADERS)
    assert retired.status_code == 200, retired.text

    cold = f.admission()
    with cold.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT device_id,name,org_id,retired FROM devices WHERE device_id IN (?,?) ORDER BY device_id",
                          (old_device, new_device)).fetchall() == [
            (old_device, "Registered AP Name", station, 1), (new_device, "Registered AP Name", station, 1),
        ]
        assert db.execute("SELECT old_device_id,new_device_id FROM device_replacements").fetchall() == [(old_device, new_device)]
        assert db.execute("SELECT fit_ap_id,segment_id FROM fit_ap_segments ORDER BY fit_ap_id").fetchall() == [
            (old_device, segment), (new_device, segment),
        ]
        assert db.execute("SELECT mileage,location_note,station_org_id,direction FROM fit_ap_point_metadata ORDER BY fit_ap_id").fetchall() == [
            ("K12+345", "North portal", station, "UP"),
        ] * 2
        assert db.execute("SELECT address_id,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
                          (old_device,)).fetchall() == list(zip(addresses, (_AP_IP, "192.0.2.42", _AP_IP)))
        periods = db.execute(
            "SELECT address_id,opened_at_ns,closed_at_ns,successor_address_id FROM management_address_periods "
            "WHERE address_id IN (?,?,?) ORDER BY address_id", addresses,
        ).fetchall()
        assert len(periods) == 3
        for previous, successor in zip(periods, periods[1:]):
            assert previous[2] == successor[1] and previous[3] == successor[0]
        for task, expected in evidence.items():
            assert (read_collection_task(site, task), read_collection_history_task(site, task),
                    read_collection_raw_evidence(site, task)) == expected

    before_replay = {}
    for domain in ("tasks", "history", "dynamic"):
        with closing(f.site._open(domain)) as db:
            before_replay[domain] = tuple(db.iterdump())
    with _optical_product(cold) as (client, _):
        query = {"site_id": "8", "requested_launch_id": cold.launch_id}
        for device, address, task in captures:
            scope = query | {"fit_ap_id": str(device), "address_id": str(address)}
            history = client.get(_OPTICAL + "/local-history", params=scope | {
                "from_ns": str(started), "before_ns": str(time_ns() + 1),
            }, headers=_HEADERS)
            assert history.status_code == 200, history.text
            row, = history.json()["items"]
            item, raw, _receipt = evidence[task][2]
            assert (int(row["task_id"]), int(row["session_id"]), row["raw_receipt_sha256"]) == (
                task, item.session_id, item.raw_receipt_sha256,
            )
            assert row["observations"][0]["rx_dbm"] == -7.55
            assert client.get(_OPTICAL, params=scope, headers=_HEADERS).status_code == 403
            exact_raw_scope = scope | {"session_id": str(item.session_id), "ac_id": str(f.ac_id),
                                       "receipt_sha256": item.raw_receipt_sha256}
            exact_path = f"{_OPTICAL}/local-history/{task}/raw"
            exact_raw = client.get(exact_path, params=exact_raw_scope, headers=_HEADERS)
            assert exact_raw.status_code == 200 and exact_raw.content == raw, exact_raw.text
            # A's first and third address IDs must remain distinct even though
            # their text is identical; neither an address nor a device can substitute.
            wrong_address = addresses[-1] if address == first_address else first_address
            assert client.get(exact_path, params=exact_raw_scope | {
                "address_id": str(wrong_address),
            }, headers=_HEADERS).status_code in (404, 503)
            assert client.get(exact_path, params=exact_raw_scope | {
                "fit_ap_id": str(new_device if device == old_device else old_device),
            }, headers=_HEADERS).status_code in (404, 503)
            raw_scope = query | {"session_id": str(item.session_id), "receipt_sha256": item.raw_receipt_sha256}
            replay = client.get(f"/api/v2/integer/tasks/history/{task}/raw", params=raw_scope, headers=_HEADERS)
            assert replay.status_code == 200 and replay.content == raw, replay.text
            assert replay.headers["X-NetConsole-Raw-Payload-SHA256"] == sha256(raw).hexdigest()
            assert client.get(f"/api/v2/integer/tasks/history/{task}/raw", params=raw_scope | {
                "session_id": str(item.session_id + 1),
            }, headers=_HEADERS).status_code == 409
        # AC discovery evidence also remains bound to its original task/session.
        for task, (_, _, (item, raw, _)) in evidence.items():
            summary = client.get(f"/api/v2/integer/tasks/{task}", params=query, headers=_HEADERS)
            assert summary.status_code == 200, summary.text
            assert (int(summary.json()["task"]["session_id"]), summary.json()["task"]["outcome"]) == (
                item.session_id, "OBSERVED",
            )
            replay = client.get(f"/api/v2/integer/tasks/history/{task}/raw", params=query | {
                "session_id": str(item.session_id), "receipt_sha256": item.raw_receipt_sha256,
            }, headers=_HEADERS)
            assert replay.status_code == 200 and replay.content == raw, replay.text
    for domain, expected in before_replay.items():
        with closing(f.site._open(domain)) as db:
            assert tuple(db.iterdump()) == expected
    assert calls == [_AP_IP, "192.0.2.42", _AP_IP, "192.0.2.43"]
