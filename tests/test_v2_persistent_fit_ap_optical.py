"""Real synthetic Dynamic transactions with emulated native handles."""

from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.core.runtime_mode import RuntimeMode
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


@pytest.fixture
def native_optics(enrolled_fit_ap, monkeypatch):  # noqa: F811 - pytest resolves the imported fixture by name
    site, target, *_ = enrolled_fit_ap
    scope = site.directory / "raw" / "fit_ap_optical" / "session-12"
    scope.mkdir(parents=True)
    raw = scope / "1.raw"
    receipt = scope / "1.receipt"
    dynamic = site.directory / "dynamic.sqlite3"
    payload = (
        b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
        b"Current diagnostic parameters:\r\n"
        b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
        b"43       3.31       6.10     -7.55         -6.09\r\n"
    )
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
            size = path.stat().st_size
            if size > limit:
                raise ValueError("native snapshot exceeds bound")
            return size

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

    monkeypatch.setattr(optical, "pin_persistent_windows_root", pin)
    def reserve(actual, *, approved_static_file_id):
        assert approved_static_file_id == "e"*32
        return fit_ap._reserve_persistent_v2_collector(actual)

    monkeypatch.setattr(optical, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(optical, "runtime_mode", lambda: RuntimeMode.DESKTOP)

    def prepare(stamp, data=payload, *, sequence=1):
        capture = fit_ap.FitApOpticalCapture(target.request, 12, sequence)
        output, index = scope / f"{sequence}.raw", scope / f"{sequence}.receipt"
        if sequence != 1:
            identities[output], identities[index] = b"x"*16, b"y"*16
        body = optical._fit_ap_optical_receipt(capture, target.approved_address, data, stamp)
        output.write_bytes(data)
        index.write_bytes(body)
        return optical.ApprovedFitApOpticalProjection(
            target, capture, identities[dynamic].hex(), identities[scope].hex(),
            identities[output].hex(), identities[index].hex(), "e"*32, sha256(body).hexdigest(),
        )

    return site, prepare, raw


def test_exact_replay_and_stale_observation(native_optics):
    site, prepare, _ = native_optics
    approval = prepare(100)
    assert optical.publish_native_fit_ap_optical(approval) == 1
    assert optical.publish_native_fit_ap_optical(approval) == 1
    stale = prepare(99)
    with pytest.raises(ValueError, match="stale"):
        optical.publish_native_fit_ap_optical(stale)
    with closing(site._open("dynamic")) as db:
        assert db.execute(
            "SELECT observed_at_ns,rx_dbm,tx_dbm,evidence FROM fit_ap_optical_current",
        ).fetchall() == [(100, -7.55, -6.09, approval.receipt_sha256)]


def test_status_only_optical_observation_publishes_and_older_power_cannot_replace_it(native_optics):
    from threading import Event

    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current

    site, prepare, raw = native_optics
    status_only = (
        b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
        b"  Module status: failed\r\n"
        b"  Optical status: alarm\r\n"
    )
    observed = prepare(200, status_only)
    assert optical.publish_native_fit_ap_optical(observed) == 1
    assert fit_ap._fit_ap_optical_rows(raw.read_bytes())[0]["module_status"] == "failed"

    older_power = prepare(199, sequence=2)
    with pytest.raises(ValueError, match="stale"):
        optical.publish_native_fit_ap_optical(older_power)

    request = observed.target.request
    rows, cursor = read_fit_ap_optical_current(
        _ReadOnlySite(site.directory, site.site_id, Event()), fit_ap_id=request.fit_ap_id,
        address_id=request.address_id, after="", limit=10,
    )
    assert cursor is None and len(rows) == 1
    assert rows[0][4:] == (200, None, None, "failed", "alarm")


def test_closed_address_is_not_optical_current(native_optics):
    from threading import Event

    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current
    from netconsole.repositories.v2_persistent_management_address import MANAGEMENT_ADDRESS_PERIODS_DDL

    site, prepare, _ = native_optics
    observed = prepare(100)
    assert optical.publish_native_fit_ap_optical(observed) == 1
    request = observed.target.request
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    query = {"fit_ap_id": request.fit_ap_id, "after": "", "limit": 10}
    assert len(read_fit_ap_optical_current(view, address_id=request.address_id, **query)[0]) == 1

    successor = site.register_management_address(request.fit_ap_id, request.role, "192.0.2.99")
    with closing(site._open("static", writable=True)) as db, db:
        db.execute(MANAGEMENT_ADDRESS_PERIODS_DDL)
        db.execute("INSERT INTO management_address_periods(address_id,closed_at_ns,successor_address_id) VALUES (?,?,?)",
                   (request.address_id, 200, successor))
        db.execute("INSERT INTO management_address_periods(address_id,opened_at_ns) VALUES (?,?)", (successor, 200))

    assert read_fit_ap_optical_current(view, address_id=successor, **query) == ([], None)
    with pytest.raises(LookupError, match="FIT-AP optical target is not enrolled"):
        read_fit_ap_optical_current(view, address_id=request.address_id, **query)
    with closing(site._open("dynamic")) as db:
        assert db.execute("SELECT address_id,evidence FROM fit_ap_optical_current").fetchall() == [
            (request.address_id, observed.receipt_sha256),
        ]


def test_tampered_raw_wrong_file_and_missing_schema_rejected(native_optics):
    site, prepare, raw = native_optics
    approval = prepare(100)
    raw.write_bytes(b"not the confirmed bytes")
    with pytest.raises(ValueError, match="do not match receipt"):
        optical.publish_native_fit_ap_optical(approval)
    approval = prepare(100)
    with pytest.raises(ValueError, match="Dynamic differs"):
        optical.publish_native_fit_ap_optical(replace(approval, dynamic_file_id="f"*32))
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("DROP TABLE fit_ap_optical_current")
    with pytest.raises(ValueError, match="not independently provisioned"):
        optical.publish_native_fit_ap_optical(approval)
    with closing(site._open("dynamic")) as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name='fit_ap_optical_current'",
        ).fetchone()


def test_native_capture_returns_internal_witness_and_refuses_occupied_slot(native_optics, monkeypatch):
    from threading import Event

    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    site, prepare, raw = native_optics
    old = prepare(100)
    payload = raw.read_bytes()
    raw.write_bytes(b"")
    raw.with_suffix(".receipt").write_bytes(b"")
    slot = optical.ApprovedFitApOpticalSlot(
        old.target, old.capture, old.dynamic_file_id, old.raw_directory_id, old.raw_file_id, old.receipt_file_id,
        old.static_file_id,
    )
    original = optical._publish_approved_empty_pair
    monkeypatch.setattr(optical, "_publish_approved_empty_pair", lambda *args, **kw: original(
        *args, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    monkeypatch.setattr(optical, "time_ns", lambda: 101)
    stop = Event()
    calls = []

    class Session:
        host = old.target.approved_address

        def send_command_timing(self, *_args, **_kwargs):
            calls.append("capture")
            stop.set()
            return payload.decode("utf-8")

    collector = fit_ap.ApprovedH3cFitApOpticalCollector(old.target, Session())
    budget = ResourceBudget()

    def capture():
        return optical.capture_native_fit_ap_optical(
            slot, collect=collector, stop=stop, budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )

    result = capture()
    assert stop.is_set() and raw.read_bytes() == payload
    assert result.receipt_sha256 == sha256(raw.with_suffix(".receipt").read_bytes()).hexdigest()
    with closing(site._open("dynamic")) as db:
        assert db.execute("SELECT count(*) FROM fit_ap_optical_current").fetchone() == (0,)
    stop.clear()
    with pytest.raises(ValueError):
        capture()
    assert calls == ["capture"]
    assert optical.publish_native_fit_ap_optical(result) == 1


def test_authenticated_catalog_optics_filters_scope_and_stale_generation(native_optics):
    from threading import Event

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    site, prepare, _ = native_optics
    approved = prepare(101)
    assert optical.publish_native_fit_ap_optical(approved) == 1
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token="a"*32)
    preferred = _ReadOnlySite(site.directory, site.site_id, Event())
    launch_id = "b"*32
    install_persistent_fit_ap_optical_route(app, preferred, launch_id)
    path = "/api/v2/integer/catalog/fit-ap-optical"
    request = approved.target.request
    params = dict(
        site_id=str(site.site_id), requested_launch_id=launch_id,
        fit_ap_id=str(request.fit_ap_id), address_id=str(request.address_id), limit=1,
    )
    headers = {DESKTOP_SESSION_HEADER: "a"*32}
    with TestClient(app) as client:
        assert client.get(path, params=params).status_code == 401
        assert client.get(path, params=params | {"site_id": "99"}, headers=headers).status_code == 409
        assert client.get(path, params=params | {"requested_launch_id": "wrong"}, headers=headers).status_code == 409
        assert client.get(path, params=params | {"unexpected": "1"}, headers=headers).status_code == 400
        assert client.get(path, params=[*params.items(), ("limit", "2")], headers=headers).status_code == 400
        response = client.get(path, params=params, headers=headers)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        [item] = response.json()["items"]
        assert (item["ac_id"], item["observed_at_ns"], item["rx_dbm"], item["tx_dbm"]) == (
            request.ac_id, "101", -7.55, -6.09,
        )
        assert client.get(path, params=params | {"address_id": "999"}, headers=headers).status_code == 404
        site.enroll_source_generation(request.target.source_id)
        assert client.get(path, params=params, headers=headers).json()["items"] == []
        preferred.closed.set()
        assert client.get(path, params=params, headers=headers).status_code == 503


@pytest.mark.parametrize("missing", ["ap", "ac"])
def test_optical_reader_requires_both_latest_source_bindings(native_optics, missing):
    from threading import Event

    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current

    site, prepare, _ = native_optics
    approved = prepare(101)
    assert optical.publish_native_fit_ap_optical(approved) == 1
    request = approved.target.request
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    query = dict(fit_ap_id=request.fit_ap_id, address_id=request.address_id, after="", limit=10)
    device_id = request.fit_ap_id if missing == "ap" else request.ac_id
    assert len(read_fit_ap_optical_current(view, **query)[0]) == 1
    with closing(site._open("static", writable=True)) as db, db:
        db.execute(
            "DELETE FROM source_device_bindings WHERE source_id=? AND generation_id=? AND device_id=?",
            (request.target.source_id, request.target.generation_id, device_id),
        )
    static_path = site.directory / "static.sqlite3"
    dynamic_path = site.directory / "dynamic.sqlite3"
    static_before = static_path.read_bytes()
    dynamic_before = dynamic_path.read_bytes()
    assert read_fit_ap_optical_current(view, **query) == ([], None)
    assert static_path.read_bytes() == static_before
    assert dynamic_path.read_bytes() == dynamic_before


@pytest.mark.parametrize("suffix", [
    b"% Unrecognized command found at '^' position.\r\n",
    b"  % Incomplete command found at '^' position.\r\n",
    b"Error: Failed to read diagnostics.\r\n",
    b"No transceiver module is present.\r\n",
])
def test_native_optical_rejected_reply_preserves_raw_and_previous_observation(native_optics, suffix):
    from threading import Event

    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current

    site, prepare, raw = native_optics
    good = prepare(100)
    assert optical.publish_native_fit_ap_optical(good) == 1
    # A partial positive table plus a CLI rejection is not a verified
    # observation. Explicitly non-positive diagnostics are not zero power.
    payload = suffix if suffix.startswith(b"No transceiver") else raw.read_bytes() + suffix
    rejected = prepare(101, payload, sequence=2)
    dynamic = site.directory / "dynamic.sqlite3"
    before = dynamic.read_bytes()
    files = list(raw.parent.iterdir())
    raw_before = {p: p.read_bytes() for p in files}
    with pytest.raises(ValueError, match="command rejection|no positive evidence"):
        optical.publish_native_fit_ap_optical(rejected)
    assert dynamic.read_bytes() == before
    assert {p: p.read_bytes() for p in files} == raw_before
    request = good.target.request
    rows, cursor = read_fit_ap_optical_current(
        _ReadOnlySite(site.directory, site.site_id, Event()), fit_ap_id=request.fit_ap_id,
        address_id=request.address_id, after="", limit=10,
    )
    assert cursor is None and len(rows) == 1
    assert rows[0][4:] == (100, -7.55, -6.09, "unknown", "unknown")


@pytest.mark.parametrize("case", ["valid", "rejected", "stop_after_read", "pressure", "stale", "stop_in_commit"])
def test_native_optical_run_raw_first_and_no_late_current(native_optics, monkeypatch, case):
    from threading import Event

    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.repositories import v2_persistent_fit_ap_optical as repo
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    site, prepare, raw = native_optics
    initial = prepare(100)
    slot = optical.ApprovedFitApOpticalSlot(
        initial.target, initial.capture, initial.dynamic_file_id, initial.raw_directory_id,
        initial.raw_file_id, initial.receipt_file_id, initial.static_file_id,
    )
    reply = raw.read_bytes()
    if case == "rejected":
        reply += b"% Unrecognized command found at '^' position.\r\n"
    raw.write_bytes(b"")
    receipt_path = raw.with_suffix(".receipt")
    receipt_path.write_bytes(b"")
    original = optical._publish_approved_empty_pair
    monkeypatch.setattr(optical, "_publish_approved_empty_pair", lambda *args, **kw: original(
        *args, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    monkeypatch.setattr(optical, "time_ns", lambda: 101)
    stop, budget = Event(), ResourceBudget()
    calls = []

    class Session:
        host = initial.target.approved_address

        def send_command_timing(self, command, **options):
            assert command == "display transceiver diagnosis interface"
            assert options == dict(read_timeout=12, last_read=2, strip_prompt=False, strip_command=False)
            calls.append("capture")
            if case == "stop_after_read":
                stop.set()
            return reply.decode("utf-8")

    def sample():
        if not calls:
            return ResourceSample(budget.disk_soft_bytes + 1)
        if case == "stale":
            site.enroll_source_generation(initial.capture.target.target.source_id)
        return ResourceSample(
            budget.disk_soft_bytes if case == "pressure" else budget.disk_soft_bytes + 1,
        )

    if case == "stop_in_commit":
        original_qualify = repo._qualify

        def qualify(db, site_id, **kwargs):
            original_qualify(db, site_id, **kwargs)
            db.set_trace_callback(
                lambda statement: stop.set() if "INSERT INTO " in statement and "fit_ap_optical_current" in statement else None,
            )

        monkeypatch.setattr(repo, "_qualify", qualify)

    def run():
        return optical.run_native_fit_ap_optical(
            slot, collect=fit_ap.ApprovedH3cFitApOpticalCollector(initial.target, Session()),
            budget=budget, sample=sample, stop=stop,
        )

    if case == "valid":
        witness, count = run()
        assert count == 1 and witness.receipt_sha256 == sha256(receipt_path.read_bytes()).hexdigest()
    elif case in {"stop_after_read", "pressure", "stop_in_commit"}:
        with pytest.raises(optical.NativeFitApOpticalDeferred) as deferred:
            run()
        assert deferred.value.projection.receipt_sha256 == sha256(receipt_path.read_bytes()).hexdigest()
    elif case == "stale":
        with pytest.raises(PermissionError, match="current target"):
            run()
    else:
        with pytest.raises(ValueError, match="command rejection"):
            run()
    assert calls == ["capture"] and raw.read_bytes() == reply and receipt_path.read_bytes()

    request = initial.target.request
    rows, cursor = repo.read_fit_ap_optical_current(
        _ReadOnlySite(site.directory, site.site_id, Event()), fit_ap_id=request.fit_ap_id,
        address_id=request.address_id, after="", limit=10,
    )
    assert cursor is None
    if case == "valid":
        assert len(rows) == 1 and rows[0][4:] == (101, -7.55, -6.09, "unknown", "unknown")
    else:
        assert rows == []
        with closing(site._open("dynamic")) as db:
            assert db.execute("SELECT count(*) FROM fit_ap_optical_current").fetchone() == (0,)


def test_catalog_optics_paginates_only_current_qualified_interfaces(native_optics):
    """A stale physical page must not hide real current observations."""
    from threading import Event

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    site, prepare, raw = native_optics
    approved = prepare(100)
    assert optical.publish_native_fit_ap_optical(approved) == 1
    request = approved.target.request
    source = request.target.source_id
    old = request.target.generation_id
    current = site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source, current, request.target.local_device_id), request.fit_ap_id)
    site.bind_source_device(SourceDeviceKey(source, current, request.controller.local_device_id), request.ac_id)
    alternate = site.register_management_address(request.fit_ap_id, "BACKUP", "192.0.2.25")

    # Seed actual integer Dynamic rows for the read regression.  The older
    # generation exceeds the internal chunk size; wrong-AC and other-address
    # rows also must never enter this current page or determine has_more.
    def row(interface, generation, *, address=request.address_id, ac=request.ac_id):
        return (request.fit_ap_id, address, interface, ac, source, generation, 101,
                -7.0, -4.0, "a"*64)

    with closing(site._open("dynamic", writable=True)) as db, db:
        db.executemany(
            """INSERT INTO fit_ap_optical_current
               (fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,evidence)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            [row(f"OLD-{i:03}", old) for i in range(131)] + [
                row("ZZ-CURRENT-1", current),
                row("ZZ-CURRENT-2", current),
                row("ZZZ-OLD-TAIL", old),
                row("ZZ-WRONG-AC", current, ac=request.ac_id + 999),
                row("ZZ-BACKUP-ONLY", current, address=alternate),
            ],
        )
    before = {p: p.read_bytes() for p in (site.directory / "static.sqlite3", site.directory / "dynamic.sqlite3", raw)}
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    launch, token = "b"*32, "a"*32
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    install_persistent_fit_ap_optical_route(app, view, launch)
    params = dict(site_id=str(site.site_id), requested_launch_id=launch,
                  fit_ap_id=str(request.fit_ap_id), address_id=str(request.address_id), limit=1)
    with TestClient(app) as client:
        def read(**extra):
            response = client.get("/api/v2/integer/catalog/fit-ap-optical", params=params | extra,
                                  headers={DESKTOP_SESSION_HEADER: token})
            assert response.status_code == 200
            assert response.headers["Cache-Control"] == "no-store"
            return response.json()
        first = read()
        assert [item["interface"] for item in first["items"]] == ["ZZ-CURRENT-1"]
        assert first["next_cursor"] == "ZZ-CURRENT-1"
        second = read(after=first["next_cursor"])
        assert [item["interface"] for item in second["items"]] == ["ZZ-CURRENT-2"]
        assert second["next_cursor"] is None
        assert read(address_id=str(alternate))["items"][0]["interface"] == "ZZ-BACKUP-ONLY"
        assert read(after="ZZ-CURRENT-2")["items"] == []
        assert read(after="ZZ-CURRENT-2")["next_cursor"] is None
    assert all(p.read_bytes() == content for p, content in before.items())
