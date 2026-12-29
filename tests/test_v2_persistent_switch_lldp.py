"""Native-handle emulation, real synthetic Dynamic transactions; no network."""

from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
from netconsole.application.rail_transit import v2_persistent_switch_lldp as switch
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import SourceDeviceKey
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401

_HEADER = (
    b"<TEST-SW>display lldp neighbor-information list\r\n"
    b"Local Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
)
_ROW = b"GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n"
_END = b"<TEST-SW>\r\n"


@pytest.fixture
def native_switch(enrolled_fit_ap, monkeypatch):  # noqa: F811 - pytest resolves the imported fixture by name
    site, target, *_ = enrolled_fit_ap
    device = site.register_device("Synthetic SW", kind="switch")
    address = "192.0.2.21"
    address_id = site.register_management_address(device, "PRIMARY", address)
    source = site.register_source("switch source")
    generation = site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source, generation, 13), device)
    request = switch.IntegerTracksideSwitchRequest(site.site_id, source, generation, 13, device, address_id)
    scope = site.directory / "raw" / "switch_lldp" / "session-12"
    scope.mkdir(parents=True)
    raw, receipt = scope / "1.raw", scope / "1.receipt"
    dynamic = site.directory / "dynamic.sqlite3"
    identities = {
        scope: b"s"*16, raw: b"r"*16, receipt: b"i"*16, dynamic: b"d"*16,
        site.directory / "tasks.sqlite3": b"t"*16, site.directory / "history.sqlite3": b"h"*16,
    }
    enrollment = target.reservation.enrollment

    class Driver:
        def open_checked(self, path, _stack, **options):
            assert options["read_control"]
            return path, SimpleNamespace(
                volume=int(enrollment.approved_root_volume_id, 16), file_id=identities.get(path, b"f"*16),
            )

        def snapshot_length(self, path, limit):
            length = path.stat().st_size
            if length > limit:
                raise ValueError("native snapshot exceeds bound")
            return length

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

        def snapshot_chunks(self, path, size):
            yield self.read_snapshot(path, min(size, 512))

    @contextmanager
    def pin(root):
        assert root == enrollment.root
        yield SimpleNamespace(
            api=Driver(), acl=SimpleNamespace(check=lambda *_args, **_kwargs: None),
            file_id=enrollment.approved_root_file_id, volume_id=enrollment.approved_root_volume_id,
        )

    monkeypatch.setattr(switch, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(switch, "_reserve_persistent_v2_collector", fit_ap._reserve_persistent_v2_collector)
    monkeypatch.setattr(switch, "runtime_mode", lambda: RuntimeMode.DESKTOP)

    def prepare(stamp, payload=_HEADER + _ROW + _END):
        body = switch._switch_lldp_receipt(request, address, 12, payload, stamp)
        raw.write_bytes(payload)
        receipt.write_bytes(body)
        return switch.ApprovedSwitchLldpProjection(
            target.reservation, request, address, 12, identities[dynamic].hex(), identities[scope].hex(),
            identities[raw].hex(), identities[receipt].hex(), sha256(body).hexdigest(),
        )

    return site, prepare, raw


def test_native_switch_current_replay_zero_replaces_and_failed_or_stale_do_not(native_switch):
    site, prepare, _ = native_switch
    approved = prepare(100)
    assert switch.publish_native_switch_lldp(approved) == 1
    assert switch.publish_native_switch_lldp(approved) == 1
    with closing(site._open("dynamic")) as db:
        [(neighbors,)] = db.execute("SELECT neighbors_json FROM switch_lldp_current").fetchall()
    assert "NEIGHBOR" in neighbors and "neighbor_device_id" not in neighbors
    zero = prepare(101, _HEADER + _END)
    assert switch.publish_native_switch_lldp(zero) == 0
    assert switch.publish_native_switch_lldp(zero) == 0
    with pytest.raises(ValueError, match="matching prompt"):
        switch.publish_native_switch_lldp(prepare(102, _HEADER))
    with pytest.raises(ValueError, match="stale"):
        switch.publish_native_switch_lldp(prepare(100))
    with closing(site._open("dynamic")) as db:
        [(stamp, digest, neighbors)] = db.execute(
            "SELECT observed_at_ns,evidence,neighbors_json FROM switch_lldp_current",
        ).fetchall()
    assert (stamp, digest, neighbors) == (101, zero.receipt_sha256, "[]")
    assert switch.publish_native_switch_lldp(prepare(103)) == 1
    with closing(site._open("dynamic")) as db:
        [(stamp, neighbors)] = db.execute("SELECT observed_at_ns,neighbors_json FROM switch_lldp_current").fetchall()
    assert stamp == 103 and "NEIGHBOR" in neighbors


def test_native_switch_checks_exact_raw_file_and_current_source(native_switch):
    site, prepare, raw = native_switch
    approved = prepare(100)
    raw.write_bytes(b"changed")
    with pytest.raises(ValueError, match="do not match receipt"):
        switch.publish_native_switch_lldp(approved)
    approved = prepare(100)
    with pytest.raises(ValueError, match="Dynamic differs"):
        switch.publish_native_switch_lldp(replace(approved, dynamic_file_id="e"*32))
    site.enroll_source_generation(approved.request.source_id)
    with pytest.raises(PermissionError, match="current target"):
        switch.publish_native_switch_lldp(approved)


def test_catalog_switch_lldp_distinguishes_absent_zero_failed_and_changed_page(native_switch):
    from threading import Event

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    site, prepare, _ = native_switch
    two_rows = _HEADER + _ROW + _ROW.replace(b"GE1/0/1", b"GE1/0/3").replace(b"NEIGHBOR", b"NEIGHB02") + _END
    approved = prepare(100, two_rows)
    request = approved.request
    token, launch_id = "a"*32, "c"*32
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    pinned = _ReadOnlySite(site.directory, site.site_id, Event())
    install_persistent_switch_lldp_route(app, pinned, launch_id)
    params = dict(
        site_id=str(site.site_id), requested_launch_id=launch_id,
        device_id=str(request.device_id), address_id=str(request.address_id), limit=1,
    )
    path = "/api/v2/integer/catalog/switch-lldp"
    with TestClient(app) as client:
        assert client.get(path, params=params).status_code == 401

        def get(**extra):
            return client.get(path, params=params | extra, headers={DESKTOP_SESSION_HEADER: token})

        assert get(requested_launch_id="stale").status_code == 409
        assert get(address_id="999").status_code == 404
        assert get(unexpected="1").status_code == 400
        assert get().json()["status"] == "absent"
        assert get().json()["observed_at_ns"] is None
        assert switch.publish_native_switch_lldp(approved) == 2
        response = get()
        assert response.headers["Cache-Control"] == "no-store"
        page = response.json()
        assert page["observed_at_ns"] == "100" and len(page["items"]) == 1
        assert "neighbor_device_id" not in page["items"][0]
        next_page = get(cursor=page["next_cursor"]).json()
        assert next_page["next_cursor"] is None and len(next_page["items"]) == 1
        with pytest.raises(ValueError):
            switch.publish_native_switch_lldp(prepare(101, _HEADER))
        assert get().json()["observed_at_ns"] == "100"
        assert switch.publish_native_switch_lldp(prepare(102, _HEADER + _END)) == 0
        zero = get().json()
        assert zero["status"] == "observed" and zero["observed_at_ns"] == "102" and zero["items"] == []
        assert get(cursor=page["next_cursor"]).status_code == 409
        site.enroll_source_generation(request.source_id)
        assert get().json()["status"] == "absent"
        pinned.closed.set()
        assert get().status_code == 503


@pytest.mark.parametrize("reply,published", [
    (_HEADER + _ROW + _END, 1),
    (_HEADER + _END, 0),
    (_HEADER + _ROW, None),
])
def test_native_switch_capture_then_current_projection(native_switch, monkeypatch, reply, published):
    from threading import Event

    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_switch_lldp import read_switch_lldp_current

    site, prepare, raw = native_switch
    old = prepare(100)
    slot = switch.ApprovedSwitchLldpSlot(
        old.reservation, old.request, old.approved_address, old.session_id, old.dynamic_file_id,
        old.raw_directory_id, old.raw_file_id, old.receipt_file_id,
    )
    raw.write_bytes(b"")
    receipt = raw.with_suffix(".receipt")
    receipt.write_bytes(b"")
    original = switch._publish_approved_empty_pair
    monkeypatch.setattr(switch, "_publish_approved_empty_pair", lambda *args, **kw: original(
        *args, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    monkeypatch.setattr(switch, "time_ns", lambda: 101)
    calls = []

    class Session:
        host = slot.approved_address

        def send_command_timing(self, command, **options):
            assert command == "display lldp neighbor-information list"
            assert options == dict(read_timeout=12, last_read=2, strip_prompt=False, strip_command=False)
            calls.append(command)
            return reply.decode("utf-8")

    budget = ResourceBudget()
    stop = Event()

    def capture():
        return switch.capture_native_switch_lldp(
            slot, session=Session(), budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=stop,
        )

    witness = capture()
    assert raw.read_bytes() == reply
    assert witness.receipt_sha256 == sha256(receipt.read_bytes()).hexdigest()
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    query = dict(device_id=slot.request.device_id, address_id=slot.request.address_id, limit=10, cursor=None)
    assert read_switch_lldp_current(view, **query)["status"] == "absent"
    if published is None:
        with pytest.raises(ValueError, match="matching prompt"):
            switch.publish_native_switch_lldp(witness)
        assert read_switch_lldp_current(view, **query)["status"] == "absent"
    else:
        assert switch.publish_native_switch_lldp(witness) == published
        observed = read_switch_lldp_current(view, **query)
        assert observed["status"] == "observed" and observed["observed_at_ns"] == "101"
        assert observed["evidence"] == witness.receipt_sha256
        assert len(observed["items"]) == published
    with pytest.raises(ValueError):
        capture()
    assert len(calls) == 1 and raw.read_bytes() == reply


@pytest.mark.parametrize("case", ["cancel", "pressure", "wrong_session", "stale", "cancel_drain", "stale_after_capture"])
def test_native_switch_capture_respects_admission_and_drains_received_raw(native_switch, monkeypatch, case):
    from threading import Event

    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    site, prepare, raw = native_switch
    old = prepare(100)
    slot = switch.ApprovedSwitchLldpSlot(
        old.reservation, old.request, old.approved_address, old.session_id, old.dynamic_file_id,
        old.raw_directory_id, old.raw_file_id, old.receipt_file_id,
    )
    raw.write_bytes(b"")
    raw.with_suffix(".receipt").write_bytes(b"")
    original = switch._publish_approved_empty_pair
    monkeypatch.setattr(switch, "_publish_approved_empty_pair", lambda *args, **kw: original(
        *args, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    stop, budget = Event(), ResourceBudget()
    calls = []
    if case == "cancel":
        stop.set()
    if case == "stale":
        site.enroll_source_generation(slot.request.source_id)

    class Session:
        host = "192.0.2.99" if case == "wrong_session" else slot.approved_address

        def send_command_timing(self, *_args, **_options):
            calls.append("capture")
            if case == "cancel_drain":
                stop.set()
            return (_HEADER + _END).decode("utf-8")

    def capture():
        return switch.capture_native_switch_lldp(
            slot, session=Session(), budget=budget, stop=stop,
            sample=lambda: ResourceSample(
                budget.disk_reserve_bytes if case == "pressure" else budget.disk_soft_bytes + 1,
            ),
        )

    if case in {"cancel_drain", "stale_after_capture"}:
        witness = capture()
        assert calls == ["capture"] and stop.is_set() == (case == "cancel_drain")
        assert raw.read_bytes() == _HEADER + _END
        assert witness.receipt_sha256 == sha256(raw.with_suffix(".receipt").read_bytes()).hexdigest()
        if case == "stale_after_capture":
            site.enroll_source_generation(slot.request.source_id)
            with pytest.raises(PermissionError, match="current target"):
                switch.publish_native_switch_lldp(witness)
    else:
        with pytest.raises((PermissionError, InterruptedError, RuntimeError)):
            capture()
        assert not calls and raw.read_bytes() == b""
    with closing(site._open("dynamic")) as db:
        assert db.execute("SELECT count(*) FROM switch_lldp_current").fetchone() == (0,)


def test_catalog_switch_lldp_reports_current_static_associations_separate_from_raw(native_switch):
    from threading import Event
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    site, prepare, raw = native_switch
    device = site.register_device("Peer", kind="switch")
    primary = site.register_management_address(device, "PRIMARY", "192.0.2.20")
    backup = site.register_management_address(device, "BACKUP", "192.0.2.22")
    duplicate = site.register_device("Different peer", kind="switch")
    site.register_management_address(duplicate, "PRIMARY", "192.0.2.23")
    site.register_management_address(device, "PRIMARY", "192.0.2.23")
    retired = site.register_device("Retired peer", kind="switch")
    site.register_management_address(retired, "PRIMARY", "192.0.2.24")
    site.retire_device(retired)
    # Same device, two address roles with an identical IP must also be
    # ambiguous at the address-identity level, even without another device.
    site.register_management_address(device, "PRIMARY", "192.0.2.25")
    site.register_management_address(device, "BACKUP", "192.0.2.25")
    # Identical reported name is not identity evidence.
    payload = _HEADER + b"".join(
        _ROW.replace(b"GE1/0/1", f"GE1/0/{n}".encode()).replace(b"192.0.2.20", f"192.0.2.{ip}".encode())
        for n, ip in enumerate((20, 22, 23, 24, 25), 1)
    ) + _END
    approved = prepare(100, payload)
    assert switch.publish_native_switch_lldp(approved) == 5
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    token, launch = "a"*32, "c"*32
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_switch_lldp_route(app, view, launch)
    args = dict(site_id=str(site.site_id), requested_launch_id=launch,
                device_id=str(approved.request.device_id), address_id=str(approved.request.address_id), limit=2)
    before = {path: path.read_bytes() for path in site.directory.rglob("*") if path.is_file()}
    with TestClient(app) as client:
        def fetch(**extra):
            return client.get("/api/v2/integer/catalog/switch-lldp", params=args | extra,
                              headers={DESKTOP_SESSION_HEADER: token})
        page = fetch().json()
        assert page["association_basis"] == "CURRENT_STATIC_MANAGEMENT_ADDRESS"
        assert [r["neighbor_ip"] for r in page["items"]] == ["192.0.2.20", "192.0.2.22"]
        assert all("neighbor_device_id" not in item for item in page["items"])
        assert page["neighbor_associations"] == [
            dict(state="MAPPED", device_id=device, address_id=primary, role="PRIMARY"),
            dict(state="MAPPED", device_id=device, address_id=backup, role="BACKUP"),
        ]
        second = fetch(cursor=page["next_cursor"]).json()
        assert [r["neighbor_ip"] for r in second["items"]] == ["192.0.2.23", "192.0.2.24"]
        assert second["neighbor_associations"] == [
            dict(state="AMBIGUOUS", device_id=None, address_id=None, role=None),
            dict(state="UNMAPPED", device_id=None, address_id=None, role=None),
        ]
        third = fetch(cursor=second["next_cursor"]).json()
        assert [r["neighbor_ip"] for r in third["items"]] == ["192.0.2.25"]
        assert third["neighbor_associations"] == [
            dict(state="AMBIGUOUS", device_id=None, address_id=None, role=None),
        ]
        assert third["next_cursor"] is None
    assert raw.read_bytes() == payload
    assert before == {path: path.read_bytes() for path in site.directory.rglob("*") if path.is_file()}


def test_switch_lldp_missing_and_invalid_ip_do_not_infer_identity(native_switch):
    from threading import Event
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_switch_lldp import read_switch_lldp_current
    import json
    site, prepare, _ = native_switch
    approved = prepare(100)
    assert switch.publish_native_switch_lldp(approved) == 1
    rows = [
        {"local_interface": "GE1/0/1", "neighbor_ip": None, "neighbor_sysname": "Peer"},
        {"local_interface": "GE1/0/2", "neighbor_ip": "bad-hostname", "neighbor_sysname": "Peer"},
    ]
    # Inject a malformed historical row to exercise downstream fail-closed
    # behavior.  No fabricated valid associations from name or missing IP.
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("UPDATE switch_lldp_current SET neighbors_json=?", (json.dumps(rows),))
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    query = dict(device_id=approved.request.device_id, address_id=approved.request.address_id, limit=10, cursor=None)
    page = read_switch_lldp_current(view, **query)
    assert page["items"] == rows
    assert page["neighbor_associations"] == [
        dict(state="MISSING_IP", device_id=None, address_id=None, role=None),
        dict(state="INVALID_IP", device_id=None, address_id=None, role=None),
    ]
    rows[0].pop("local_interface")
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("UPDATE switch_lldp_current SET neighbors_json=?", (json.dumps(rows),))
    with pytest.raises(ValueError, match="unexpected stored switch LLDP attributes"):
        read_switch_lldp_current(view, **query)


def test_catalog_switch_lldp_address_reuse_keeps_retired_owner_ambiguous(native_switch):
    from threading import Event
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    site, prepare, raw = native_switch
    retired = site.register_device("Former AP", kind="fit_ap")
    site.register_management_address(retired, "PRIMARY", "192.0.2.20")
    approved = prepare(100)
    assert switch.publish_native_switch_lldp(approved) == 1
    site.retire_device(retired)
    successor = site.register_device("Replacement AP", kind="fit_ap")
    site.register_management_address(successor, "PRIMARY", "192.0.2.20")

    view = _ReadOnlySite(site.directory, site.site_id, Event())
    token, launch = "a" * 32, "c" * 32
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_switch_lldp_route(app, view, launch)
    args = dict(site_id=str(site.site_id), requested_launch_id=launch,
                device_id=str(approved.request.device_id), address_id=str(approved.request.address_id))
    raw_before = raw.read_bytes()
    with TestClient(app) as client:
        response = client.get("/api/v2/integer/catalog/switch-lldp", params=args,
                              headers={DESKTOP_SESSION_HEADER: token})
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["items"] == [{"local_interface": "GigabitEthernet1/0/1", "neighbor_sysname": "NEIGHBOR",
                                 "neighbor_interface": "GigabitEthernet1/0/2", "neighbor_ip": "192.0.2.20"}]
    assert page["neighbor_associations"] == [
        dict(state="AMBIGUOUS", device_id=None, address_id=None, role=None),
    ]
    assert raw.read_bytes() == raw_before
