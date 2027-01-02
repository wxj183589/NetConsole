"""Isolated V2 switch-port adapter and persistence contract tests."""

from threading import Event
from contextlib import closing
import json
import sqlite3

import pytest

from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.core.v2_switch_port_snapshot import canonicalize_switch_ports
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_switch_ports import (
    publish_switch_port_snapshot, read_switch_port_current, read_switch_port_facts,
)


_INTERFACE = """GigabitEthernet1/0/1 current state: UP
Line protocol current state: UP
Description: uplink-to-trackside
Speed : 1000Mbps
Duplex: full-duplex
GigabitEthernet1/0/2 current state: DOWN
Line protocol current state: DOWN
"""
_LLDP = "GigabitEthernet1/0/1 0011.2233.4455 GigabitEthernet1/0/2 NEIGHBOR\n"
_FRAMED_LLDP = ("<SW>display lldp neighbor-information list\n"
    "Local Interface    Neighbor Sysname    Neighbor Interface    Management Address\n"
    "GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\n<SW>\n")
_OPTICAL = """GigabitEthernet1/0/1 transceiver diagnostic information
Current diagnostic parameters
25 3.30 5.00 -2.10 -1.80
"""


@pytest.fixture
def switch_site(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    root = tmp_path / "_runs" / "switch-ports" / "isolated"
    root.mkdir(parents=True)
    site = foundation.initialize_integer_site(root, 18)
    switch = site.register_device("Synthetic switch", kind="switch")
    address = site.register_management_address(switch, "PRIMARY", "192.0.2.18")
    source = site.register_source("switch port source")
    generation = site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source, generation, 180), switch)
    return _ReadOnlySite(site.directory, site.site_id, Event()), switch, address, source, generation


class Session:
    host = "192.0.2.18"

    def __init__(self, outputs):
        self.outputs = outputs
        self.calls = []

    def send_command_timing(self, command, **options):
        self.calls.append((command, options))
        return self.outputs[command]


def _target(switch_site):
    site, device_id, address_id, source_id, generation_id = switch_site
    return ports.IntegerSwitchPortCapture(
        site.site_id, source_id, generation_id, device_id, address_id, "192.0.2.18",
    )


def _sample():
    return ResourceSample(disk_free_bytes=1 << 40)


def test_h3c_capture_builds_bounded_raw_and_merges_port_facts(switch_site, monkeypatch):
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = _target(switch_site)
    session = Session({
        "display interface brief": _INTERFACE,
        "display lldp neighbor-information list": _LLDP,
        "display transceiver diagnosis interface": _OPTICAL,
    })
    capture = ports.capture_h3c_switch_ports(
        target, session=session, budget=ResourceBudget(), sample=_sample, stop=Event(),
    )
    assert [command for command, _ in session.calls] == list(ports._COMMANDS)
    assert capture.raw_sha256 == ports.sha256(capture.raw_payload).hexdigest()
    assert len(capture.raw_payload) <= ports._RAW_LIMIT
    assert [row["interface_name"] for row in capture.ports] == ["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"]
    assert capture.ports[0]["neighbor_mac"] == "0011.2233.4455"
    assert capture.ports[0]["rx_power"] == "-2.10"
    envelope = json.loads(capture.raw_payload)
    assert envelope["kind"] == "switch-port-inventory"
    assert envelope["scope"]["device_id"] == target.device_id


def test_publish_current_and_immutable_facts_replace_deleted_ports_and_survive_reopen(switch_site):
    site, device_id, address_id, source_id, generation_id = switch_site
    rows = ({"interface_name": "GigabitEthernet1/0/1", "link_status": "UP"},
            {"interface_name": "GigabitEthernet1/0/2", "link_status": "DOWN"})
    assert publish_switch_port_snapshot(
        site, task_id=1, session_id=2, device_id=device_id, address_id=address_id,
        source_id=source_id, generation_id=generation_id, observed_at_ns=100,
        evidence="a" * 64, ports=rows,
    ) == 2
    assert publish_switch_port_snapshot(
        site, task_id=1, session_id=2, device_id=device_id, address_id=address_id,
        source_id=source_id, generation_id=generation_id, observed_at_ns=100,
        evidence="a" * 64, ports=rows,
    ) == 2
    assert publish_switch_port_snapshot(
        site, task_id=3, session_id=4, device_id=device_id, address_id=address_id,
        source_id=source_id, generation_id=generation_id, observed_at_ns=101,
        evidence="b" * 64, ports=({"interface_name": "GigabitEthernet1/0/1", "link_status": "UP"},),
    ) == 1
    current = read_switch_port_current(site, device_id=device_id, address_id=address_id)
    assert current["status"] == "observed" and len(current["items"]) == 1
    assert read_switch_port_facts(site, task_id=1)["items"][1]["interface_name"] == "GigabitEthernet1/0/2"
    assert read_switch_port_facts(site, task_id=3)["observed_at_ns"] == "101"
    with pytest.raises(ValueError, match="stale"):
        publish_switch_port_snapshot(
            site, task_id=5, session_id=6, device_id=device_id, address_id=address_id,
            source_id=source_id, generation_id=generation_id, observed_at_ns=100,
            evidence="c" * 64, ports=rows,
        )
    with pytest.raises(ValueError, match="immutable fact"):
        publish_switch_port_snapshot(
            site, task_id=1, session_id=2, device_id=device_id, address_id=address_id,
            source_id=source_id, generation_id=generation_id, observed_at_ns=102,
            evidence="e" * 64, ports=rows,
        )
    assert read_switch_port_current(site, device_id=device_id, address_id=address_id)["observed_at_ns"] == "101"


def test_repository_rejects_cross_scope_and_missing_preprovisioned_schema(switch_site):
    site, device_id, address_id, source_id, generation_id = switch_site
    with pytest.raises(LookupError, match="not enrolled"):
        read_switch_port_current(site, device_id=device_id + 1, address_id=address_id)
    with closing(sqlite3.connect(site.directory / "dynamic.sqlite3")) as db:
        db.execute("DROP TABLE switch_port_current")
        db.commit()
    with pytest.raises(ValueError, match="pre-provisioned"):
        read_switch_port_current(site, device_id=device_id, address_id=address_id)


def test_repository_rejects_same_columns_with_unprovisioned_current_schema(switch_site):
    site, device_id, address_id, _, _ = switch_site
    with closing(sqlite3.connect(site.directory / "dynamic.sqlite3")) as db:
        db.execute("DROP TABLE switch_port_current")
        db.execute(
            """CREATE TABLE switch_port_current (
               device_id INTEGER, address_id INTEGER, source_id INTEGER, generation_id INTEGER,
               observed_at_ns INTEGER, evidence TEXT, ports_json TEXT
            )"""
        )
        db.commit()
    with pytest.raises(ValueError, match="pre-provisioned V2 schema"):
        read_switch_port_current(site, device_id=device_id, address_id=address_id)


def test_history_failure_rolls_back_current_switch_port_snapshot(switch_site):
    site, device_id, address_id, source_id, generation_id = switch_site
    publish_switch_port_snapshot(
        site, task_id=31, session_id=32, device_id=device_id, address_id=address_id,
        source_id=source_id, generation_id=generation_id, observed_at_ns=100,
        evidence="a" * 64, ports=({"interface_name": "GigabitEthernet1/0/1", "link_status": "UP"},),
    )
    with closing(sqlite3.connect(site.directory / "history.sqlite3")) as db:
        db.execute(
            """CREATE TRIGGER reject_switch_port_fact BEFORE INSERT ON switch_port_facts
               BEGIN SELECT RAISE(ABORT, 'injected history failure'); END"""
        )
        db.commit()

    with pytest.raises(sqlite3.IntegrityError, match="injected history failure"):
        publish_switch_port_snapshot(
            site, task_id=33, session_id=34, device_id=device_id, address_id=address_id,
            source_id=source_id, generation_id=generation_id, observed_at_ns=101,
            evidence="b" * 64, ports=({"interface_name": "GigabitEthernet1/0/2", "link_status": "DOWN"},),
        )

    current = read_switch_port_current(site, device_id=device_id, address_id=address_id)
    assert current["observed_at_ns"] == "100"
    assert current["items"][0]["interface_name"] == "GigabitEthernet1/0/1"
    with pytest.raises(LookupError, match="not indexed"):
        read_switch_port_facts(site, task_id=33)


def test_capture_rejects_wrong_host_and_cli_error(switch_site, monkeypatch):
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = _target(switch_site)
    outputs = {
        "display interface brief": _INTERFACE,
        "display lldp neighbor-information list": _LLDP,
        "display transceiver diagnosis interface": _OPTICAL,
    }
    wrong = Session(outputs)
    wrong.host = "192.0.2.99"
    with pytest.raises(PermissionError):
        ports.capture_h3c_switch_ports(target, session=wrong, budget=ResourceBudget(), sample=_sample, stop=Event())
    failed = Session(outputs | {"display interface brief": "% Error: invalid input"})
    with pytest.raises(ValueError, match="command failed"):
        ports.capture_h3c_switch_ports(target, session=failed, budget=ResourceBudget(), sample=_sample, stop=Event())


def test_backend_route_reads_exact_integer_scope_and_requires_desktop_session(switch_site):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_switch_ports import install_persistent_switch_ports_route

    site, device_id, address_id, source_id, generation_id = switch_site
    publish_switch_port_snapshot(
        site, task_id=21, session_id=22, device_id=device_id, address_id=address_id,
        source_id=source_id, generation_id=generation_id, observed_at_ns=300,
        evidence="d" * 64, ports=({"interface_name": "GigabitEthernet1/0/1", "link_status": "UP"},),
    )
    token, launch_id = "e" * 32, "f" * 32
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_switch_ports_route(app, site, launch_id)
    params = {
        "site_id": str(site.site_id), "requested_launch_id": launch_id,
        "device_id": str(device_id), "address_id": str(address_id),
    }
    with TestClient(app) as client:
        assert client.get("/api/v2/integer/catalog/switch-port-inventory", params=params).status_code == 401
        response = client.get(
            "/api/v2/integer/catalog/switch-port-inventory", params=params,
            headers={DESKTOP_SESSION_HEADER: token},
        )
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json()["items"][0]["interface_name"] == "GigabitEthernet1/0/1"
        assert client.get(
            "/api/v2/integer/catalog/switch-port-inventory", params=params | {"extra": "1"},
            headers={DESKTOP_SESSION_HEADER: token},
        ).status_code == 400
        assert client.get(
            "/api/v2/integer/catalog/switch-port-inventory", params=params | {"requested_launch_id": "0"},
            headers={DESKTOP_SESSION_HEADER: token},
        ).status_code == 409


def test_switch_port_current_hides_obsolete_generation_but_keeps_immutable_history(switch_site):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_switch_ports import install_persistent_switch_ports_route

    site, device_id, address_id, source_id, old_generation = switch_site
    first = dict(task_id=91, session_id=92, device_id=device_id, address_id=address_id,
                 source_id=source_id, generation_id=old_generation, observed_at_ns=100,
                 evidence="a"*64, ports=({"interface_name": "GE1/0/1", "link_status": "UP"},))
    publish_switch_port_snapshot(site, **first)
    app = FastAPI()
    token, launch = "a"*32, "b"*32
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_switch_ports_route(app, site, launch)
    params = {"site_id": str(site.site_id), "requested_launch_id": launch,
              "device_id": str(device_id), "address_id": str(address_id)}
    with TestClient(app) as client:
        def current():
            response = client.get("/api/v2/integer/catalog/switch-port-inventory", params=params,
                                  headers={DESKTOP_SESSION_HEADER: token})
            assert response.status_code == 200
            return response.json()

        assert current()["status"] == "observed"
        writer = foundation.IntegerSite(site.directory.parent, site.site_id)
        new_generation = writer.enroll_source_generation(source_id)
        writer.bind_source_device(SourceDeviceKey(source_id, new_generation, 180), device_id)
        before = {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        stale = current()
        assert stale["status"] == "absent" and stale["items"] == []
        assert stale["observed_at_ns"] is stale["evidence"] is None
        old = read_switch_port_facts(site, task_id=first["task_id"])
        assert old["generation_id"] == old_generation and old["items"][0]["link_status"] == "UP"
        assert before == {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        publish_switch_port_snapshot(site, **(first | {
            "task_id": 93, "session_id": 94, "generation_id": new_generation, "observed_at_ns": 101,
            "evidence": "b"*64, "ports": ({"interface_name": "GE1/0/1", "link_status": "DOWN"},),
        }))
        assert current()["items"][0]["link_status"] == "DOWN"
        assert read_switch_port_facts(site, task_id=first["task_id"]) == old


def test_switch_port_capture_keeps_all_raw_multi_neighbor_reports_without_last_wins_peer(switch_site, monkeypatch):
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = _target(switch_site)
    second = "GigabitEthernet1/0/1 bead.deed.0001 GigabitEthernet1/0/9 SECOND\n"
    session = Session({
        "display interface brief": _INTERFACE,
        "display lldp neighbor-information list": _LLDP + second,
        "display transceiver diagnosis interface": _OPTICAL,
    })
    capture = ports.capture_h3c_switch_ports(target, session=session, budget=ResourceBudget(), sample=_sample, stop=Event())
    port = capture.ports[0]
    assert port["interface_name"] == "GigabitEthernet1/0/1"
    assert port["link_status"] == "UP" and port["rx_power"] == "-2.10"
    assert all(not key.startswith("neighbor_") for key in port)
    envelope = json.loads(capture.raw_payload)
    assert envelope["commands"][1]["output"] == _LLDP + second
    assert capture.raw_sha256 == ports.sha256(capture.raw_payload).hexdigest()

    # Duplicate copies of the exact same row are not ambiguous.
    duplicate = ports.parse_switch_port_outputs(session.outputs | {
        "display lldp neighbor-information list": _LLDP + _LLDP,
    })[0]
    assert duplicate["neighbor_mac"] == "0011.2233.4455"


def test_switch_port_projection_rejects_conflicting_duplicate_interface_facts():
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    conflicting = _INTERFACE + "GigabitEthernet1/0/1 current state: DOWN\nLine protocol current state: DOWN\n"
    outputs[ports._COMMANDS[0]] = conflicting

    with pytest.raises(ValueError, match="conflicting link_status"):
        ports.parse_switch_port_outputs(outputs)

    identical = _INTERFACE + "GigabitEthernet1/0/1 current state: UP\nLine protocol current state: UP\n"
    outputs[ports._COMMANDS[0]] = identical
    projected = ports.parse_switch_port_outputs(outputs)
    assert next(row for row in projected if row["interface_name"] == "GigabitEthernet1/0/1")["link_status"] == "UP"


def test_switch_port_projection_rejects_conflicting_duplicate_optical_facts():
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    outputs[ports._COMMANDS[2]] = _OPTICAL + _OPTICAL.replace("-2.10", "-3.10")

    with pytest.raises(ValueError, match="conflicting rx_power"):
        ports.parse_switch_port_outputs(outputs)

    outputs[ports._COMMANDS[2]] = _OPTICAL + _OPTICAL
    projected = ports.parse_switch_port_outputs(outputs)
    assert next(row for row in projected if row["interface_name"] == "GigabitEthernet1/0/1")["rx_power"] == "-2.10"


def test_switch_port_snapshot_merges_complementary_rows_and_rejects_conflicts():
    complementary = canonicalize_switch_ports((
        {"interface_name": "GE1/0/1", "link_status": "UP"},
        {"interface_name": "GE1/0/1", "rx_power": "-2.10", "link_status": "UP"},
    ))
    assert complementary == ({
        "interface_name": "GE1/0/1", "link_status": "UP", "rx_power": "-2.10",
    },)

    with pytest.raises(ValueError, match="conflicting duplicate GE1/0/1 facts: link_status"):
        canonicalize_switch_ports((
            {"interface_name": "GE1/0/1", "link_status": "UP"},
            {"interface_name": "GE1/0/1", "link_status": "DOWN"},
        ))


@pytest.mark.parametrize("command", ports._COMMANDS)
@pytest.mark.parametrize("marker", ("---- More ----", "--more--", "-- More --\x08\x08"))
def test_switch_port_projection_rejects_incomplete_paging_in_any_command(command, marker):
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    outputs[command] += marker
    # A first-page LLDP peer is not proof of a unique peer. Another neighbor
    # on the same port may be on the next page. Optical/port rows may be missing.
    with pytest.raises(ValueError, match="incomplete paging"):
        ports.parse_switch_port_outputs(outputs)


@pytest.mark.parametrize("command", ports._COMMANDS[1:])
@pytest.mark.parametrize("empty", (None, "", " \r\n\t"))
def test_switch_port_projection_rejects_missing_or_blank_command_evidence(command, empty):
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    if empty is None:
        del outputs[command]
    else:
        outputs[command] = empty
    with pytest.raises(ValueError, match="missing command evidence"):
        ports.parse_switch_port_outputs(outputs)


def test_switch_port_projection_keeps_explicit_empty_table_and_no_optical_rows():
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE,
        "<SW>display lldp neighbor-information list\nLocal Interface Chassis ID Port ID\n<SW>",
        "<SW>display transceiver diagnosis interface\n<SW>"), strict=True))
    rows = ports.parse_switch_port_outputs(outputs)
    assert len(rows) == 2
    assert all(not key.startswith("neighbor_") and key != "rx_power" for row in rows for key in row)


@pytest.mark.parametrize("reply", [
    _FRAMED_LLDP.rsplit("<SW>",1)[0],
    _FRAMED_LLDP.rsplit("<SW>",1)[0]+"<OTHER>\n",
    _FRAMED_LLDP.replace("192.0.2.20\n","192.0.2.20\nGE1/0/2 SECOND-NEIGHBOR\n"),
    _FRAMED_LLDP.replace("GE1/0/2               192.0.2.20","not-an-interface   192.0.2.20"),
    _FRAMED_LLDP.replace("<SW>display lldp neighbor-information list\n",""),
    _FRAMED_LLDP.replace("192.0.2.20\n","192.0.2.20\n\x00"),
])
def test_switch_port_capture_refuses_incomplete_framed_lldp_and_keeps_raw(switch_site,monkeypatch,reply):
    monkeypatch.setattr(ports,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    outputs=dict(zip(ports._COMMANDS,(_INTERFACE,reply,_OPTICAL),strict=True))
    retained=[]
    with pytest.raises(ValueError,match="LLDP reply"):
        ports.capture_h3c_switch_ports(_target(switch_site),session=Session(outputs),budget=ResourceBudget(),
            sample=_sample,stop=Event(),persist_raw=lambda payload,stamp:retained.append((payload,stamp)))
    assert len(retained)==1
    assert json.loads(retained[0][0])["commands"][1]["output"]==reply
    assert read_switch_port_current(switch_site[0],device_id=switch_site[1],address_id=switch_site[2])["items"]==[]


def test_switch_port_projection_keeps_complete_framed_neighbor():
    outputs=dict(zip(ports._COMMANDS,(_INTERFACE,_FRAMED_LLDP,_OPTICAL),strict=True))
    rows=ports.parse_switch_port_outputs(outputs)
    assert rows[0]["neighbor_sysname"]=="NEIGHBOR" and rows[0]["neighbor_ip"]=="192.0.2.20"


def test_switch_port_capture_retains_incomplete_raw_without_publishing_projection(switch_site, monkeypatch):
    from netconsole.application.rail_transit.v2_persistent_switch_port_capture import verify_switch_port_readback

    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP + "---- More ----", _OPTICAL), strict=True))
    retained = []
    with pytest.raises(ValueError, match="incomplete paging"):
        ports.capture_h3c_switch_ports(
            _target(switch_site), session=Session(outputs), budget=ResourceBudget(),
            sample=_sample, stop=Event(), persist_raw=lambda payload, stamp: retained.append((payload, stamp)),
        )
    assert len(retained) == 1
    envelope = json.loads(retained[0][0])
    assert envelope["commands"][1]["output"] == outputs[ports._COMMANDS[1]]
    assert envelope["observed_at_ns"] == retained[0][1]
    assert read_switch_port_current(switch_site[0], device_id=switch_site[1], address_id=switch_site[2])["items"] == []
    with pytest.raises(ValueError, match="incomplete paging"):
        verify_switch_port_readback(
            switch_site[0], _target(switch_site), 1, 2, retained[0][1], retained[0][0], 2,
        )


def test_live_switch_port_current_uses_only_exact_idle_owner_and_pinned_dynamic(switch_site, monkeypatch, finite_catalog_scheduler):
    from contextlib import contextmanager
    from dataclasses import replace
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
    from netconsole.application.rail_transit.v2_persistent_switch_port_capture import ApprovedSwitchPortSlot
    from netconsole.backend import v2_product_switch_ports_approval as owner_module
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_switch_ports import install_persistent_switch_ports_route
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment

    site, device_id, address_id, source_id, generation_id = switch_site
    enrollment = TrustedV2CatalogEnrollment(site.directory.parent, site.site_id, "a"*64, "a"*16, "b"*32, "c"*64)
    reservation = ApprovedV2CollectorReservation(enrollment, "d"*32)
    slot = ApprovedSwitchPortSlot(reservation, _target(switch_site), 12, "1"*32, "2"*32, "3"*32, "4"*32, "5"*32)
    launch, token = "a"*32, "b"*32
    grant = SimpleNamespace(
        slot=slot, host_slot=SimpleNamespace(request=SimpleNamespace(role="PRIMARY"),
                                            approved_address=slot.target.approved_address),
        launch=launch,
    )
    identity = slot.dynamic_file_id
    pins = []

    @contextmanager
    def hold(_selection, _receipt, requested_launch):
        assert requested_launch == launch
        yield grant

    @contextmanager
    def reserve(actual, *, approved_static_file_id):
        assert (actual, approved_static_file_id) == (reservation, slot.static_file_id)
        scoped = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield scoped
        finally:
            scoped.closed.set()

    class Driver:
        def open_checked(self, path, _stack, **options):
            assert path == site.directory / "dynamic.sqlite3"
            assert options["snapshot_reader"] is True and options["raw_writer"] is False
            pins.append(path)
            return path, SimpleNamespace(volume=int(enrollment.approved_root_volume_id, 16), file_id=bytes.fromhex(identity))

    @contextmanager
    def pin(root):
        assert root == enrollment.root
        yield SimpleNamespace(api=Driver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id)

    monkeypatch.setattr(owner_module, "_hold_native_grant", hold)
    monkeypatch.setattr(owner_module, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(owner_module, "pin_persistent_windows_root", pin)
    owner = owner_module.ProductSwitchPortOwner(None, None, launch, credential_provider=lambda *_: None,
                                                budget=ResourceBudget(), sample=_sample)
    static_only = replace(site, domains=("static",))
    writer = foundation.IntegerSite(site.directory.parent, site.site_id)
    peer_source = writer.register_source("legacy peer source")
    peer_generation = writer.enroll_source_generation(peer_source)
    writer.bind_source_device(SourceDeviceKey(peer_source, peer_generation, 181), device_id)
    publish_switch_port_snapshot(site, task_id=51, session_id=52, device_id=device_id, address_id=address_id,
                                 source_id=peer_source, generation_id=peer_generation, observed_at_ns=101,
                                 evidence="a"*64, ports=({"interface_name": "GE1/0/1", "link_status": "UP"},))
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_switch_ports_route(app, static_only, launch, owner=owner, scheduler=finite_catalog_scheduler)
    params = {"site_id": str(site.site_id), "requested_launch_id": launch,
              "device_id": str(device_id), "address_id": str(address_id)}
    headers = {DESKTOP_SESSION_HEADER: token}
    uri = "/api/v2/integer/catalog/switch-port-inventory"
    with TestClient(app) as client:
        assert client.get(uri, params=params).status_code == 401
        assert client.get(uri, params=params | {"address_id": str(address_id + 1)}, headers=headers).status_code == 403
        assert pins == []
        owner._lock.acquire()
        try:
            assert client.get(uri, params=params, headers=headers).status_code == 503
        finally:
            owner._lock.release()
        assert not pins
        response = client.get(uri, params=params, headers=headers)
        assert response.status_code == 200 and response.json()["items"][0]["link_status"] == "UP"
        assert len(pins) == 1
        identity = "9"*32
        assert client.get(uri, params=params, headers=headers).status_code == 403
        identity = slot.dynamic_file_id
        publish_switch_port_snapshot(site, task_id=53, session_id=54, device_id=device_id, address_id=address_id,
                                     source_id=source_id, generation_id=generation_id, observed_at_ns=102,
                                     evidence="b"*64, ports=({"interface_name": "GE1/0/1", "link_status": "UP"},))
        before = {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        assert client.get(uri, params=params, headers=headers).status_code == 503
        owner._close_unconfirmed = True
        assert client.get(uri, params=params, headers=headers).status_code == 503
        owner._close_unconfirmed = False
        owner.request_shutdown()
        assert client.get(uri, params=params, headers=headers).status_code == 503
    assert before == {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}

    no_owner = FastAPI()
    no_owner.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_switch_ports_route(no_owner, static_only, launch)
    with TestClient(no_owner) as client:
        assert client.get(uri, params=params, headers=headers).status_code == 503


def test_switch_port_owner_admits_exact_approved_backup_role_and_rejects_changed_grant_before_io(switch_site, monkeypatch, finite_catalog_scheduler):
    from contextlib import contextmanager
    from dataclasses import replace
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
    from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest
    from netconsole.application.rail_transit.v2_persistent_switch_lldp import ApprovedSwitchLldpSlot
    from netconsole.application.rail_transit.v2_persistent_switch_port_capture import ApprovedSwitchPortSlot
    from netconsole.backend import v2_product_switch_ports_approval as owner_module
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_switch_ports import install_persistent_switch_ports_route
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment

    site, device, primary, source, generation = switch_site
    writer = foundation.IntegerSite(site.directory.parent, site.site_id)
    backup = writer.register_management_address(device, "BACKUP", "192.0.2.19")
    enrollment = TrustedV2CatalogEnrollment(site.directory.parent, site.site_id, "a"*64, "a"*16, "b"*32, "c"*64)
    reservation = ApprovedV2CollectorReservation(enrollment, "d"*32)
    target = replace(_target(switch_site), address_id=backup, approved_address="192.0.2.19")
    request = IntegerTracksideSwitchRequest(site.site_id, source, generation, 180, device, backup, "BACKUP")
    slot = ApprovedSwitchPortSlot(reservation, target, 12, "1"*32, "2"*32, "3"*32, "4"*32, "5"*32)
    host_slot = ApprovedSwitchLldpSlot(reservation, request, target.approved_address, 12, "1"*32, "2"*32, "3"*32, "4"*32, static_file_id="5"*32)
    location = SimpleNamespace(directory=site.directory.parent, volume_id="f"*16, file_id="f"*32)
    grant = SimpleNamespace(slot=slot, host_slot=host_slot, location=location, launch="a"*32,
                            data_ids={"1"*32, "2"*32, "3"*32, "4"*32, "5"*32})
    latest_grant = grant
    calls = []
    token = "b"*32

    @contextmanager
    def hold(*_args):
        yield latest_grant

    @contextmanager
    def profile(directory):
        assert directory == location.directory
        yield location

    @contextmanager
    def reserve(actual, *, approved_static_file_id):
        assert (actual, approved_static_file_id) == (reservation, slot.static_file_id)
        calls.append("reserve")
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    class Session:
        host = target.approved_address
        def send_command_timing(self, *_a, **_k):
            pytest.fail("this check must never execute a real command")

    def capture_boundary(*_a, **_k):
        calls.append("capture")
        raise RuntimeError("synthetic stop before actual I/O")

    class PinnedIndexDriver:
        def open_checked(self, path, _stack, **options):
            assert options["pinned_index"] is True
            assert path in (site.directory / "tasks.sqlite3", site.directory / "history.sqlite3")
            selected = "6"*32 if path.name == "tasks.sqlite3" else "7"*32
            return path, SimpleNamespace(volume=int(enrollment.approved_root_volume_id, 16),
                                         file_id=bytes.fromhex(selected))

        def snapshot_length(self, handle, limit):
            return min(handle.stat().st_size, limit)

        def snapshot_chunks(self, handle, size):
            with handle.open("rb") as stream:
                yield stream.read(size)

    @contextmanager
    def pin(root):
        assert root == enrollment.root
        yield SimpleNamespace(api=PinnedIndexDriver(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
                              volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id)

    monkeypatch.setattr(owner_module, "_hold_native_grant", hold)
    monkeypatch.setattr(owner_module, "_protected_profile", profile)
    monkeypatch.setattr(owner_module, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(owner_module, "capture_approved_switch_ports", capture_boundary)
    monkeypatch.setattr(owner_module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(owner_module.ProductSwitchPortOwner, "_claim", lambda *_: calls.append("claim"))
    owner = owner_module.ProductSwitchPortOwner(None, None, grant.launch, session=Session(),
                                                budget=ResourceBudget(), sample=_sample)
    view = replace(site, domains=("static",))
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_switch_ports_route(app, view, grant.launch, owner=owner, scheduler=finite_catalog_scheduler)
    params = {"site_id": str(site.site_id), "requested_launch_id": grant.launch,
              "device_id": str(device), "address_id": str(backup)}
    headers = {DESKTOP_SESSION_HEADER: token}
    uri = "/api/v2/integer/catalog/switch-port-inventory/collect"
    before = {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
    with TestClient(app) as client:
        assert client.post(uri, params=params | {"address_id": str(primary)}, headers=headers).status_code == 403
        latest_grant = SimpleNamespace(**(vars(grant) | {
            "host_slot": replace(host_slot, request=replace(request, role="PRIMARY")),
        }))
        assert client.post(uri, params=params, headers=headers).status_code == 403
        assert not calls and owner.last_task_id is None
        assert before == {path.name: path.read_bytes() for path in site.directory.glob("*.sqlite3")}
        latest_grant = grant
        # Even a protected grant with stale Static role does not create a task.
        with closing(writer._open("static", writable=True)) as db, db:
            db.execute("UPDATE management_addresses SET role='PRIMARY' WHERE address_id=?", (backup,))
        assert client.post(uri, params=params, headers=headers).status_code == 403
        assert calls == ["reserve"] and owner.last_task_id is None
        with closing(writer._open("static", writable=True)) as db, db:
            db.execute("UPDATE management_addresses SET role='BACKUP' WHERE address_id=?", (backup,))
        assert client.post(uri, params=params, headers=headers).status_code == 503
        assert calls == ["reserve", "reserve", "claim", "capture", "reserve"]
        assert owner.last_task_id is not None
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT device_id,address_id,role,outcome FROM collection_admissions").fetchall() == [(device, backup, "BACKUP", "FAILED")]
    with closing(site._open("history")) as db:
        assert db.execute("SELECT device_id,address_id,role,outcome FROM collection_history_index").fetchall() == [(device, backup, "BACKUP", "FAILED")]

def test_switch_port_raw_callback_preserves_completed_command_when_stop_arrives(switch_site, monkeypatch):
    monkeypatch.setattr(ports,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    stop=Event(); retained=[]
    class StoppingSession(Session):
        def send_command_timing(self,command,**options):
            value=super().send_command_timing(command,**options)
            stop.set()
            return value
    host=StoppingSession({ports._COMMANDS[0]:_INTERFACE})
    with pytest.raises(InterruptedError):
        ports.capture_h3c_switch_ports(_target(switch_site),session=host,budget=ResourceBudget(),
            sample=_sample,stop=stop,persist_raw=lambda payload,stamp:retained.append((payload,stamp)))
    assert len(retained)==1 and len(host.calls)==1
    body=json.loads(retained[0][0])
    assert body["observed_at_ns"]==retained[0][1] and [item["output"] for item in body["commands"]]==[_INTERFACE]


def _zte_outputs():
    from pathlib import Path
    base = Path(__file__).parent / "fixtures" / "zte"
    return dict(zip(ports._ZTE_COMMANDS, (
        (base / "zte_5960x_show_version.txt").read_text(),
        (base / "zte_5960x_show_interface_brief.txt").read_text(),
        (base / "zte_5960x_show_opticalinfo_brief.txt").read_text(),
        "Local Interface Scope Chassis ID Port ID Holdtime System Name\n"
        "xgei-0/1/1/2 NB 02aa.bbcc.0002 GigabitEthernet1/0/2 120 PEER\n",
        "Local port :xgei-0/1/1/2\nChassis type :MAC address\n"
        "Chassis ID :02aa.bbcc.0002\nPort ID :GigabitEthernet1/0/2\n"
        "System name :PEER\nManagement address :IPv4-192.0.2.27, IfIndex-11, OID-0\n",
    ), strict=True))


def test_zte_native_capture_profile_verifies_identity_before_port_reads(switch_site, monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = replace(_target(switch_site), vendor="ZTE")
    outputs = _zte_outputs()
    session = Session(outputs)
    captured = ports.capture_h3c_switch_ports(target, session=session, budget=ResourceBudget(), sample=_sample, stop=Event())
    raw = json.loads(captured.raw_payload)
    assert raw["schema"] == 2 and raw["scope"]["vendor"] == "ZTE"
    assert [item["output"] for item in raw["commands"]] == list(outputs.values())
    row = next(row for row in captured.ports if row["interface_name"] == "xgei-0/1/1/2")
    assert row["rx_power"] == "-11.9" and row["neighbor_ip"] == "192.0.2.27"
    assert row["speed"] == "10G" and row["neighbor_mac"] == "02:aa:bb:cc:00:02"
    assert ports.parse_switch_port_outputs(outputs, vendor="ZTE") == captured.ports
    wrong = Session(outputs | {"show version": "not a supported switch"})
    retained = []
    with pytest.raises(ValueError, match="model/version"):
        ports.capture_h3c_switch_ports(target, session=wrong, budget=ResourceBudget(), sample=_sample, stop=Event(),
                                       persist_raw=lambda payload, stamp: retained.append(payload))
    assert [command for command, _ in wrong.calls] == ["show version"]
    assert len(retained) == 1 and len(json.loads(retained[0])["commands"]) == 1
    assert "vendor" not in ports._capture_scope(_target(switch_site))


@pytest.mark.parametrize("command", ("show version", "show interface brief", "show opticalinfo brief"))
def test_zte_port_projection_rejects_truncated_framed_command(command):
    outputs = _zte_outputs()
    outputs[command] = "\n".join(outputs[command].splitlines()[:-1])
    with pytest.raises(ValueError, match="incomplete command framing|lacks terminal prompt"):
        ports.parse_switch_port_outputs(outputs, vendor="ZTE")
