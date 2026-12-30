"""Native MR projection: real Raw pair/SQLite with emulated Windows handle pins."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import os
from sqlite3 import connect
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, _ReadOnlySite
from netconsole.services.online_mr.v2_native_mesh_projection import MR_MESH_COMMAND, locate_native_mr_mesh_rows, parse_native_mr_mesh_rows

# Exact real H3C table field form from the existing mature online MR parser tests.
_RESPONSE = (f"<MR>{MR_MESH_COMMAND}\n"
             " Peer Name              Peer MAC       RSSI BSSID          Interface         Link state       Online time\n"
             " bc5a-3457-7540         bc5a-3457-755f 51   74ad-cb9d-3321 WLAN-MeshLink694  Active(ax)       00h 36m 52s\n"
             "                        4ce9-e4ef-aae0 30   5cf7-9605-960f WLAN-MeshLink24   Standby(a)       00h 43m 07s\n"
             "<MR>\n").encode()

_CHANNEL_BUSY_RESPONSE = (
    b"<MR> display ar5drv 2 channelbusy\n"
    b"ChannelBusy information\nCtl Channel: 149\nChannel Band: 80MHz\nRecord Interval(s): 60\n"
    b"Time(h/m/s): CtlBusy(%) TxBusy(%) RxBusy(%) ExtBusy(%)\n"
    b"1 12:34:56 11 22 33 4\n2 12:35:56 12 23 34 5\n<MR>\n"
)


def test_mr_mesh_raw_line_numbers_preserve_blank_lines_and_separators():
    opening, header, active, standby, closing_prompt = _RESPONSE.splitlines()
    raw = b"\r\n".join((b"", opening, header, b"--- ---", active, b"  ", standby, closing_prompt, b""))
    located = locate_native_mr_mesh_rows(raw)
    assert [line for line, _ in located] == [5, 7]
    assert tuple(record for _, record in located) == parse_native_mr_mesh_rows(_RESPONSE)
    for line, record in located:
        assert record[3].encode() in raw.splitlines()[line - 1]


@pytest.fixture
def native_mr(tmp_path, monkeypatch, request):
    operation = getattr(request, "param", "MR_MESH_LINK")
    switch = operation == "MR_MESH_SWITCH_HISTORY"
    statistics = operation == "MR_RADIO_STATISTICS"
    radio = 2 if operation == "MR_CHANNEL_BUSY" else 3 if statistics else None
    run = tmp_path / "_runs" / "mr-mesh" / "isolated"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    site = foundation.IntegerSite(run, 8)
    site.directory.mkdir()
    foundation._build_integer_site(
        site.directory, 8, include_formal_mr_mesh=True, include_formal_mr_switch_history=switch,
        include_formal_mr_channel_busy=operation == "MR_CHANNEL_BUSY",
        include_formal_mr_radio_statistics=statistics, include_formal_quick_ping=statistics,
        include_formal_syslog=statistics, include_formal_heartbeat=statistics, include_formal_ac_mesh=statistics,
    )
    mr = site.register_device("MR", kind="mr")
    address = site.register_management_address(mr, "BACKUP", "192.0.2.12")
    source = site.register_source("collector")
    generation = site.enroll_source_generation(source)
    key = SourceDeviceKey(source, generation, 10)
    site.bind_source_device(key, mr)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("INSERT INTO tasks(task_id,state) VALUES (11,'DISPATCH_CLAIMED')")
        db.execute("INSERT INTO sessions(session_id,task_id,source_id,generation_id) VALUES (12,11,?,?)", (source,generation))
        db.execute(
            """INSERT INTO collection_admissions(task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns)
            VALUES (11,12,?,?,?,?,?,'BACKUP',1)""", (operation,source,generation,mr,address),
        )

    enrollment = TrustedV2CatalogEnrollment(run, 8, "a"*64, "a"*16, "b"*32, "c"*64)
    reservation = ApprovedV2CollectorReservation(enrollment, "d"*32)
    target = mesh.IntegerMrMeshTarget(8, key, mr, address, "BACKUP")
    folder = site.directory / "raw" / mesh.mr_command_contract(operation, radio)[0] / "session-12"
    folder.mkdir(parents=True)
    raw, receipt = folder / "1.raw", folder / "1.receipt"
    raw.touch()
    receipt.touch()
    history = site.directory / "history.sqlite3"
    identities = {folder: b"s"*16, raw: b"r"*16, receipt: b"i"*16, history: b"h"*16,
                  site.directory / "static.sqlite3": bytes.fromhex("e"*32),
                  site.directory / "tasks.sqlite3": bytes.fromhex("7"*32)}

    class Api:
        def open_checked(self, path, _stack, **options):
            assert options["read_control"]
            return path, SimpleNamespace(volume=int(enrollment.approved_root_volume_id, 16), file_id=identities.setdefault(path,sha256(str(path).encode()).digest()[:16]))

        def create_empty_raw_slot(self, path, _stack):
            with path.open("xb"):
                pass
            return self.open_checked(path, _stack, read_control=True)

        def snapshot_length(self, path, limit):
            n = path.stat().st_size
            if n > limit:
                raise ValueError("native snapshot exceeds bound")
            return n

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

        def snapshot_chunks(self, path, size):
            yield self.read_snapshot(path, min(size, 512))

    root = SimpleNamespace(api=Api(), acl=SimpleNamespace(check=lambda *_args, **_kwargs: None),
                           volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id)

    @contextmanager
    def pin(actual):
        assert actual == enrollment.root
        yield root

    @contextmanager
    def reserve(approved, *, approved_static_file_id, approved_tasks_file_id):
        assert approved is reservation and approved_static_file_id == "e"*32 and approved_tasks_file_id == "7"*32
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    events = []

    def flush(path, payload):
        events.append(path.name)
        with path.open("rb+") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    monkeypatch.setattr(mesh, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(mesh, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(mesh, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    slot = mesh.ApprovedMrMeshRawSlot(reservation,target,"192.0.2.12",11,12,1,"e"*32,"7"*32,
                                      identities[history].hex(),identities[folder].hex(),identities[raw].hex(),identities[receipt].hex(),
                                      operation, radio)

    def confirmed_response(payload=_RESPONSE, *, approved_slot=slot, received_ns=1797897600123456789):
        # TEST stand-in for the missing independently authorized production MR
        # producer. Use real shared Raw-first primitive, not fabricated DB facts.
        target_folder = folder.with_name(f"session-{approved_slot.session_id}")
        body = mesh.canonical_mr_mesh_receipt(approved_slot, payload, received_ns)
        _publish_approved_empty_pair(root,target_folder,sequence=approved_slot.sequence,raw_file_id=approved_slot.raw_file_id,
            receipt_file_id=approved_slot.receipt_file_id,payload=payload,receipt=body,
            payload_limit=mesh.MAX_MR_MESH_RAW,receipt_limit=4096,write_and_flush=flush)
        return mesh.ApprovedMrMeshProjection(approved_slot, sha256(body).hexdigest())

    return site, slot, raw, receipt, events, confirmed_response


@pytest.mark.parametrize("native_mr", ["MR_RADIO_STATISTICS"], indirect=True)
def test_mr_radio_cycle_admission_rolls_back_tasks_and_original_round_on_lock(native_mr):
    from sqlite3 import OperationalError

    from netconsole.repositories.v2_mr_runtime_dispatch_origins import admit_mr_radio_cycle_round, require_mr_radio_cycle_terminal
    from netconsole.repositories.v2_persistent_collection_tasks import finish_collection_task

    site, slot, *_ = native_mr
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    first_scope = dict(target=slot.target, launch_id="a" * 32, cycle_id="b" * 32,
                       address=slot.address, radio=slot.radio, period_seconds=5)
    first = admit_mr_radio_cycle_round(view, round_number=1, **first_scope)
    finish_collection_task(view, first, outcome="CANCELLED", error_code="FIXTURE_STOP")
    with closing(connect(site.directory / "tasks.sqlite3", isolation_level=None)) as reader:
        reader.execute("BEGIN")
        assert reader.execute("SELECT COUNT(*) FROM mr_radio_statistics_cycle_rounds").fetchone() == (1,)
        with pytest.raises(OperationalError, match="locked"):
            admit_mr_radio_cycle_round(view, round_number=2, **first_scope)
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT round_count FROM mr_radio_statistics_cycle_rounds").fetchall() == [(1,)]
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (2,)
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (2,)
    with pytest.raises(PermissionError, match="original scope"):
        admit_mr_radio_cycle_round(view, round_number=2, **(first_scope | {"radio": 1}))
    second = admit_mr_radio_cycle_round(view, round_number=2, **first_scope)
    with pytest.raises(PermissionError, match="terminal Task"):
        require_mr_radio_cycle_terminal(
            view, launch_id=first_scope["launch_id"], cycle_id=first_scope["cycle_id"],
            source_id=first.source_id, generation_id=first.generation_id, device_id=first.device_id,
            address_id=first.address_id, role=first.role, address=slot.address, radio=slot.radio, period_seconds=5,
        )
    assert (second.task_id, second.session_id) == (first.task_id + 1, first.session_id + 1)


@pytest.mark.parametrize("native_mr", ["MR_RADIO_STATISTICS"], indirect=True)
def test_resident_mr_radio_cycle_proves_zero_and_every_admitted_round(native_mr):
    from sqlite3 import OperationalError

    from netconsole.backend.v2_product_runtime_resident_mr_radio import require_resident_mr_radio_terminal
    from netconsole.backend.v2_product_runtime_resident_plan import _canonical
    from netconsole.repositories.v2_mr_runtime_dispatch_origins import (
        admit_mr_radio_cycle_round, bind_resident_mr_radio_cycle, require_mr_radio_cycle_terminal,
    )
    from netconsole.repositories.v2_persistent_collection_tasks import finish_collection_task

    site, slot, *_ = native_mr
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    cycle = dict(launch_id="a" * 32, cycle_id="b" * 32, address=slot.address, radio=slot.radio, period_seconds=5)
    target = slot.target
    endpoint = dict(source_id=target.source.source_id, generation_id=target.source.generation_id,
                    device_id=target.device_id, address_id=target.address_id, role=target.role)
    pending = {
        "action": "START_PENDING", "site_id": str(site.site_id), "launch_id": cycle["launch_id"],
        "source_id": target.source.source_id, "generation_id": target.source.generation_id,
        "mr_radio_cycle_id": cycle["cycle_id"], "sequence": 1, "plan_generation": 8,
        "plan": {"period_seconds": 5, "mr_radio_statistics": [{
            "device_id": target.device_id, "address_id": target.address_id, "role": target.role,
            "address": slot.address, "radio": slot.radio,
        }]},
    }
    active = pending | {"action": "ACTIVE", "sequence": 2}
    revision = sha256(_canonical(pending)).hexdigest()

    def terminal(**overrides):
        return require_mr_radio_cycle_terminal(view, **(cycle | endpoint | {"resident_plan_sha256": revision} | overrides))

    def admit(position, *, plan=revision):
        return admit_mr_radio_cycle_round(view, target=target, round_number=position, resident_plan_sha256=plan, **cycle)

    with pytest.raises(PermissionError, match="durable original rounds"):
        terminal()
    bind_resident_mr_radio_cycle(view, **cycle, **endpoint, plan_sha256=revision)
    assert terminal() == ()
    assert require_resident_mr_radio_terminal(None, view, None, pending, pending) == ()
    with pytest.raises(PermissionError, match="differs from its original plan claim"):
        require_resident_mr_radio_terminal(None, view, None, active | {"plan_generation": 9}, pending)
    with pytest.raises(PermissionError, match="original plan binding"):
        require_resident_mr_radio_terminal(None, view, None, active, pending | {"sequence": 8})
    with pytest.raises(PermissionError, match="already used"):
        bind_resident_mr_radio_cycle(view, **cycle, **endpoint, plan_sha256=revision)
    for wrong_scope in ({"resident_plan_sha256": "d" * 64}, {"resident_plan_sha256": None},
                        {"cycle_id": "e" * 32}, {"launch_id": "f" * 32}, {"radio": 1},
                        {"generation_id": target.source.generation_id + 1}):
        with pytest.raises(PermissionError, match="original plan binding"):
            terminal(**wrong_scope)
    with pytest.raises(PermissionError, match="original plan binding"):
        admit(1, plan=None)
    with pytest.raises(PermissionError, match="out of sequence"):
        admit(2)
    with closing(connect(site.directory / "tasks.sqlite3", isolation_level=None)) as reader:
        reader.execute("BEGIN")
        assert reader.execute("SELECT round_count FROM mr_radio_statistics_resident_cycles").fetchall() == [(0,)]
        with pytest.raises(OperationalError, match="locked"):
            admit(1)
    assert terminal() == ()
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (1,)

    first = admit(1)
    with pytest.raises(PermissionError, match="terminal Task"):
        terminal()
    finish_collection_task(view, first, outcome="CANCELLED", error_code="FIXTURE_STOP")
    second = admit(2)
    finish_collection_task(view, second, outcome="FAILED", error_code="FIXTURE_FAILURE")
    assert [(item.task_id, item.session_id, item.outcome, origin) for item, origin in terminal()] == [
        (first.task_id, first.session_id, "CANCELLED", None),
        (second.task_id, second.session_id, "FAILED", None),
    ]
    reopened = _ReadOnlySite(site.directory, site.site_id, Event())
    assert [(item.task_id, item.session_id) for item in require_resident_mr_radio_terminal(
        None, reopened, None, active, pending,
    )] == [(first.task_id, first.session_id), (second.task_id, second.session_id)]
    with pytest.raises(PermissionError, match="unactivated"):
        require_resident_mr_radio_terminal(None, reopened, None, pending, pending)

    with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
        db.execute("DELETE FROM mr_radio_statistics_cycle_rounds WHERE task_id=?", (second.task_id,))
        db.execute("UPDATE mr_radio_statistics_cycle_rounds SET round_count=1 WHERE task_id=?", (first.task_id,))
    with pytest.raises(PermissionError, match="complete original rounds"):
        terminal()
    with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
        db.execute("DELETE FROM mr_radio_statistics_cycle_rounds WHERE task_id=?", (first.task_id,))
    with pytest.raises(PermissionError, match="complete original rounds"):
        terminal()


@pytest.mark.parametrize("native_mr", ["MR_MESH_SWITCH_HISTORY"], indirect=True)
def test_native_switch_history_exact_raw_to_cold_facts(native_mr, monkeypatch):
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.services.online_mr.v2_native_switch_history_projection import MR_SWITCH_HISTORY_COMMAND
    site,slot,raw,receipt,events,_ = native_mr
    payload=(f"<MR>{MR_SWITCH_HISTORY_COMMAND}\n"
             " Peer Name Peer MAC Reason In/Out RSSI Switched At ActiveTime\n"
             " bc5a-3457-cde0 bc5a-3457-cdef(A) N/A 54/0 01-01 00:00:01 01h 07m 41s\n"
             "                0000-0000-0000(A) Link establish 0 /0 12-31 23:59:59 00h 00m 07s\n"
             " bc5a-3457-cc60 bc5a-3457-cc7f(A) Active link fault 27/27 12-31 23:59:59 00h 00m 00s\n"
             "<MR>\n").encode()
    from netconsole.services.online_mr.v2_native_switch_history_projection import parse_native_mr_switch_history
    for bad in (payload.removesuffix(b"<MR>\n"),payload.replace(b"12-31 23:59:59",b"02-30 23:59:59"),
                payload.replace(b"Active link fault",b"--More--")):
        with pytest.raises(ValueError):
            parse_native_mr_switch_history(bad)
    monkeypatch.setattr(dispatch,"_reserve_persistent_v2_collector",mesh._reserve_persistent_v2_collector)
    monkeypatch.setattr(dispatch,"pin_persistent_windows_root",mesh.pin_persistent_windows_root)
    def flush(path,data):
        events.append(path.name)
        with path.open("rb+") as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
    monkeypatch.setattr(dispatch,"_publish_approved_empty_pair",lambda root,folder,**kwargs:
        _publish_approved_empty_pair(root,folder,write_and_flush=flush,**kwargs))
    class Host:
        host=slot.address
        def send_command_timing(self, command, **kwargs):
            assert command==MR_SWITCH_HISTORY_COMMAND
            return payload.decode()
    budget=ResourceBudget()
    from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task, transition_collection_task
    with mesh._reserve_persistent_v2_collector(slot.reservation,approved_static_file_id=slot.static_file_id,
            approved_tasks_file_id=slot.tasks_file_id) as owned:
        admission=bind_existing_collection_task(owned,task_id=slot.task_id,session_id=slot.session_id,
            operation=slot.operation,source_id=slot.target.source.source_id,generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id,address_id=slot.target.address_id,role=slot.target.role)
        transition_collection_task(owned,admission,expected="DISPATCH_CLAIMED",state="RUNNING")
    approval=dispatch.capture_mr_mesh(slot, session=Host(), budget=budget,
                                     sample=lambda:ResourceSample(budget.disk_soft_bytes+1),stop=Event())
    assert events==["1.raw","1.receipt"] and raw.read_bytes()==payload
    assert mesh.project_mr_mesh(approval)==3
    assert mesh.project_mr_mesh(approval)==3
    rows=mesh.read_mr_mesh(approval)
    assert [row[14] for row in rows]==["01-01 00:00:01","12-31 23:59:59","12-31 23:59:59"]
    assert rows[1][9]=="0000-0000-0000" and rows[1][8]==""
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone()==(0,)
        assert db.execute("SELECT operation,outcome,fact_count,raw_locator FROM collection_history_index").fetchone()==(
            "MR_MESH_SWITCH_HISTORY","OBSERVED",3,"mr_mesh_switch_history/session-12/1.raw")
    from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task, finish_collection_task
    # Existing owner finishes only after its session has closed and verified Facts.
    with mesh._reserve_persistent_v2_collector(slot.reservation,approved_static_file_id=slot.static_file_id,
            approved_tasks_file_id=slot.tasks_file_id) as owned:
        admission=bind_existing_collection_task(owned,task_id=slot.task_id,session_id=slot.session_id,
            operation=slot.operation,source_id=slot.target.source.source_id,generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id,address_id=slot.target.address_id,role=slot.target.role)
        finish_collection_task(owned,admission,outcome="OBSERVED",fact_count=3,raw_receipt_sha256=approval.receipt_sha256,
            raw_file_id=slot.raw_file_id,receipt_file_id=slot.receipt_file_id,raw_locator="mr_mesh_switch_history/session-12/1.raw",
            observed_at_ns=approval.received_ns)
    from netconsole.backend.v2_product_runtime_mr_history import _verified_command
    from netconsole.repositories.v2_persistent_mr_mesh_link import read_native_mesh_history_page
    with mesh._reserve_persistent_v2_collector(slot.reservation,approved_static_file_id=slot.static_file_id,
            approved_tasks_file_id=slot.tasks_file_id) as reopened, mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        page,more=read_native_mesh_history_page(reopened,operation=slot.operation,device_id=slot.target.device_id,
            address_id=slot.target.address_id,role=slot.target.role,source_id=slot.target.source.source_id,
            generation_id=slot.target.source.generation_id,start=approval.received_ns-1,before=approval.received_ns+1)
        assert not more and len(page)==1
        actual=_verified_command(reopened,root,page[0])
        assert actual["observation_semantics"]=="DEVICE_REPORTED_SWITCH_HISTORY"
        assert actual["historical_role"]=="BACKUP" and actual["raw_sha256"]==sha256(payload).hexdigest()
        assert [row["reported_switched_at"] for row in actual["observations"]]==[row[14] for row in rows]
        assert all(row["event_at_ns"] is None and row["ap_device_id"] is None for row in actual["observations"])

    from contextlib import contextmanager
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from netconsole.backend.v2_product_runtime_mr_history import install_runtime_mr_history

    @contextmanager
    def hold_site():
        with mesh._reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id,
                approved_tasks_file_id=slot.tasks_file_id) as owned, mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
            yield owned, root, None

    @contextmanager
    def hold_local_source(_site):
        yield SimpleNamespace(source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id)

    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id), launch_id="a" * 32,
                              hold_site=hold_site, hold_local_source=hold_local_source)
    app = FastAPI()

    @app.middleware("http")
    async def desktop(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    install_runtime_mr_history(app, runtime, lease_active=lambda: True)
    archive_params = {"site_id": str(site.site_id), "requested_launch_id": runtime.launch_id,
        "device_id": str(slot.target.device_id), "address_id": str(slot.target.address_id), "role": slot.target.role,
        "from_ns": str(approval.received_ns - 1), "before_ns": str(approval.received_ns + 1), "limit": 1}
    with TestClient(app) as client:
        response = client.get("/api/v2/integer/history-index/mr-mesh-switch-history/archive", params=archive_params)
        assert response.status_code == 200, response.text
        archive = response.json()
        assert archive["operation"] == "MR_MESH_SWITCH_HISTORY"
        assert len(archive["items"]) == 1 and archive["items"][0]["task_id"] == slot.task_id
        assert archive["items"][0]["raw_locator"] == "mr_mesh_switch_history/session-12/1.raw"
        assert archive["next_cursor"] is None
    with pytest.raises(PermissionError):
        mesh.read_mr_mesh(replace(approval,slot=replace(slot,operation="MR_MESH_LINK")))
    raw.write_bytes(payload+b"changed")
    with pytest.raises(ValueError,match="receipt changed"):
        mesh.read_mr_mesh(approval)


def test_original_parser_exact_complete_table_no_inferred_radio_or_clock():
    rows = parse_native_mr_mesh_rows(_RESPONSE)
    assert rows == (("bc5a-3457-7540","bc5a-3457-755f","74ad-cb9d-3321","WLAN-MeshLink694","Active(ax)",51,"ax","00h 36m 52s"),
                    ("","4ce9-e4ef-aae0","5cf7-9605-960f","WLAN-MeshLink24","Standby(a)",30,"a","00h 43m 07s"))
    with pytest.raises(ValueError, match="complete"):
        parse_native_mr_mesh_rows(_RESPONSE.removesuffix(b"<MR>\n"))
    with pytest.raises(ValueError, match="unrecognized"):
        parse_native_mr_mesh_rows(_RESPONSE.replace(b"<MR>\n",b"unparsed response row\n<MR>\n",1))


def test_verified_raw_first_history_idempotence_and_exact_read(native_mr):
    site,slot,raw,receipt,events,confirm = native_mr
    approval = confirm()
    assert events == ["1.raw","1.receipt"] and raw.read_bytes() == _RESPONSE
    with pytest.raises(ValueError, match="committed observations differ"):
        mesh.read_mr_mesh(approval)
    assert mesh.project_mr_mesh(approval) == 2
    assert mesh.project_mr_mesh(approval) == 2
    with closing(site._open("tasks")) as db:
        assert db.execute(
            "SELECT operation,outcome,fact_count FROM collection_admissions WHERE task_id=11",
        ).fetchone() == ("MR_MESH_LINK", "OBSERVED", 2)
    with closing(site._open("history")) as db:
        assert db.execute(
            "SELECT operation,outcome,fact_count,raw_locator FROM collection_history_index WHERE task_id=11",
        ).fetchone() == ("MR_MESH_LINK", "OBSERVED", 2, "mr_mesh_link/session-12/1.raw")
    rows = mesh.read_mr_mesh(approval)
    assert len(rows) == 2 and rows[0][3:8] == (slot.target.device_id,slot.target.address_id,
        slot.target.source.source_id,slot.target.source.generation_id,1797897600123456789)
    assert tuple(row[8:16] for row in rows) == parse_native_mr_mesh_rows(_RESPONSE)
    assert raw.read_bytes() == _RESPONSE and sha256(receipt.read_bytes()).hexdigest() == approval.receipt_sha256
    from netconsole.repositories.v2_persistent_mr_mesh_link import read_native_mr_mesh_current
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as current_site:
        current = read_native_mr_mesh_current(
            current_site, device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
        )
    assert current == {
        "device_id": slot.target.device_id, "address_id": slot.target.address_id, "role": slot.target.role,
        "source_id": slot.target.source.source_id, "generation_id": slot.target.source.generation_id,
        "task_id": slot.task_id, "session_id": slot.session_id, "received_ns": rows[0][7],
        "receipt_sha256": approval.receipt_sha256,
        "observations": [list(row) for row in parse_native_mr_mesh_rows(_RESPONSE)],
    }


def test_wrong_scope_and_raw_tampering_do_not_publish(native_mr):
    site,slot,raw,_,_,confirm=native_mr
    approval=confirm()
    with pytest.raises(PermissionError,match="scope changed"):
        mesh.project_mr_mesh(replace(approval,slot=replace(slot,task_id=99)))
    with pytest.raises(PermissionError,match="scope changed"):
        mesh.project_mr_mesh(replace(approval,slot=replace(slot,target=replace(slot.target,role="PRIMARY"))))
    raw.write_bytes(_RESPONSE+b"tampered")
    with pytest.raises(ValueError,match="receipt changed"):
        mesh.project_mr_mesh(approval)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)


def test_receipt_tampering_after_raw_publication_does_not_project(native_mr):
    site, _, raw, receipt, _, confirm = native_mr
    approval = confirm()
    assert raw.read_bytes() == _RESPONSE

    receipt.write_bytes(receipt.read_bytes() + b"tampered")

    with pytest.raises(ValueError, match="receipt empty or changed"):
        mesh.project_mr_mesh(approval)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)


def test_failed_or_zero_command_preserves_raw_and_does_not_invent_observation(native_mr):
    site,_,raw,_,_,confirm=native_mr
    payload=f"<MR>{MR_MESH_COMMAND}\n% Unrecognized command\n<MR>\n".encode()
    approval=confirm(payload)
    with pytest.raises(ValueError,match="complete"):
        mesh.project_mr_mesh(approval)
    assert raw.read_bytes()==payload
    header=_RESPONSE.splitlines()[1]
    with pytest.raises(ValueError,match="no positive observations"):
        parse_native_mr_mesh_rows(f"<MR>{MR_MESH_COMMAND}\n".encode()+header+b"\n<MR>\n")
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone()==(0,)


def test_stale_generation_and_completed_task_never_backfill(native_mr):
    site,slot,raw,_,_,confirm=native_mr
    approval=confirm()
    with closing(site._open("tasks",writable=True)) as db,db:
        db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=11")
    with pytest.raises(ValueError,match="terminal state differs"):
        mesh.project_mr_mesh(approval)
    with closing(site._open("tasks",writable=True)) as db,db:
        db.execute("UPDATE tasks SET state='DISPATCH_CLAIMED' WHERE task_id=11")
    site.enroll_source_generation(slot.target.source.source_id)
    with pytest.raises(PermissionError,match="scope changed"):
        mesh.project_mr_mesh(approval)
    assert raw.read_bytes()==_RESPONSE


def test_generation_retired_after_admission_keeps_terminal_history_without_replacing_current(native_mr, monkeypatch):
    from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as application

    site, slot, raw, _, _, confirm = native_mr
    approval = confirm()
    newer_generation = site.enroll_source_generation(slot.target.source.source_id)
    newer_current = (
        slot.target.device_id, slot.target.address_id, slot.target.role, slot.target.source.source_id,
        newer_generation, 99, 100, 1797897600123456790, "a" * 64, "[]",
    )
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute(
            "INSERT INTO mr_mesh_link_current VALUES(?,?,?,?,?,?,?,?,?,?)", newer_current,
        )
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=?", (slot.task_id,))

    # Model a generation change after the in-flight operation's last admission
    # check and before its terminal Tasks/History/Dynamic transaction.
    monkeypatch.setattr(
        application, "current_mr_mesh_scope",
        lambda *_args, **_kwargs: ("192.0.2.12", "RUNNING"),
    )
    assert mesh.project_mr_mesh(approval) == 2

    with closing(site._open("dynamic")) as db:
        current = db.execute(
            "SELECT * FROM mr_mesh_link_current WHERE device_id=? AND address_id=? AND role=?",
            (slot.target.device_id, slot.target.address_id, slot.target.role),
        ).fetchone()
    assert current == newer_current
    with closing(site._open("history")) as db:
        assert db.execute(
            "SELECT outcome,fact_count FROM collection_history_index WHERE task_id=?", (slot.task_id,),
        ).fetchone() == ("OBSERVED", 2)
    assert raw.read_bytes() == _RESPONSE


def test_independently_approved_get_is_exact_and_has_no_inferred_device_clock(native_mr):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.v2_persistent_mr_mesh_link import (
        ApprovedMrMeshHistory,MrMeshHistoryReader,install_mr_mesh_history_route,
    )
    site,slot,raw,receipt,_,confirm=native_mr
    projection=confirm()
    mesh.project_mr_mesh(projection)
    with closing(site._open("tasks",writable=True)) as db,db:
        db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=11")
    before=(raw.read_bytes(),receipt.read_bytes(),(site.directory/"history.sqlite3").read_bytes())
    launch="a"*32
    approved=ApprovedMrMeshHistory(projection,launch)
    authority=[approved]
    app=FastAPI()

    @app.middleware("http")
    async def authenticated(request,call_next):
        request.state.desktop_session_authenticated=request.headers.get("x-test-session")=="approved"
        return await call_next(request)

    install_mr_mesh_history_route(app,slot.reservation.enrollment,launch,lease_active=lambda:True,
                                  reader=MrMeshHistoryReader(approved,lambda:authority[0]))
    client=TestClient(app)
    path="/api/v2/integer/mr/mesh-link/history"
    params={"site_id":"8","requested_launch_id":launch}
    headers={"x-test-session":"approved"}
    assert client.get(path,params=params).status_code==401
    assert client.get(path,params={**params,"site_id":"9"},headers=headers).status_code==409
    response=client.get(path,params=params,headers=headers)
    assert response.status_code==200 and response.headers["cache-control"]=="no-store"
    body=response.json()
    assert body["management_role"]=="BACKUP" and body["management_address"]=="192.0.2.12"
    assert len(body["items"])==2
    row=body["items"][0]
    assert row["received_ns"]=="1797897600123456789" and row["device_clock"] is None
    assert row["reported_rssi"]==51 and row["reported_link_state"]=="Active(ax)" and row["reported_online_time"]=="00h 36m 52s"
    assert "radio" not in row and "receipt_sha256" not in row
    assert (raw.read_bytes(),receipt.read_bytes(),(site.directory/"history.sqlite3").read_bytes())==before
    authority[0]=None
    assert client.get(path,params=params,headers=headers).status_code==403


def test_native_mr_session_metrics_require_verified_observed_raw_lineage(native_mr):
    from netconsole.backend.v2_native_mr_session_metrics import read_native_mr_session_metric_facts
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
    from netconsole.services.online_mr.v2_native_session_metrics import project_native_mr_session_metric_facts

    site, slot, raw, _receipt, _events, confirm = native_mr
    approval = confirm()
    assert mesh.project_mr_mesh(approval) == 2

    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as reopened, mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        item = read_collection_history_task(reopened, slot.task_id)
        facts = read_native_mr_session_metric_facts(reopened, root, (item,))

    assert [fact.metric_value for fact in facts] == [51, 30]
    assert all(fact.metric_name == "reported_rssi" and fact.unit == "device-reported" for fact in facts)
    assert [(fact.task_id, fact.session_id, fact.ordinal) for fact in facts] == [(11, 12, 1), (11, 12, 2)]
    assert all(fact.raw_receipt_sha256 == approval.receipt_sha256 for fact in facts)
    assert facts[0].interface == "WLAN-MeshLink694" and facts[1].link_state == "Standby(a)"

    with pytest.raises(ValueError, match="verified observed"):
        project_native_mr_session_metric_facts(replace(item, outcome="RAW_ONLY"), {})
    with pytest.raises(ValueError, match="verified MR command lineage"):
        project_native_mr_session_metric_facts(item, {"raw_receipt_sha256": "0" * 64})

    raw.write_bytes(_RESPONSE + b"changed")
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as reopened, mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        with pytest.raises(ValueError, match="Raw payload differs from its receipt"):
            read_native_mr_session_metric_facts(reopened, root, (item,))


def test_optional_history_capability_does_not_rebuild_existing_sites(tmp_path):
    import sqlite3
    existing=tmp_path/"10"
    existing.mkdir()
    foundation._build_integer_site(existing,10)
    history=existing/"history.sqlite3"
    original=history.read_bytes()
    with pytest.raises(ValueError,match="fresh non-TEST stage"):
        foundation._build_integer_site(existing,10,include_formal_mr_mesh=True)
    assert history.read_bytes()==original
    with closing(sqlite3.connect(history)) as db:
        assert db.execute("SELECT 1 FROM sqlite_schema WHERE name='mr_mesh_link_observations'").fetchone() is None


def test_private_mr_dispatch_captures_raw_and_projects_history(native_mr, monkeypatch):
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch_module
    from netconsole.backend.v2_product_mr_mesh_dispatch import HostMrMeshDispatch, MrMeshDispatchBinding
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    site, slot, raw, receipt, events, _ = native_mr
    monkeypatch.setattr(dispatch_module, "pin_persistent_windows_root", mesh.pin_persistent_windows_root)
    monkeypatch.setattr(dispatch_module, "_reserve_persistent_v2_collector", mesh._reserve_persistent_v2_collector)

    def flush(path, payload):
        events.append(path.name)
        with path.open("rb+") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    monkeypatch.setattr(
        dispatch_module,
        "_publish_approved_empty_pair",
        lambda root, folder, **kwargs: _publish_approved_empty_pair(
            root, folder, write_and_flush=flush, **kwargs,
        ),
    )

    class Host:
        host = "192.0.2.12"

        def __init__(self):
            self.calls = []

        def send_command_timing(self, command_string, **kwargs):
            self.calls.append((command_string, kwargs))
            return _RESPONSE.decode()

    host = Host()
    binding = MrMeshDispatchBinding(slot, "a" * 32)
    budget = ResourceBudget()
    dispatch = HostMrMeshDispatch(
        binding, session=host, revalidate=lambda: binding, budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    outcome = dispatch.run()
    assert outcome.observations == 2
    assert len(host.calls) == 1 and events == ["1.raw", "1.receipt"]
    assert raw.read_bytes() == _RESPONSE
    assert sha256(receipt.read_bytes()).hexdigest() == outcome.projection.receipt_sha256
    with closing(site._open("tasks")) as db:
        assert db.execute(
            "SELECT operation,outcome,fact_count FROM collection_admissions WHERE task_id=11",
        ).fetchone() == ("MR_MESH_LINK", "OBSERVED", 2)
    assert dispatch.verify_owner_completed(outcome) == 2


def test_private_mr_dispatch_retains_raw_when_task_changes(native_mr, monkeypatch):
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch_module
    from netconsole.backend.v2_product_mr_mesh_dispatch import (
        HostMrMeshDispatch, MrMeshDispatchBinding, MrMeshDispatchUnconfirmed,
    )
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    site, slot, raw, _, events, _ = native_mr
    monkeypatch.setattr(dispatch_module, "pin_persistent_windows_root", mesh.pin_persistent_windows_root)
    monkeypatch.setattr(dispatch_module, "_reserve_persistent_v2_collector", mesh._reserve_persistent_v2_collector)

    def flush(path, payload):
        events.append(path.name)
        with path.open("rb+") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    monkeypatch.setattr(
        dispatch_module,
        "_publish_approved_empty_pair",
        lambda root, folder, **kwargs: _publish_approved_empty_pair(
            root, folder, write_and_flush=flush, **kwargs,
        ),
    )

    class Host:
        host = "192.0.2.12"

        def send_command_timing(self, *_args, **_kwargs):
            with closing(site._open("tasks", writable=True)) as db, db:
                db.execute("UPDATE tasks SET state='PREPARATION_ABANDONED' WHERE task_id=11")
            return _RESPONSE.decode()

    binding = MrMeshDispatchBinding(slot, "a" * 32)
    budget = ResourceBudget()
    dispatch = HostMrMeshDispatch(
        binding, session=Host(), revalidate=lambda: binding, budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    with pytest.raises(MrMeshDispatchUnconfirmed) as caught:
        dispatch.run()
    assert caught.value.projection.slot == slot
    assert raw.read_bytes() == _RESPONSE and events == ["1.raw", "1.receipt"]
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)


def test_dispatch_rejects_other_collection_operation_before_command(native_mr, monkeypatch):
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch_module
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    site, slot, raw, receipt, _, _ = native_mr
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE collection_admissions SET operation='SWITCH_LLDP' WHERE task_id=11")
    monkeypatch.setattr(dispatch_module, "pin_persistent_windows_root", mesh.pin_persistent_windows_root)
    monkeypatch.setattr(dispatch_module, "_reserve_persistent_v2_collector", mesh._reserve_persistent_v2_collector)
    class Host:
        host = slot.address
        def send_command_timing(self, *args, **kwargs):
            pytest.fail("mismatched operation must not call device")
    budget = ResourceBudget()
    with pytest.raises(PermissionError, match="scope changed"):
        dispatch_module.capture_mr_mesh(slot, session=Host(), budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=Event())
    assert raw.read_bytes() == receipt.read_bytes() == b""


@pytest.fixture
def formal_mr_owner(native_mr, monkeypatch, tmp_path):
    from netconsole.backend import v2_product_mr_mesh_approval as owner_module
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch_module
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    site, slot, raw, receipt_file, events, _ = native_mr
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='ADMITTED' WHERE task_id=11")
    enrollment = slot.reservation.enrollment
    control = tmp_path / "protected-operator"
    control.mkdir()
    selection = SimpleNamespace(location=SimpleNamespace(directory=control, volume_id="a"*16, file_id="9"*32))
    receipt = SimpleNamespace(
        root=enrollment.root, site_id=enrollment.site_id, ready_marker_sha256=enrollment.approved_ready_marker_sha256,
        root_volume_id=enrollment.approved_root_volume_id, root_file_id=enrollment.approved_root_file_id,
        static_snapshot_sha256=enrollment.approved_snapshot_sha256,
    )
    record = {
        "kind": owner_module._KIND, "schema": 1, "site_id": str(receipt.site_id),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
        "ready_marker_sha256": receipt.ready_marker_sha256, "static_snapshot_sha256": receipt.static_snapshot_sha256,
        "launch_id": "a"*32, "source_id": slot.target.source.source_id,
        "generation_id": slot.target.source.generation_id, "local_device_id": slot.target.source.local_device_id,
        "device_id": slot.target.device_id, "address_id": slot.target.address_id, "role": slot.target.role,
        "address": slot.address, "task_id": slot.task_id, "session_id": slot.session_id, "sequence": slot.sequence,
        "guard_file_id": slot.reservation.guard_file_id, "static_file_id": slot.static_file_id,
        "tasks_file_id": slot.tasks_file_id, "history_file_id": slot.history_file_id,
        "raw_directory_id": slot.directory_id, "raw_file_id": slot.raw_file_id, "receipt_file_id": slot.receipt_file_id,
    }
    @contextmanager
    def hold(selection_arg, receipt_arg, *, filename, kind, fields):
        assert selection_arg is selection and receipt_arg is receipt
        assert filename == "product-mr-mesh-link-approval.json" and kind == owner_module._KIND
        assert set(record) == fields
        yield dict(record), None

    existing_reserve = mesh._reserve_persistent_v2_collector
    @contextmanager
    def reserve(approved, **pins):
        assert approved == slot.reservation
        with existing_reserve(slot.reservation, **pins) as view:
            yield view
    def flush(path, payload):
        events.append(path.name)
        with path.open("rb+") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    monkeypatch.setattr(owner_module, "_hold_product_grant", hold)
    monkeypatch.setattr(owner_module, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(owner_module, "pin_persistent_windows_root", mesh.pin_persistent_windows_root)
    monkeypatch.setattr(mesh, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(dispatch_module, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(dispatch_module, "pin_persistent_windows_root", mesh.pin_persistent_windows_root)
    monkeypatch.setattr(dispatch_module, "_publish_approved_empty_pair",
        lambda root, folder, **kwargs: _publish_approved_empty_pair(root, folder, write_and_flush=flush, **kwargs))
    class Host:
        host = slot.address
        calls = 0
        def send_command_timing(self, *args, **kwargs):
            self.calls += 1
            return self.response.decode()
    host = Host()
    host.response = _RESPONSE
    budget = ResourceBudget()
    def bind():
        return owner_module.bind_product_mr_mesh_owner(
            selection, receipt, "a"*32, session=host, budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )
    bind.selection, bind.receipt, bind.budget = selection, receipt, budget
    return site, slot, raw, receipt_file, events, record, host, bind


@pytest.mark.parametrize("native_mr", ["MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY"], indirect=True)
@pytest.mark.parametrize("initial_state", ["ADMITTED", "DISPATCH_CLAIMED", "RUNNING"])
def test_new_runtime_cancels_only_exact_mr_mesh_admissions_before_dispatch(native_mr, initial_state):
    from netconsole.backend.v2_product_runtime_mr_mesh_recovery import (
        recover_prior_mr_mesh_pre_dispatch_tasks,
    )
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_history_task,
        read_collection_task,
    )

    site, slot, raw, receipt_file, _events, _record, *_rest = native_mr
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state=? WHERE task_id=?", (initial_state, slot.task_id))

    identity = SimpleNamespace(
        source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
    )

    class Runtime:
        launch_id = "d" * 32

        @contextmanager
        def hold_site(self, *, exclusive=False):
            assert exclusive
            view = _ReadOnlySite(site.directory, site.site_id, Event())
            try:
                yield view, None, None
            finally:
                view.closed.set()

        @contextmanager
        def hold_local_source(self, _site):
            yield identity

    recovered, unconfirmed = recover_prior_mr_mesh_pre_dispatch_tasks(Runtime())
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    try:
        task = read_collection_task(view, slot.task_id)
        history = read_collection_history_task(view, slot.task_id)
    finally:
        view.closed.set()

    if initial_state == "ADMITTED":
        assert (recovered, unconfirmed) == (1, 0)
        assert task is not None and task.state == task.outcome == "CANCELLED"
        assert history is not None and history.outcome == "CANCELLED"
        assert history.raw_receipt_sha256 is history.raw_file_id is history.receipt_file_id is history.raw_locator is None
    else:
        assert (recovered, unconfirmed) == (0, 0)
        assert task is not None and task.state == initial_state
        assert history is None
    assert raw.exists() and receipt_file.exists()
    assert raw.read_bytes() == receipt_file.read_bytes() == b""


def test_product_runtime_startup_runs_mr_mesh_pre_dispatch_recovery(native_mr, monkeypatch):
    from netconsole.backend import v2_product_runtime_admission as runtime
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_history_task,
        read_collection_task,
    )
    from netconsole.storage.v2_catalog_operator_receipt import (
        ApprovedCatalogReceipt,
        ApprovedCatalogSelection,
        TrustedCatalogReceiptLocation,
    )

    site, slot, raw, receipt_file, *_ = native_mr
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='ADMITTED' WHERE task_id=?", (slot.task_id,))
    guard = site.directory / runtime._GUARD
    guard.touch()
    enrollment = slot.reservation.enrollment
    receipt = ApprovedCatalogReceipt(
        enrollment.root, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        site.site_id, _SCHEMA_VERSION, enrollment.approved_snapshot_sha256, enrollment.approved_ready_marker_sha256,
    )
    selection = ApprovedCatalogSelection(
        TrustedCatalogReceiptLocation(
            Path.cwd() / "NetConsole-V2-Operator" / "mr-recovery-control-profile", "f" * 16, "a" * 32,
        ), site.site_id,
    )
    identity = SimpleNamespace(
        source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
        name="collector", state="COMMITTED",
    )

    @contextmanager
    def hold_profile(_runtime):
        yield None, None, identity, "c" * 32

    @contextmanager
    def reserve(_reservation, *, approved_static_file_id, approved_tasks_file_id, native_static_write=False):
        assert approved_static_file_id and approved_tasks_file_id
        assert not native_static_write
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(runtime, "read_approved_catalog_receipt", lambda *_args, **_kwargs: receipt)
    monkeypatch.setattr(runtime, "pin_persistent_windows_root", mesh.pin_persistent_windows_root)
    monkeypatch.setattr(runtime, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(runtime, "hold_profile", hold_profile)
    monkeypatch.setattr(runtime, "read_local_source_identity", lambda *_args: True)
    monkeypatch.setattr(runtime.ProductRuntimeAdmission, "_recover_heartbeat_completions", lambda _self: None)
    monkeypatch.setattr(runtime.ProductRuntimeAdmission, "_recover_quick_ping_completions", lambda _self: None)
    monkeypatch.setattr(runtime.ProductRuntimeAdmission, "_recover_ac_resource_tasks", lambda _self: None)

    runtime.ProductRuntimeAdmission(selection, receipt, "d" * 32)

    view = _ReadOnlySite(site.directory, site.site_id, Event())
    try:
        task = read_collection_task(view, slot.task_id)
        history = read_collection_history_task(view, slot.task_id)
    finally:
        view.closed.set()
    assert task is not None and task.state == task.outcome == "CANCELLED"
    assert history is not None and history.outcome == "CANCELLED"
    assert raw.exists() and receipt_file.exists()
    assert raw.read_bytes() == receipt_file.read_bytes() == b""


def test_formal_mr_owner_route_exact_scope_durable_completion_and_no_replay(formal_mr_owner, finite_catalog_scheduler):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.v2_persistent_mr_mesh_link import install_persistent_mr_mesh_collect_route
    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    owner = bind()
    assert owner is not None
    app = FastAPI()
    @app.middleware("http")
    async def authenticated(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get("x-test-session") == "approved"
        return await call_next(request)

    view = _ReadOnlySite(site.directory, site.site_id, Event())
    install_persistent_mr_mesh_collect_route(app, view, "a"*32, owner=owner, scheduler=finite_catalog_scheduler)
    client = TestClient(app)
    url = "/api/v2/integer/catalog/mr-mesh-link/collect"
    params = {"site_id": "8", "requested_launch_id": "a"*32,
              "device_id": str(slot.target.device_id), "address_id": str(slot.target.address_id)}
    headers = {"x-test-session": "approved"}
    assert client.post(url, params=params).status_code == 401
    assert client.post(url, params={**params, "address_id": "999"}, headers=headers).status_code == 403
    assert client.post(url, params=params, headers=headers, json={"host":"192.0.2.99"}).status_code == 400
    result = client.post(url, params=params, headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["count"] == 2 and result.json()["task_id"] == 11
    assert raw.read_bytes() == _RESPONSE and events == ["1.raw", "1.receipt"]
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=11").fetchone() == ("COMPLETED",)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT outcome,fact_count FROM collection_history_index WHERE task_id=11").fetchone() == ("OBSERVED", 2)
    assert bind() is not None
    with pytest.raises(PermissionError, match="scope changed"):
        bind().run()
    assert host.calls == 1
    assert client.post(url, params=params, headers=headers).status_code == 403


def test_mr_atomic_terminal_failure_retains_raw_without_facts(formal_mr_owner, monkeypatch):
    from netconsole.repositories import v2_persistent_mr_mesh_link as repository

    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    commit = repository._commit_collection_finish

    def fail_after_writes(db, *args, **kwargs):
        commit(db, *args, **kwargs)
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (slot.task_id,)).fetchone() == ("COMPLETED",)
        assert db.execute("SELECT count(*) FROM history_db.mr_mesh_link_observations").fetchone() == (2,)
        raise RuntimeError("interrupted before terminal commit")

    monkeypatch.setattr(repository, "_commit_collection_finish", fail_after_writes)
    assert bind().run()["status"] == "raw_only"
    assert raw.read_bytes() == _RESPONSE and receipt.read_bytes() and host.calls == 1
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (slot.task_id,)).fetchone() == ("RAW_ONLY",)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)
        assert db.execute("SELECT outcome,fact_count FROM collection_history_index").fetchone() == ("RAW_ONLY", None)


def test_mr_atomic_terminal_is_visible_before_owner_readback(formal_mr_owner, monkeypatch):
    from netconsole.backend.v2_product_mr_mesh_dispatch import HostMrMeshDispatch

    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner

    def interrupt_owner_readback(_dispatch, _outcome):
        raise RuntimeError("interrupted before owner readback")

    monkeypatch.setattr(HostMrMeshDispatch, "verify_owner_completed", interrupt_owner_readback)
    with pytest.raises(RuntimeError, match="interrupted before owner readback"):
        bind().run()
    assert raw.read_bytes() == _RESPONSE and host.calls == 1
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (slot.task_id,)).fetchone() == ("COMPLETED",)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (2,)
        assert db.execute("SELECT outcome,fact_count FROM collection_history_index").fetchone() == ("OBSERVED", 2)


def test_formal_mr_owner_raw_only_preserves_failed_parse_and_rejects_changed_grant(formal_mr_owner):
    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    owner = bind()
    record["launch_id"] = "b"*32
    assert bind() is None
    with pytest.raises(PermissionError):
        owner.run()
    assert host.calls == 0
    record["launch_id"] = "a"*32
    host.response = f"<MR>{MR_MESH_COMMAND}\n% Unrecognized command\n<MR>\n".encode()
    result=owner.run()
    assert result["status"] == "raw_only" and result["count"] is None
    assert raw.read_bytes() == host.response and events == ["1.raw", "1.receipt"]
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=11").fetchone() == ("RAW_ONLY",)
    with closing(site._open("history")) as db:
        import json
        received_ns = json.loads(receipt.read_bytes())["received_ns"]
        assert db.execute("SELECT outcome,raw_locator,observed_at_ns FROM collection_history_index WHERE task_id=11").fetchone() == (
            "RAW_ONLY", "mr_mesh_link/session-12/1.raw", received_ns,
        )
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)


def test_formal_mr_stop_during_command_keeps_verified_raw_and_drains(formal_mr_owner):
    import json
    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    owner = bind()
    def stop_after_accepting_command(*args, **kwargs):
        owner.request_shutdown()
        assert not owner.shutdown_drained
        return _RESPONSE.decode()
    host.send_command_timing = stop_after_accepting_command
    assert owner.run()["status"] == "raw_only"
    assert raw.read_bytes() == _RESPONSE and events == ["1.raw", "1.receipt"]
    assert owner.shutdown_drained
    with closing(site._open("history")) as db:
        assert db.execute("SELECT outcome,observed_at_ns FROM collection_history_index WHERE task_id=11").fetchone() == (
            "RAW_ONLY", json.loads(receipt.read_bytes())["received_ns"],
        )
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)


def test_formal_product_provider_private_credential_calls_exact_mr_host(formal_mr_owner, monkeypatch):
    from io import StringIO
    from netconsole.backend import v2_product_host_approval as host_module
    from netconsole.backend import v2_product_mr_mesh_approval as owner_module
    from netconsole.backend.v2_persistent_catalog_child import _fit_ap_credential_command
    from netconsole.core.v2_collection_resources import ResourceSample
    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    previous=bind()
    pending=owner_module.PendingMrMeshCredential(previous._binding)
    for name in ("bind_product_syslog_history", "bind_product_heartbeat_factory",
                 "bind_product_heartbeat_history", "bind_product_history_index"):
        monkeypatch.setattr(host_module, name, lambda *_args: None)
    monkeypatch.setattr(host_module.ProductSyslogApprovalProvider, "bind", lambda *_args: None)
    def absent(*_args, **_kwargs):
        raise PermissionError("different independent grant unavailable")
    monkeypatch.setattr(host_module, "_hold_product_quick_ping_history_approval", absent)
    monkeypatch.setattr(host_module, "read_product_quick_ping_approval", absent)
    provider=host_module.ProductCollectorApprovalProvider(
        mr_mesh_credential_provider=pending, mr_mesh_budget=bind.budget,
        mr_mesh_sample=lambda: ResourceSample(bind.budget.disk_soft_bytes + 1),
    )
    approval, live=provider.bind(bind.selection, bind.receipt, "a"*32)
    owner=approval.mr_mesh_owner
    assert owner is not None and owner.live_static_enrollment == live
    assert approval.fit_ap_optical_owner is None and approval.ac_resource_owner is None
    scope=pending.scope
    wrong_id="b"*32
    request_id="c"*32
    with pytest.raises(PermissionError, match="private credential"):
        owner.run(dispatch_id=wrong_id)
    output=StringIO()
    command={"command":"provide-mr-mesh-link-credential","request_id":request_id,
             "scope":{**scope,"address_id":"999"},"port":22,"username":"fixture","password":"synthetic-secret"}
    assert _fit_ap_credential_command(command,pending=pending,owner=owner,selection=bind.selection,receipt=bind.receipt,
        launch_id="a"*32,running=lambda:True,output=output,operation="mr-mesh-link")
    assert command == {} and '"status":"failed"' in output.getvalue() and not pending.ready
    command={"command":"provide-mr-mesh-link-credential","request_id":request_id,
             "scope":scope,"port":22,"username":"fixture","password":"synthetic-secret"}
    assert _fit_ap_credential_command(command,pending=pending,owner=owner,selection=bind.selection,receipt=bind.receipt,
        launch_id="a"*32,running=lambda:True,output=output,operation="mr-mesh-link")
    assert command == {} and '"status":"accepted"' in output.getvalue() and pending.ready
    assert "synthetic-secret" not in output.getvalue()
    @contextmanager
    def native_open(actual, *, credential_provider, budget, sample, stop):
        assert actual == slot
        credential=credential_provider(actual)
        assert credential.slot == slot and credential.username == "fixture"
        yield host
        events.append("session-closed")
    monkeypatch.setattr(owner_module,"open_native_mr_mesh_ssh_session",native_open)
    assert owner.run(dispatch_id=request_id)["status"] == "observed"
    assert events == ["1.raw","1.receipt","session-closed"] and not pending.ready
    assert raw.read_bytes() == _RESPONSE
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=11").fetchone() == ("COMPLETED",)


def test_operator_preparation_allocates_task_and_empty_pair_only_after_confirmation(formal_mr_owner, monkeypatch, tmp_path):
    import json
    from netconsole.backend import v2_product_mr_mesh_prepare as prep
    site, slot, raw, receipt_file, events, record, host, bind = formal_mr_owner
    control_dir=tmp_path/"operator-control"
    control_dir.mkdir()
    control=SimpleNamespace(canonical_root=control_dir)
    root=SimpleNamespace(api=SimpleNamespace(
        snapshot_length=lambda path, limit: path.stat().st_size,
        read_snapshot=lambda path, size: path.read_bytes()[:size],
    ))
    control.api=root.api
    # Source and original grant fields came from the exact fixture Native approval.
    base={key:value for key,value in record.items() if key not in {
        "task_id","session_id","raw_directory_id","raw_file_id","receipt_file_id",
    }}
    rechecks=[]
    def recheck():
        rechecks.append(True)
        if (control_dir/prep.approval._FILENAME).exists():
            raise FileExistsError("fixed grant occupied")
    @contextmanager
    def scope(operator, target):
        assert target == slot.target
        view=_ReadOnlySite(site.directory,site.site_id,Event())
        try:
            recheck()
            yield control,root,view,site.directory/"raw",dict(base),set(),recheck
        finally:
            view.closed.set()
    def file_id(path):
        return sha256(str(path).encode()).hexdigest()[:32]
    def pin(_root,path,_stack,**kwargs):
        assert path.exists()
        return path,file_id(path)
    def create(_root,path,_stack,forbidden):
        with path.open("xb"):
            pass
        assert file_id(path) not in forbidden
        return path,file_id(path)
    monkeypatch.setattr(prep,"_scope",scope)
    monkeypatch.setattr(prep,"_pin_raw_object",pin)
    monkeypatch.setattr(prep,"_create_file",create)
    monkeypatch.setattr(prep,"_write_marker_handle",lambda handle,payload: handle.write_bytes(payload))
    review=[]
    with pytest.raises(PermissionError,match="explicit operator"):
        prep.confirm_fixed_product_mr_mesh(control_dir,slot.target,review=review.append,confirm=lambda:False)
    assert not (control_dir/prep.approval._FILENAME).exists()
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (1,)
    assert prep.confirm_fixed_product_mr_mesh(control_dir,slot.target,review=review.append,confirm=lambda:True) == "a"*32
    issued=json.loads((control_dir/prep.approval._FILENAME).read_bytes())
    assert issued["task_id"] != slot.task_id and issued["session_id"] != slot.session_id
    folder=site.directory/"raw"/"mr_mesh_link"/f"session-{issued['session_id']}"
    assert (folder/"1.raw").read_bytes() == (folder/"1.receipt").read_bytes() == b""
    assert file_id(folder) == issued["raw_directory_id"]
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (issued["task_id"],)).fetchone() == ("ADMITTED",)
        assert db.execute("SELECT operation,device_id,address_id,role FROM collection_admissions WHERE task_id=?", (issued["task_id"],)).fetchone() == (
            "MR_MESH_LINK",slot.target.device_id,slot.target.address_id,slot.target.role,
        )
    assert host.calls == 0
    with pytest.raises(FileExistsError, match="fixed grant occupied"):
        prep.confirm_fixed_product_mr_mesh(control_dir,slot.target,review=review.append,confirm=lambda:True)
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (2,)


def test_catalog_eighth_owner_presents_exact_task_and_pending_stop_then_raw_only(formal_mr_owner, monkeypatch):
    from threading import Thread
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as product
    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    owner=bind()
    @contextmanager
    def live_scope(enrollment, **kwargs):
        assert enrollment == owner.live_static_enrollment
        view=_ReadOnlySite(site.directory,site.site_id,Event())
        try:
            yield view
        finally:
            view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    entered,released=Event(),Event()
    def send(*args,**kwargs):
        entered.set()
        assert released.wait(2)
        return _RESPONSE.decode()
    host.send_command_timing=send
    launch="a"*32
    token="synthetic-mr-desktop-session-token"
    scope={"site_id":"8","launch_id":launch}
    headers={"x-netconsole-session":token}
    q={"site_id":"8","requested_launch_id":launch,"device_id":str(slot.target.device_id),"address_id":str(slot.target.address_id)}
    path="/api/v2/integer/unattended"
    with product.open_v2_persistent_catalog(
        slot.reservation.enrollment,session_token=token,launch_id=launch,
        live_static_enrollment=owner.live_static_enrollment,mr_mesh_owner=owner,
    ) as app:
        client=TestClient(app)
        status=client.get(path+"/status",params=scope,headers=headers).json()
        assert set(status["owners"]) == {"quick_ping","syslog","heartbeat","fit_ap_optical","switch_lldp",
            "switch_port_inventory","ac_fit_ap_resources","mr_mesh_link","ac_mesh_link","config_snapshot","device_diagnostic"}
        assert not status["owners"]["config_snapshot"]["configured"]
        assert status["owners"]["mr_mesh_link"] == {
            "configured":True,"state":"NOT_STARTED","drain":"NOT_PROBED",
        }
        snapshot=client.get(path+"/tasks",params=scope,headers=headers).json()
        assert snapshot["other_runs"] == [{
            "owner":"mr_mesh_link","identity_origin":"HOST_BOUND_SESSION","run_id":None,"session_id":12,
            "tasks_binding":"READ","tasks":[{"task_id":11,"session_id":12,"operation":"MR_MESH_LINK",
                "state":"ADMITTED","outcome":None,"fact_count":None}],
        }]
        results=[]
        worker=Thread(target=lambda:results.append(client.post(
            "/api/v2/integer/catalog/mr-mesh-link/collect",params=q,headers=headers,
        )))
        worker.start()
        try:
            assert entered.wait(2), results
            busy=client.get(path+"/status",params=scope,headers=headers).json()
            assert busy["owners"]["mr_mesh_link"]["state"] == "BUSY"
            pending=client.post(path+"/stop",params=scope,headers=headers)
            assert pending.status_code == 202
            assert pending.json()["state"] == "DRAIN_PENDING"
            assert pending.json()["owners"]["mr_mesh_link"]["drain"] == "UNCONFIRMED"
        finally:
            released.set()
            worker.join(4)
        assert not worker.is_alive() and len(results)==1
        assert results[0].status_code==200 and results[0].json()["status"]=="raw_only"
        drained=client.post(path+"/stop",params=scope,headers=headers)
        assert drained.status_code==200 and drained.json()["state"]=="DRAINED"
        assert drained.json()["owners"]["mr_mesh_link"]["drain"]=="DRAINED"
        tasks=client.get(path+"/tasks",params=scope,headers=headers).json()
        assert tasks["other_runs"][0]["tasks"][0]["state"]=="RAW_ONLY"
        assert raw.read_bytes()==_RESPONSE


def test_shutdown_before_mr_dispatch_cancels_prepared_admission_without_command(formal_mr_owner):
    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    owner=bind()
    assert owner.task_snapshot()["tasks"][0]["state"]=="ADMITTED"
    owner.request_shutdown()
    assert owner.shutdown_drained and owner.shutdown_drained
    task=owner.task_snapshot()["tasks"][0]
    assert task["state"]=="CANCELLED" and task["outcome"]=="CANCELLED"
    assert host.calls==0 and raw.read_bytes()==receipt.read_bytes()==b""


@pytest.mark.parametrize("fault", [None, "same_launch", "source", "started", "other_reason", "history"])
def test_online_mr_restart_confirms_exact_owner_cancelled_before_dispatch(formal_mr_owner, fault):
    from netconsole.backend.v2_product_runtime_mr_mesh_recovery import recover_prior_mr_mesh_pre_dispatch_tasks
    from netconsole.repositories.v2_online_mr_sessions import create_online_mr_session, read_online_mr_session
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task

    site, slot, raw, receipt, events, _, host, bind = formal_mr_owner
    launch_id = "a" * 32
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as view:
        session = create_online_mr_session(
            view, launch_id=launch_id, device_id=slot.target.device_id, address_id=slot.target.address_id,
            role=slot.target.role, address=slot.address, period_seconds=30,
        )
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("INSERT INTO mr_online_session_rounds(online_session_id,round_number,task_id,session_id) VALUES(?,1,?,?)",
                   (session.online_session_id, slot.task_id, slot.session_id))

    owner = bind()
    owner.request_shutdown()
    assert owner.shutdown_drained
    if fault == "started":
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE collection_admissions SET started_at_ns=admitted_at_ns WHERE task_id=?", (slot.task_id,))
    if fault == "other_reason":
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE collection_admissions SET error_code='InterruptedError' WHERE task_id=?", (slot.task_id,))
    if fault == "history":
        with closing(site._open("history", writable=True)) as db, db:
            db.execute("UPDATE collection_history_index SET address_id=999 WHERE task_id=?", (slot.task_id,))

    class Runtime:
        launch_id = "a" * 32 if fault == "same_launch" else "b" * 32

        @contextmanager
        def hold_site(self, *, exclusive=True):
            assert exclusive
            with mesh._reserve_persistent_v2_collector(
                slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
            ) as view:
                yield view, None, None

        @contextmanager
        def hold_local_source(self, _site):
            source = slot.target.source
            yield SimpleNamespace(source_id=source.source_id + (fault == "source"), generation_id=source.generation_id)

    runtime = Runtime()
    with runtime.hold_site() as (view, _, __):
        before_task = read_collection_task(view, slot.task_id)
        before_history = read_collection_history_task(view, slot.task_id)
    assert (before_task.state, before_history.outcome) == ("CANCELLED", "CANCELLED")
    assert recover_prior_mr_mesh_pre_dispatch_tasks(runtime) == (
        (1, 0) if fault is None else (0, int(fault == "history"))
    )
    with runtime.hold_site() as (view, _, __):
        saved, rounds, _ = read_online_mr_session(view, session.online_session_id)
        recovered, = rounds
        assert saved == session and recovered.confirmed is (fault is None)
        assert (recovered.task_id, recovered.session_id, recovered.outcome, recovered.raw_receipt_sha256) == (
            slot.task_id, slot.session_id, "CANCELLED", None,
        )
        assert read_collection_task(view, slot.task_id) == before_task
        assert read_collection_history_task(view, slot.task_id) == before_history
    if fault is None:
        assert recover_prior_mr_mesh_pre_dispatch_tasks(runtime) == (0, 0)
    assert host.calls == 0 and events == [] and raw.read_bytes() == receipt.read_bytes() == b""


def test_mr_queued_scheduler_visible_with_prepared_task_and_stop_cancels_without_capture(formal_mr_owner, monkeypatch):
    from threading import Thread
    from time import monotonic, sleep
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
    from netconsole.core.v2_collection_scheduler import ScheduleAdmission
    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    owner=bind()
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event())
        try:
            yield view
        finally:
            view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    schedulers=[]
    @contextmanager
    def shared_scheduler(**kwargs):
        with open_catalog_collection_scheduler(**kwargs) as scheduler:
            schedulers.append(scheduler)
            yield scheduler
    monkeypatch.setattr(product,"open_catalog_collection_scheduler",shared_scheduler)
    launch="a"*32
    token="synthetic-mr-desktop-session-token"
    scope={"site_id":"8","launch_id":launch}
    headers={"x-netconsole-session":token}
    q={"site_id":"8","requested_launch_id":launch,"device_id":str(slot.target.device_id),"address_id":str(slot.target.address_id)}
    path="/api/v2/integer/unattended"
    entered,released=Event(),Event()
    def occupying_job(stop):
        entered.set()
        assert released.wait(3)
        return {"status":"fixture"}
    with product.open_v2_persistent_catalog(
        slot.reservation.enrollment,session_token=token,launch_id=launch,
        live_static_enrollment=owner.live_static_enrollment,mr_mesh_owner=owner,
    ) as app:
        client=TestClient(app)
        admission, _future=schedulers[0].submit("isolated-other-job","isolated-device",occupying_job,estimated_raw_bytes=1)
        assert admission==ScheduleAdmission.ACCEPTED and entered.wait(2)
        results=[]
        worker=Thread(target=lambda:results.append(client.post(
            "/api/v2/integer/catalog/mr-mesh-link/collect",params=q,headers=headers,
        )))
        worker.start()
        try:
            until=monotonic()+1.5
            while monotonic()<until:
                queued=client.get(path+"/tasks",params=scope,headers=headers).json()
                if queued["owners"]["mr_mesh_link"]["state"]=="QUEUED":
                    break
                sleep(.015)
            assert queued["owners"]["mr_mesh_link"]["state"]=="QUEUED"
            assert queued["other_runs"][0]["tasks"][0]["state"]=="ADMITTED"
            pending=client.post(path+"/stop",params=scope,headers=headers)
            assert pending.status_code==202
        finally:
            released.set()
            worker.join(4)
        assert not worker.is_alive() and results[0].status_code==503
        until=monotonic()+2
        while monotonic()<until:
            drain=client.post(path+"/stop",params=scope,headers=headers)
            if drain.status_code==200:
                break
            sleep(.015)
        assert drain.status_code==200
        final=client.get(path+"/tasks",params=scope,headers=headers).json()
        assert final["other_runs"][0]["tasks"][0]["state"]=="CANCELLED"
        assert final["owners"]["mr_mesh_link"]["drain"]=="DRAINED"
        assert host.calls==0 and raw.read_bytes()==receipt.read_bytes()==b""


def test_raw_only_exact_index_recovery_promotes_without_recapture_and_is_idempotent(formal_mr_owner, monkeypatch):
    import json
    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    owner=bind()
    def stop_after_command(*args,**kwargs):
        owner.request_shutdown()
        return _RESPONSE.decode()
    host.send_command_timing=stop_after_command
    result=owner.run()
    assert result["status"]=="raw_only"
    projection=mesh.ApprovedMrMeshProjection(slot, result["raw_receipt_sha256"], json.loads(receipt.read_bytes())["received_ns"])
    before=(raw.read_bytes(),receipt.read_bytes())
    assert mesh.preview_mr_mesh_raw_only(projection)==("RAW_ONLY",2)
    # Changing only the indexed proof cannot authorize publishing observations.
    with closing(site._open("history",writable=True)) as db,db:
        db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=11",("f"*64,))
    with pytest.raises(PermissionError,match="exact Raw History index"):
        mesh.promote_mr_mesh_raw_only(projection)
    with closing(site._open("history",writable=True)) as db,db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone()==(0,)
        db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=11",(projection.receipt_sha256,))
    from netconsole.repositories import v2_persistent_mr_mesh_link as repository
    commit = repository._commit_collection_finish

    def fail_promotion_after_writes(db, *args, **kwargs):
        commit(db, *args, **kwargs)
        assert db.execute("SELECT count(*) FROM history_db.mr_mesh_link_observations").fetchone() == (2,)
        raise RuntimeError("interrupted recovery before terminal commit")

    with monkeypatch.context() as fault:
        fault.setattr(repository, "_commit_collection_finish", fail_promotion_after_writes)
        with pytest.raises(RuntimeError, match="interrupted recovery before terminal commit"):
            mesh.promote_mr_mesh_raw_only(projection)
    assert mesh.preview_mr_mesh_raw_only(projection) == ("RAW_ONLY", 2)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)

    assert mesh.promote_mr_mesh_raw_only(projection)==2
    assert mesh.promote_mr_mesh_raw_only(projection)==2
    assert mesh.preview_mr_mesh_raw_only(projection)==("COMPLETED",2)
    assert (raw.read_bytes(),receipt.read_bytes())==before and events==["1.raw","1.receipt"]
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=11").fetchone()==("COMPLETED",)
    with closing(site._open("history")) as db:
        assert db.execute("SELECT outcome,fact_count FROM collection_history_index WHERE task_id=11").fetchone()==("OBSERVED",2)
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone()==(2,)
    from netconsole.repositories.v2_persistent_mr_mesh_link import read_native_mr_mesh_current
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as current_site:
        current = read_native_mr_mesh_current(
            current_site, device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
        )
    assert current is not None and current["task_id"] == slot.task_id


@pytest.mark.parametrize(("recover", "offset", "expected"), [
    (True, -1, "history_only"),
    (True, 0, "conflict"),
    (True, 1, "current"),
    (False, -1, "conflict"),
])
def test_mr_mesh_recovery_compares_exact_current_without_relaxing_live_dispatch(native_mr, recover, offset, expected):
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, read_collection_raw_evidence, read_collection_task,
    )
    from netconsole.repositories.v2_persistent_mr_mesh_link import (
        read_native_mr_mesh_current, start_mr_mesh_dispatch,
    )

    site, slot, raw, _, events, confirm = native_mr
    stamp = 1797897600123456789
    baseline = confirm(received_ns=stamp)
    assert mesh.project_mr_mesh(baseline) == 2
    scope = dict(device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
                 source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id)
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as view, mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        baseline_current = read_native_mr_mesh_current(view, **scope)
        assert baseline_current["task_id"] == slot.task_id
        admission = admit_collection_task(
            view, operation=slot.operation, session_id=None, admitted_at_ns=stamp - 2, **scope,
        )
        start_mr_mesh_dispatch(view, admission)
        folder = raw.parent.with_name(f"session-{admission.session_id}")
        folder.mkdir()
        candidate_raw, candidate_receipt = folder / "1.raw", folder / "1.receipt"
        candidate_raw.touch()
        candidate_receipt.touch()
        candidate_slot = replace(
            slot, task_id=admission.task_id, session_id=admission.session_id,
            directory_id=mesh._pin_raw_object(root, folder, None, directory=True)[1],
            raw_file_id=mesh._pin_raw_object(root, candidate_raw, None)[1],
            receipt_file_id=mesh._pin_raw_object(root, candidate_receipt, None)[1],
        )
        payload = _RESPONSE.replace(b"51   74ad", b"48   74ad")
        candidate = replace(confirm(payload, approved_slot=candidate_slot, received_ns=stamp + offset),
                            received_ns=stamp + offset)
        receipt_bytes = candidate_receipt.read_bytes()
        if recover:
            mesh.retry_closed_mr_mesh_index(candidate, operation=slot.operation, error_code="PUBLISH_UNCONFIRMED")
            assert mesh.preview_mr_mesh_raw_only(candidate) == ("RAW_ONLY", 2)
            with pytest.raises(PermissionError, match="scope changed"):
                mesh.promote_mr_mesh_raw_only(replace(candidate, slot=replace(candidate_slot, task_id=slot.task_id)))

        publish = mesh.promote_mr_mesh_raw_only if recover else mesh.project_mr_mesh
        if expected == "conflict":
            with pytest.raises(ValueError, match="stale or conflicts at the same receipt time"):
                publish(candidate)
            assert read_collection_task(view, admission.task_id).state == ("RAW_ONLY" if recover else "RUNNING")
            with closing(site._open("history")) as db:
                assert db.execute("SELECT 1 FROM mr_mesh_link_observations WHERE session_id=?",
                                  (admission.session_id,)).fetchone() is None
        else:
            assert publish(candidate) == publish(candidate) == 2
            task = read_collection_task(view, admission.task_id)
            assert (task.state, task.outcome, task.fact_count) == ("COMPLETED", "OBSERVED", 2)
            indexed, replayed_raw, replayed_receipt = read_collection_raw_evidence(view, admission.task_id)
            assert (indexed.session_id, indexed.observed_at_ns, indexed.raw_receipt_sha256) == (
                admission.session_id, stamp + offset, candidate.receipt_sha256,
            )
            assert (replayed_raw, replayed_receipt) == (payload, receipt_bytes)
            facts = mesh.read_mr_mesh(candidate)
            assert tuple(row[8:16] for row in facts) == parse_native_mr_mesh_rows(payload)

        current = read_native_mr_mesh_current(view, **scope)
        if expected == "current":
            assert (current["task_id"], current["received_ns"], current["receipt_sha256"]) == (
                admission.task_id, stamp + offset, candidate.receipt_sha256,
            )
        else:
            assert current == baseline_current
        assert (candidate_raw.read_bytes(), candidate_receipt.read_bytes()) == (payload, receipt_bytes)
        assert events == ["1.raw", "1.receipt", "1.raw", "1.receipt"]


def test_local_recovery_requires_exact_original_positive_close_and_confirmation(formal_mr_owner, monkeypatch):
    from netconsole.backend import v2_product_mr_mesh_prepare as prep

    site, slot, raw, receipt_file, events, record, host, bind = formal_mr_owner
    owner=bind()
    def stop_after_command(*args,**kwargs):
        owner.request_shutdown()
        return _RESPONSE.decode()
    host.send_command_timing=stop_after_command
    assert owner.run()["status"]=="raw_only"
    selection, receipt = bind.selection, bind.receipt
    ticket={"launch_id":"a"*32,"static_snapshot_sha256":receipt.static_snapshot_sha256}
    control=SimpleNamespace(api=SimpleNamespace(
        snapshot_length=lambda path, limit: path.stat().st_size,
        read_snapshot=lambda path, size: path.read_bytes()[:size],
    ))
    @contextmanager
    def primary(operator):
        yield selection,receipt,control,{"9"*32},lambda: None
    @contextmanager
    def hold(selection_arg,receipt_arg,**kwargs):
        assert selection_arg is selection and receipt_arg is receipt
        assert kwargs["filename"]==prep.launch._FILENAME
        yield ticket,control
    def pin(_root,path,_stack,**kwargs):
        if not path.exists():
            raise FileNotFoundError(path)
        return path,sha256(str(path).encode()).hexdigest()[:32]
    monkeypatch.setattr(prep,"_primary_control",primary)
    monkeypatch.setattr(prep,"_hold_product_grant",hold)
    monkeypatch.setattr(prep,"_pin_raw_object",pin)
    operator=selection.location.directory
    consumed=prep.launch._consumed_bytes(receipt,ticket["launch_id"],ticket)
    closed=prep.launch._closed_bytes(receipt,ticket["launch_id"],ticket,consumed)
    (operator/f"product-native-launch-{ticket['launch_id']}-consumed.proof").write_bytes(consumed)
    close_path=operator/f"product-native-launch-{ticket['launch_id']}-closed.proof"
    reports=[]
    with pytest.raises(FileNotFoundError):
        prep.recover_fixed_product_mr_mesh(operator,review=reports.append)
    close_path.write_bytes(closed+b" ")
    with pytest.raises(PermissionError,match="positive launch closure"):
        prep.recover_fixed_product_mr_mesh(operator,review=reports.append)
    close_path.write_bytes(closed)
    assert prep.recover_fixed_product_mr_mesh(operator,review=reports.append)==("RAW_ONLY",2)
    with pytest.raises(PermissionError,match="explicit MR"):
        prep.recover_fixed_product_mr_mesh(operator,review=reports.append,confirm=lambda:False)
    def tampered():
        close_path.write_bytes(b"changed")
        return True
    with pytest.raises(PermissionError,match="positive launch closure"):
        prep.recover_fixed_product_mr_mesh(operator,review=reports.append,confirm=tampered)
    close_path.write_bytes(closed)
    assert prep.recover_fixed_product_mr_mesh(operator,review=reports.append,confirm=lambda:True)==("COMPLETED",2)
    assert prep.recover_fixed_product_mr_mesh(operator,review=reports.append,confirm=lambda:True)==("COMPLETED",2)
    assert events==["1.raw","1.receipt"] and raw.read_bytes()==_RESPONSE


@pytest.mark.parametrize("response_payload,outcome,count", [
    (_RESPONSE, "OBSERVED", 2),
    (f"<MR>{MR_MESH_COMMAND}\n% Unrecognized command\n<MR>\n".encode(), "RAW_ONLY", None),
])
def test_live_static_catalog_mr_exact_owner_readback_is_not_broad_history_grant(
    formal_mr_owner, monkeypatch, response_payload, outcome, count,
):
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend import v2_product_mr_mesh_approval as owner_module

    site, slot, raw, receipt, events, record, host, bind = formal_mr_owner
    owner = bind()
    host.response = response_payload
    launch = "a"*32
    token = "synthetic-mr-desktop-session-token"
    scope = {"site_id": "8", "requested_launch_id": launch}
    target = scope | {"device_id": str(slot.target.device_id), "address_id": str(slot.target.address_id)}
    headers = {"x-netconsole-session": token}
    history_query = target | {"operation": "MR_MESH_LINK"}

    @contextmanager
    def live_scope(enrollment, **_kwargs):
        assert enrollment == owner.live_static_enrollment
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    with product.open_v2_persistent_catalog(
        slot.reservation.enrollment, session_token=token, launch_id=launch,
        live_static_enrollment=owner.live_static_enrollment, mr_mesh_owner=owner,
    ) as app, TestClient(app) as client:
        history_url = "/api/v2/integer/collection-history"
        task_url = f"/api/v2/integer/collection-tasks/{slot.task_id}"
        raw_url = f"{history_url}/{slot.task_id}/raw"
        collect = "/api/v2/integer/catalog/mr-mesh-link/collect"
        assert client.get(history_url, params=history_query, headers=headers).json()["items"] == []
        # A pre-provisioned task ID alone is not a completed owner's Raw grant.
        assert client.get(task_url, params=scope, headers=headers).status_code == 403
        assert client.get(raw_url, params=scope, headers=headers).status_code == 403

        collected = client.post(collect, params=target, headers=headers)
        assert collected.status_code == 200, collected.text
        assert collected.json()["status"] == outcome.lower()
        assert collected.json()["count"] == count

        task = client.get(task_url, params=scope, headers=headers)
        assert task.status_code == 200, task.text
        expected_state = "COMPLETED" if outcome == "OBSERVED" else "RAW_ONLY"
        assert task.json()["state"] == expected_state and task.json()["fact_count"] == count
        history = client.get(history_url, params=history_query, headers=headers)
        assert history.status_code == 200, history.text
        items = history.json()["items"]
        assert len(items) == 1 and items[0]["outcome"] == outcome and items[0]["fact_count"] == count
        assert items[0]["role"] == "BACKUP" and int(items[0]["task_id"]) == slot.task_id
        result = client.get(raw_url, params=scope, headers=headers)
        assert result.status_code == 200 and result.content == response_payload
        assert result.headers["Cache-Control"] == "no-store"
        assert client.get(raw_url, params=scope).status_code == 401
        assert client.get(history_url, params=history_query | {"operation": "AC_MESH_LINK"},
                          headers=headers).status_code == 403
        assert client.get(history_url, params=history_query | {"address_id": "999"},
                          headers=headers).status_code == 403
        assert client.get(f"{history_url}/{slot.task_id + 1}/raw", params=scope, headers=headers).status_code == 403
        assert client.get(history_url, params=history_query | {
            "after_observed_at_ns": str(int(items[0]["observed_at_ns"]) + 1),
        }, headers=headers).json()["items"] == []

        # The same current task ID, bytes and launch cannot substitute for
        # an independently replaced native History file identity.
        original_pin = owner_module.pin_persistent_windows_root

        @contextmanager
        def changed_index(actual):
            with original_pin(actual) as root:
                original_open = root.api.open_checked
                def changed(candidate, *args, **kwargs):
                    handle, identity = original_open(candidate, *args, **kwargs)
                    if candidate.name == "history.sqlite3":
                        identity = SimpleNamespace(volume=identity.volume, file_id=b"z"*16)
                    return handle, identity
                root.api.open_checked = changed
                try:
                    yield root
                finally:
                    root.api.open_checked = original_open

        with monkeypatch.context() as changed:
            changed.setattr(owner_module, "pin_persistent_windows_root", changed_index)
            assert client.get(raw_url, params=scope, headers=headers).status_code == 403
            assert client.get(task_url, params=scope, headers=headers).status_code == 403

        original = raw.read_bytes()
        try:
            raw.write_bytes(b"tampered fixture")
            assert client.get(raw_url, params=scope, headers=headers).status_code == 503
            assert client.get(task_url, params=scope, headers=headers).status_code == 503
        finally:
            raw.write_bytes(original)
        # Independent control may revoke a previously used grant; no readback
        # remains authorized until a new explicit authority is established.
        record["launch_id"] = "b"*32
        try:
            assert client.get(raw_url, params=scope, headers=headers).status_code == 403
        finally:
            record["launch_id"] = launch

        stop = client.post("/api/v2/integer/unattended/stop",
                           params={"site_id": "8", "launch_id": launch}, headers=headers)
        assert stop.status_code == 200 and stop.json()["state"] == "DRAINED"
        # Stop closes collection admission, not the active, still-approved
        # completed result. No new command can be sent.
        assert client.get(raw_url, params=scope, headers=headers).content == response_payload
        assert client.post(collect, params=target, headers=headers).status_code != 200
        assert host.calls == 1


@pytest.mark.parametrize(
    ("native_mr", "terminal_fault"),
    [(op, fault) for op in ("MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY")
     for fault in (None, "busy_after_close", "partial_raw_then_busy", "deferred_then_busy",
                   "unconfirmed_close", "unconfirmed_close_busy")]
    + [("MR_RADIO_STATISTICS", fault) for fault in (None, "radio_mismatch", "partial_raw_then_busy", "unconfirmed_close")],
    indirect=["native_mr"],
)
def test_runtime_mr_mesh_ordinary_target_own_task_and_raw_no_external_grant(native_mr, monkeypatch, terminal_fault):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_product_runtime_admission as runtime
    from netconsole.backend import v2_product_mr_mesh_approval as approvals
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.backend.v2_persistent_mr_mesh_link import install_persistent_mr_mesh_collect_route
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.core.v2_collection_scheduler import CollectionScheduler
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
    from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation

    site,old_slot,old_raw,old_receipt,events,_=native_mr
    switch=old_slot.operation=="MR_MESH_SWITCH_HISTORY"
    channel_busy = old_slot.operation == "MR_CHANNEL_BUSY"
    radio_statistics = old_slot.operation == "MR_RADIO_STATISTICS"
    radio_mismatch = terminal_fault == "radio_mismatch"
    if radio_mismatch:
        terminal_fault = None
    command=mesh.mr_command_contract(old_slot.operation, old_slot.radio)[2]
    payload=(f"<MR>{command}\n Peer Name Peer MAC Reason In/Out RSSI Switched At ActiveTime\n"
             " bc5a-3457-cde0 bc5a-3457-cdef(A) N/A 54/0 01-01 00:00:01 01h 07m 41s\n"
             " 0000-0000-0000(A) Link establish 0/0 12-31 23:59:59 00h 00m 07s\n<MR>\n").encode() if switch else _RESPONSE
    route="mr-mesh-switch-history" if switch else "mr-mesh-link"
    header="x-netconsole-mr-switch-history-request" if switch else "x-netconsole-mr-mesh-request"
    history_url="/api/v2/integer/history-index/"+("mr-mesh-switch-history" if switch else "mr-mesh")
    if channel_busy:
        payload = _CHANNEL_BUSY_RESPONSE
        route = "mr-channel-busy"
        header = "x-netconsole-mr-channel-busy-request"
        history_url = "/api/v2/integer/history-index/mr-channel-busy"
    if radio_statistics:
        from netconsole.repositories.v2_persistent_collector_source import _validate
        with closing(site._open("history")) as db:
            _validate(db, site.site_id, "history")
        route = "mr-radio-statistics"
        header = "x-netconsole-mr-radio-statistics-request"
        history_url = "/api/v2/integer/history-index/mr-radio-statistics"
        body_radio = 2 if radio_mismatch else 3
        payload = (f"<MR>{command}\n[Radio Statistics]\nRadio ID: {body_radio}\n\n"
                   "TxFrameAllCnt: 9223372036854775807\nRxFrameAllBytes: 901\n<MR>\n").encode()
    if terminal_fault == "partial_raw_then_busy":
        assert payload.endswith(b"<MR>\n")
        payload = payload.removesuffix(b"<MR>\n")
    lock_history_after_close = terminal_fault in {"busy_after_close", "partial_raw_then_busy", "deferred_then_busy"}

    enrollment=old_slot.reservation.enrollment
    receipt=ApprovedCatalogReceipt(enrollment.root,enrollment.approved_root_volume_id,enrollment.approved_root_file_id,
        site.site_id,_SCHEMA_VERSION,enrollment.approved_snapshot_sha256,enrollment.approved_ready_marker_sha256)
    selection=ApprovedCatalogSelection(TrustedCatalogReceiptLocation(Path.cwd()/"NetConsole-V2-Operator"/"mr-runtime-control-profile","a"*16,"9"*32),site.site_id)
    @contextmanager
    def reserve(approved,*,approved_static_file_id,approved_tasks_file_id,native_static_write=False):
        assert approved.enrollment==enrollment and approved_static_file_id==old_slot.static_file_id
        assert approved_tasks_file_id==old_slot.tasks_file_id
        view=_ReadOnlySite(site.directory,site.site_id,Event(),_transaction_gate=approved.runtime_guard.transaction_gate if approved.runtime_guard else None)
        try: yield view
        finally: view.closed.set()
    guard=site.directory/runtime._GUARD
    if not guard.exists(): guard.touch()
    monkeypatch.setattr(runtime,"read_approved_catalog_receipt",lambda *args,**kwargs:receipt)
    monkeypatch.setattr(runtime,"pin_persistent_windows_root",mesh.pin_persistent_windows_root)
    monkeypatch.setattr(runtime,"_reserve_persistent_v2_collector",reserve)
    monkeypatch.setattr(runtime,"_write_marker_handle",lambda handle,payload:handle.write_bytes(payload))
    # A distinct local source with a protected profile, not the peer source
    # already used by the fixture's old fixed task. The target binding is
    # deliberately absent until the normal runtime admission creates it.
    local_name="local-collector:fixture"
    local_source=site.register_source(local_name)
    local_generation=site.enroll_source_generation(local_source)
    @contextmanager
    def local_profile(_runtime):
        yield None,None,runtime.LocalSourceIdentity(local_source,local_generation,local_name,
            old_slot.target.ac_id if hasattr(old_slot.target,"ac_id") else old_slot.target.device_id,
            old_slot.target.address_id,1,"COMMITTED"),"c"*32
    monkeypatch.setattr(runtime,"hold_profile",local_profile)

    for module in (mesh, approvals, dispatch):
        monkeypatch.setattr(module,"_reserve_persistent_v2_collector",reserve)
    monkeypatch.setattr(approvals,"pin_persistent_windows_root",mesh.pin_persistent_windows_root)
    monkeypatch.setattr(dispatch,"pin_persistent_windows_root",mesh.pin_persistent_windows_root)
    def flush(path,payload):
        events.append(path.name)
        with path.open("rb+") as stream:
            stream.write(payload);stream.flush();os.fsync(stream.fileno())
    monkeypatch.setattr(dispatch,"_publish_approved_empty_pair",lambda root,folder,**kwargs:
        _publish_approved_empty_pair(root,folder,write_and_flush=flush,**kwargs))
    @contextmanager
    def denied(*args,**kwargs):
        pytest.fail("ordinary runtime must not open a fixed MR grant")
        yield
    monkeypatch.setattr(approvals,"_hold_mr_grant",denied)
    class Host:
        host=old_slot.address
        calls=0
        def send_command_timing(self,actual,**kwargs):
            assert actual == mesh.mr_command_contract(old_slot.operation, old_slot.radio)[2]
            self.calls+=1
            return payload.decode()
    host=Host()
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    history_lock = None
    positive_exit = Event()
    cycle_close_pending = False
    analysis_deferred = False
    @contextmanager
    def open_session(slot,*,credential_provider,budget,sample,stop):
        nonlocal history_lock, analysis_deferred
        assert credential_provider(slot).slot==slot
        host.stop = stop
        yield host
        if terminal_fault == "unconfirmed_close_busy" or ((channel_busy or radio_statistics) and cycle_close_pending):
            history_lock = connect(site.directory / "history.sqlite3", isolation_level=None, check_same_thread=False)
            history_lock.execute("BEGIN IMMEDIATE")
        if terminal_fault in {"unconfirmed_close", "unconfirmed_close_busy"} or cycle_close_pending:
            raise HostFitApSshCloseUnconfirmed("fixture has no positive exit yet", positive_exit.is_set)
        if lock_history_after_close:
            history_lock = connect(site.directory / "history.sqlite3", isolation_level=None, check_same_thread=False)
            history_lock.execute("BEGIN IMMEDIATE")
            analysis_deferred = terminal_fault == "deferred_then_busy"
    monkeypatch.setattr(approvals,"open_native_mr_mesh_ssh_session",open_session)
    launch='c'*32; dispatch_id='d'*32
    admission=runtime.ProductRuntimeAdmission(selection,receipt,launch)
    budget=ResourceBudget()
    def sample():
        return ResourceSample(budget.disk_soft_bytes if analysis_deferred else budget.disk_soft_bytes + 1)
    owner=ProductRuntimeMeshCoordinator(admission,old_slot.operation,budget=budget,sample=sample)
    scope=owner.prepare(old_slot.target.device_id,old_slot.target.address_id,dispatch_id,radio=old_slot.radio)
    assert scope["role"]=="BACKUP" and host.calls==0
    owner.provide(dispatch_id,scope,22,"fixture","secret")
    app=FastAPI()
    @app.middleware("http")
    async def desktop(request,call_next):
        request.state.desktop_session_authenticated=True
        return await call_next(request)
    view=_ReadOnlySite(site.directory,site.site_id,Event());scheduler=CollectionScheduler()
    if switch:
        from netconsole.backend.v2_persistent_mr_mesh_link import install_persistent_mr_switch_history_collect_route
        install_persistent_mr_switch_history_collect_route(app,view,launch,scheduler=scheduler,runtime_owner=owner)
    elif channel_busy:
        from netconsole.backend.v2_persistent_mr_mesh_link import install_persistent_mr_channel_busy_collect_route
        from netconsole.backend import v2_product_mesh_cycle as cycles
        install_persistent_mr_channel_busy_collect_route(app, view, launch, scheduler=scheduler, runtime_owner=owner)
        cycles.install_runtime_mesh_cycles(app, view, launch, scheduler=scheduler, mr=None, ac=None, channel_busy=owner)
    elif radio_statistics:
        from netconsole.backend.v2_persistent_mr_mesh_link import install_persistent_mr_radio_statistics_collect_route
        from netconsole.backend import v2_product_mesh_cycle as cycles
        install_persistent_mr_radio_statistics_collect_route(app, view, launch, scheduler=scheduler, runtime_owner=owner)
        cycles.install_runtime_mesh_cycles(app, view, launch, scheduler=scheduler, mr=None, ac=None, radio_statistics=owner)
    else:
        install_persistent_mr_mesh_collect_route(app,view,launch,scheduler=scheduler,runtime_owner=owner)
        from netconsole.backend import v2_product_mesh_cycle as cycles
        cycles.install_runtime_mesh_cycles(app,view,launch,scheduler=scheduler,mr=owner,ac=None)
    from netconsole.backend.v2_product_runtime_mr_history import install_runtime_mr_history
    install_runtime_mr_history(app,admission,lease_active=view.active)
    try:
        params={"site_id":"8","requested_launch_id":launch,"device_id":scope["device_id"],"address_id":scope["address_id"]}
        if channel_busy or radio_statistics:
            params["radio"] = str(old_slot.radio)
            assert owner.task_snapshot()["tasks"][0]["operation"] == old_slot.operation
            with TestClient(app) as client:
                for suffix in ("collect", "collect/recover"):
                    rejected = client.post(f"/api/v2/integer/catalog/{route}/{suffix}",
                                           params=params | {"radio": "1"}, headers={header: dispatch_id})
                    assert rejected.status_code == 403, rejected.text
            assert host.calls == 0
            assert owner.task_snapshot()["tasks"][0]["state"] == "ADMITTED"
        result=TestClient(app).post(f"/api/v2/integer/catalog/{route}/collect",params=params,
            headers={header:dispatch_id})
        if terminal_fault:
            assert result.status_code == 503
            assert host.calls == 1 and events == ["1.raw", "1.receipt"]
            recovery = f"/api/v2/integer/catalog/{route}/collect/recover"
            headers = {header: dispatch_id}
            fixed = owner.parked_dispatch(int(scope["device_id"]), int(scope["address_id"]), dispatch_id)
            assert fixed is not None and fixed._parked_guard is not None
            task_id = fixed.last_task_id
            slot = fixed._runtime_binding.slot
            retained = site.directory / "raw" / f"{slot.operation.lower()}/session-{slot.session_id}/1.raw"
            assert retained.read_bytes() == payload
            assert TestClient(app).post(recovery, params=params, headers=headers).json()["status"] == "unconfirmed"
            assert TestClient(app).post(recovery, params=params, headers={**headers,
                header: "0" * 32}).status_code == 403
            if lock_history_after_close:
                with closing(site._open("tasks")) as db:
                    assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("RUNNING",)
                history_lock.close()
                history_lock = None
                retained.write_bytes(payload + b" ")
                try:
                    assert TestClient(app).post(recovery, params=params, headers=headers).json()["status"] == "unconfirmed"
                    assert fixed._parked_guard is not None
                finally:
                    retained.write_bytes(payload)
                receipt_path = retained.with_suffix(".receipt")
                original_receipt = receipt_path.read_bytes()
                receipt_path.write_bytes(original_receipt + b" ")
                try:
                    assert TestClient(app).post(recovery, params=params, headers=headers).json()["status"] == "unconfirmed"
                    assert fixed._parked_guard is not None
                finally:
                    receipt_path.write_bytes(original_receipt)
                expected = "RAW_ONLY"
            else:
                assert fixed._parked_guard is not None
                if terminal_fault == "unconfirmed_close_busy":
                    with closing(site._open("tasks")) as db:
                        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone() == ("RUNNING",)
                    history_lock.close()
                    history_lock = None
                    assert TestClient(app).post(recovery, params=params, headers=headers).json()["status"] == "unconfirmed"
                    assert fixed._parked_guard is not None
                    retained.write_bytes(payload + b" ")
                    positive_exit.set()
                    try:
                        assert TestClient(app).post(recovery, params=params, headers=headers).json()["status"] == "unconfirmed"
                        assert fixed._parked_guard is not None
                    finally:
                        retained.write_bytes(payload)
                positive_exit.set()
                expected = "FAILED"
            assert TestClient(app).post(recovery, params=params, headers=headers).json()["status"] == "drained"
            assert TestClient(app).post(recovery, params=params, headers=headers).json()["status"] == "drained"
            assert fixed._parked_guard is None and host.calls == 1
            with closing(site._open("history")) as db:
                table = ("mr_channel_busy_facts" if channel_busy else
                         "mr_radio_statistics_facts" if radio_statistics else
                         "mr_mesh_switch_history_facts" if switch else "mr_mesh_link_observations")
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
            saved = fixed.read_collection_evidence(task_id)
            assert saved.task.state == saved.item.outcome == expected and saved.payload == payload
            assert saved.item.task_id == slot.task_id and saved.item.session_id == slot.session_id
            assert retained.with_suffix(".receipt").read_bytes() == mesh.canonical_mr_mesh_receipt(
                slot, payload, saved.item.observed_at_ns,
            )
            if expected == "FAILED" and (switch or channel_busy or radio_statistics):
                from netconsole.backend.v2_product_tasks_history import (
                    install_closed_task_summaries, install_persisted_task_history,
                )

                cold_launch = "e" * 32
                cold_runtime = runtime.ProductRuntimeAdmission(selection, receipt, cold_launch)
                cold = FastAPI()
                cold.middleware("http")(desktop)
                install_persisted_task_history(cold, view, cold_launch, cold_runtime)
                closed = FastAPI()
                closed.middleware("http")(desktop)
                install_closed_task_summaries(closed, view, cold_launch)
                raw_url = f"/api/v2/integer/tasks/history/{task_id}/raw"
                raw_query = {
                    "site_id": str(site.site_id), "requested_launch_id": cold_launch,
                    "session_id": str(slot.session_id), "receipt_sha256": saved.item.raw_receipt_sha256,
                }
                history_url = "/api/v2/integer/tasks/history"
                failed_query = {
                    "site_id": str(site.site_id), "requested_launch_id": cold_launch,
                    "operation": slot.operation, "state": "FAILED",
                    "device_id": str(slot.target.device_id), "address_id": str(slot.target.address_id),
                    "role": "BACKUP",
                }
                with TestClient(cold) as client, TestClient(closed) as closed_client:
                    page = client.get(history_url, params=failed_query)
                    assert page.status_code == 200, page.text
                    row, = page.json()["items"]
                    assert (row["task_id"], row["session_id"], row["outcome"], row["fact_count"],
                            row["raw_receipt_sha256"]) == (
                        task_id, slot.session_id, "FAILED", None, saved.item.raw_receipt_sha256,
                    )
                    for wrong_target in ({"role": "PRIMARY"}, {"address_id": str(slot.target.address_id + 1)}):
                        result = client.get(history_url, params=failed_query | wrong_target)
                        assert result.status_code == 200 and result.json()["items"] == [], result.text
                    exact = client.get(raw_url, params=raw_query)
                    assert exact.status_code == 200 and exact.content == payload, exact.text
                    assert exact.headers["X-NetConsole-Raw-Receipt-SHA256"] == saved.item.raw_receipt_sha256
                    closed_exact = closed_client.get(raw_url, params=raw_query)
                    assert closed_exact.status_code == 200 and closed_exact.content == payload, closed_exact.text
                    assert client.get(raw_url, params=raw_query | {"session_id": str(old_slot.session_id)}).status_code == 409
                    assert client.get(raw_url, params=raw_query | {"receipt_sha256": "0" * 64}).status_code == 409
                    for evidence_path in (retained, retained.with_suffix(".receipt")):
                        original = evidence_path.read_bytes()
                        try:
                            with evidence_path.open("ab") as stream:
                                stream.write(b" ")
                            assert client.get(raw_url, params=raw_query).status_code == 409
                        finally:
                            evidence_path.write_bytes(original)
                    with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
                        (confirmed_error,) = db.execute(
                            "SELECT error_code FROM collection_admissions WHERE task_id=?", (task_id,),
                        ).fetchone()
                        db.execute("UPDATE collection_admissions SET error_code=? WHERE task_id=?",
                                   ("HOST_CLOSE_UNCONFIRMED", task_id))
                    try:
                        page = client.get(history_url, params=failed_query)
                        assert page.status_code == 200, page.text
                        assert page.json()["items"][0]["raw_receipt_sha256"] is None
                        assert client.get(raw_url, params=raw_query).status_code == 409
                        assert closed_client.get(raw_url, params=raw_query).status_code == 409
                    finally:
                        with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
                            db.execute("UPDATE collection_admissions SET error_code=? WHERE task_id=?",
                                       (confirmed_error, task_id))
                assert host.calls == 1
            return
        if radio_statistics:
            assert result.status_code == 200, result.text
            saved = result.json()
            assert saved["status"] == ("raw_only" if radio_mismatch else "observed")
            assert saved["radio"] == 3 and host.calls == 1
            assert saved.get("count") == (None if radio_mismatch else 2)
            observed = owner.read_collection_evidence(int(saved["task_id"])).item.observed_at_ns
            cold_launch = "e" * 32
            cold_runtime = runtime.ProductRuntimeAdmission(selection, receipt, cold_launch)
            cold = FastAPI()
            cold.middleware("http")(desktop)
            install_runtime_mr_history(cold, cold_runtime, lease_active=view.active)
            from netconsole.backend.v2_mesh_observation_export import install_mesh_observation_export
            install_mesh_observation_export(cold, cold_runtime, lease_active=view.active)
            query = {key: value for key, value in params.items() if key != "radio"} | {
                "requested_launch_id": cold_launch, "role": "BACKUP",
            }
            with TestClient(cold) as client:
                ranged = query | {"from_ns": str(observed - 1), "before_ns": str(observed + 1)}
                archive = client.get(history_url + "/archive", params=ranged)
                assert archive.status_code == 200, archive.text
                entry, = archive.json()["items"]
                assert entry["task_id"] == saved["task_id"] and entry["outcome"] == saved["status"].upper()
                exact = history_url + f"/{saved['task_id']}/result"
                scoped = query | {"session_id": saved["session_id"], "receipt_sha256": saved["raw_receipt_sha256"]}
                for _ in range(2):
                    readback = client.get(exact, params=scoped)
                    assert readback.status_code == 200, readback.text
                    cmd = readback.json()["command"]
                    assert cmd["radio"] == 3
                    assert [(row["raw_line_number"], row["value"]) for row in cmd["observations"]] == (
                        [] if radio_mismatch else [(5, "9223372036854775807"), (6, "901")]
                    )
                replay = client.get(exact + "/raw", params=scoped)
                assert replay.status_code == 200 and replay.content == payload
                assert client.get(exact, params=scoped | {"role": "PRIMARY"}).status_code != 200
                from datetime import datetime, timezone
                def export_stamp(ms):
                    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds")

                export = client.get("/api/v2/integer/history-index/mesh-observation-export", params=query | {
                    "operation": "MR_RADIO_STATISTICS", "origin": "NATIVE_CAPTURE", "include_raw_only": "true",
                    "from_at": export_stamp(observed // 1_000_000), "before_at": export_stamp(observed // 1_000_000 + 1),
                })
                assert export.status_code == 200, export.text
                exported, = export.json()["items"]
                assert (exported["task_id"], exported["radio"], exported["raw_receipt_sha256"]) == (
                    saved["task_id"], 3, saved["raw_receipt_sha256"],
                )
                assert exported["observations"] == cmd["observations"]
                assert host.calls == 1
            if radio_mismatch:
                return
        assert result.status_code==200 and result.json()["status"]=="observed" and result.json()["count"]==2
        assert result.json()["task_id"]!=old_slot.task_id and host.calls==1 and events==["1.raw","1.receipt"]
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT source_id FROM collection_admissions WHERE task_id=?",(result.json()["task_id"],)).fetchone()==(local_source,)
        assert old_raw.read_bytes()==old_receipt.read_bytes()==b""
        assert owner.task_snapshot()["tasks"][0]["state"]=="COMPLETED"
        evidence = owner.read_collection_evidence(int(result.json()["task_id"]))
        observed = evidence.item.observed_at_ns
        history_params = {k: v for k, v in params.items() if k != "radio"} | {
            "role":"BACKUP","from_ns":str(observed-1),"before_ns":str(observed+1),
        }
        history = TestClient(app).get(history_url,params=history_params)
        assert history.status_code==200, history.text
        item, = history.json()["items"]
        assert item["source_id"]==local_source and item["received_ns"]==str(observed)
        semantics = {
            "MR_MESH_SWITCH_HISTORY": "DEVICE_REPORTED_SWITCH_HISTORY",
            "MR_RADIO_STATISTICS": "DEVICE_REPORTED_RADIO_COUNTERS",
        }.get(old_slot.operation, "OBSERVATION_ONLY")
        assert item["observation_semantics"] == semantics and item["origin"] == "NATIVE_CAPTURE"
        assert item["historical_role"]=="BACKUP" and item["terminal_at_ns"]==str(observed)
        assert (str(item["site_id"]),str(item["device_id"]),str(item["address_id"]))==(params["site_id"],params["device_id"],params["address_id"])
        assert item["raw_sha256"]==sha256(payload).hexdigest()
        assert item["raw_receipt_sha256"]==item["original_receipt_sha256"]
        assert "event_kind" not in item and "event_at_ns" not in item

        if channel_busy or radio_statistics:
            assert result.json()["radio"] == old_slot.radio
            assert history.json()["operation"] == old_slot.operation
            assert [row["radio"] for row in item["observations"]] == [old_slot.radio] * 2
            assert evidence.payload == payload
            unstarted = "7" * 32
            owner.prepare(old_slot.target.device_id, old_slot.target.address_id, unstarted, radio=3)
            from io import StringIO
            import json
            from time import monotonic, sleep
            from types import SimpleNamespace

            class CycleCredentials:
                def __init__(self, runtime):
                    assert runtime is admission

                def status(self, device, address):
                    assert (device, address) == (old_slot.target.device_id, old_slot.target.address_id)
                    return {"configured": True, "unreadable": False, "role": "BACKUP", "address": old_slot.address, "scope_key": "fixture"}

                def resolve(self, device, address, *, expected_scope):
                    assert expected_scope == "fixture"
                    return SimpleNamespace(port=22, username="fixture", password="fixture")

            monkeypatch.setattr(cycles, "ProductSshCredentialStore", CycleCredentials)
            cycle_target = {
                "device_id": scope["device_id"], "address_id": scope["address_id"],
                "role": "BACKUP", "address": old_slot.address, "radio": old_slot.radio,
            }
            cycle_params = {"site_id": "8", "requested_launch_id": launch}
            cycle_path = f"/api/v2/integer/catalog/mesh-cycle/{route}"
            cycle_id = "2" * 32

            def start_cycle(request_id=cycle_id, **changes):
                message = {"command": "start-mesh-cycle", "operation": route, "request_id": request_id,
                           "site_id": "8", "launch_id": launch, "period_seconds": 5, "target": cycle_target} | changes
                output = StringIO()
                assert cycles.runtime_mesh_cycle_private_command(message, coordinators={old_slot.operation: owner}, site_id=8,
                    launch_id=launch, running=lambda: True, output=output)
                assert not message
                return json.loads(output.getvalue())["status"]

            assert start_cycle() == "failed"
            with TestClient(app) as client:
                stopped = client.post(f"/api/v2/integer/catalog/{route}/collect/recover",
                                      params=params | {"radio": "3"}, headers={header: unstarted})
                assert stopped.status_code == 200 and stopped.json()["status"] == "drained", stopped.text
                assert owner.task_snapshot()["tasks"][0]["state"] == "CANCELLED"
                assert start_cycle(target=cycle_target | {"radio": "2"}) == "failed"
                assert start_cycle(target=cycle_target | {"radio": True}) == "failed"
                assert start_cycle(target={k: v for k, v in cycle_target.items() if k != "radio"}) == "failed"
                assert start_cycle(target=cycle_target | {"role": "PRIMARY"}) == "failed"
                assert start_cycle(target=cycle_target | {"address": "192.0.2.73"}) == "failed"
                assert start_cycle(launch_id="f" * 32) == "failed"
                assert start_cycle(targets=[cycle_target]) == "failed"
                assert host.calls == 1

                def wait_cycle(predicate):
                    deadline = monotonic() + 9
                    while monotonic() < deadline:
                        response = client.get(cycle_path, params=cycle_params)
                        assert response.status_code == 200, response.text
                        state = response.json()
                        if predicate(state):
                            return state
                        assert state["state"] not in {"failed", "partial"}, state
                        sleep(0.025)
                    pytest.fail(f"{route} cycle timeout: {state}")

                def stop_cycle(identity):
                    return client.post(cycle_path + "/stop", params=cycle_params | {"cycle_id": identity})

                assert start_cycle() == "accepted"
                first = wait_cycle(lambda state: state["rounds_completed"] == 1 and state["state"] == "waiting")
                assert first["target"] == cycle_target
                assert start_cycle("3" * 32) == "failed"
                with pytest.raises(PermissionError):
                    owner.prepare(old_slot.target.device_id, old_slot.target.address_id, "4" * 32, radio=1)
                assert stop_cycle("1" * 32).status_code == 409
                second = wait_cycle(lambda state: state["rounds_completed"] == 2 and state["state"] == "waiting")
                assert second["target"] == cycle_target
                assert first["last"]["task_id"] != second["last"]["task_id"]
                assert first["last"]["session_id"] != second["last"]["session_id"]
                for state in (first, second):
                    last = state["last"]
                    capture = owner.read_collection_evidence(int(last["task_id"]))
                    assert capture.task.state == "COMPLETED" and capture.item.operation == old_slot.operation
                    assert capture.payload == payload and capture.item.raw_receipt_sha256 == last["raw_receipt_sha256"]
                    assert capture.item.fact_count == last["fact_count"] == 2
                    found = client.get(history_url, params=history_params | {
                        "from_ns": last["observed_at_ns"], "before_ns": str(int(last["observed_at_ns"]) + 1),
                    })
                    assert found.status_code == 200, found.text
                    command, = found.json()["items"]
                    assert str(command["task_id"]) == last["task_id"] and str(command["session_id"]) == last["session_id"]
                    assert command["raw_receipt_sha256"] == last["raw_receipt_sha256"]
                    assert [row["radio"] for row in command["observations"]] == [old_slot.radio] * 2
                assert stop_cycle(cycle_id).status_code in (200, 202)
                assert wait_cycle(lambda state: not state["active"])["state"] == "stopped"
                assert host.calls == 3 and owner.cycle.shutdown_drained
                assert start_cycle() == "failed"

                if radio_statistics:
                    cold_launch = "e" * 32
                    cold_runtime = runtime.ProductRuntimeAdmission(selection, receipt, cold_launch)
                    cold_owner = ProductRuntimeMeshCoordinator(cold_runtime, old_slot.operation, budget=budget, sample=sample)
                    cold_cycle = cycles.ProductMeshCycleGroup(cold_owner, scheduler, view)
                    selected_target = cycles.parse_mesh_cycle_target(cycle_target, radio_scoped=True)
                    original = dict(origin_launch_id=launch, cycle_id=cycle_id, target=selected_target, period_seconds=5)
                    read_terminal = cold_cycle.read_radio_cycle_terminal
                    terminals = read_terminal(**original)
                    assert [(str(row.task_id), str(row.session_id), row.raw_receipt_sha256) for row in terminals] == [
                        (status["last"]["task_id"], status["last"]["session_id"], status["last"]["raw_receipt_sha256"])
                        for status in (first, second)
                    ]
                    assert int(result.json()["task_id"]) not in {row.task_id for row in terminals}
                    for wrong in ({"cycle_id": dispatch_id}, {"origin_launch_id": cold_launch}, {"period_seconds": 6},
                                  {"target": replace(selected_target, radio=2)},
                                  {"target": replace(selected_target, role="PRIMARY")}):
                        with pytest.raises((ValueError, PermissionError)):
                            read_terminal(**(original | wrong))

                    tail = terminals[-1]
                    with closing(site._open("tasks", writable=True)) as db, db:
                        saved = db.execute("SELECT * FROM mr_radio_statistics_cycle_rounds WHERE task_id=?",
                                           (tail.task_id,)).fetchone()
                        db.execute("DELETE FROM mr_radio_statistics_cycle_rounds WHERE task_id=?", (tail.task_id,))
                    try:
                        with pytest.raises(PermissionError, match="complete original rounds"):
                            read_terminal(**original)
                    finally:
                        with closing(site._open("tasks", writable=True)) as db, db:
                            db.execute("INSERT INTO mr_radio_statistics_cycle_rounds VALUES (?,?,?,?,?,?,?,?,?)", saved)

                    original_raw = site.directory / "raw" / tail.raw_locator
                    original_raw.write_bytes(payload + b" ")
                    try:
                        with pytest.raises(PermissionError, match="Raw differs"):
                            read_terminal(**original)
                    finally:
                        original_raw.write_bytes(payload)
                    assert read_terminal(**original) == terminals

                entered = Event()
                original_command = host.send_command_timing

                def capture_until_stop(*args, **kwargs):
                    entered.set()
                    assert host.stop.wait(5)
                    return original_command(*args, **kwargs)

                cycle_close_pending = True
                monkeypatch.setattr(host, "send_command_timing", capture_until_stop)
                new_cycle = "5" * 32
                assert start_cycle(new_cycle) == "accepted"
                assert entered.wait(3)
                assert stop_cycle(cycle_id).status_code == 409
                assert stop_cycle(new_cycle).status_code == 202
                parked = wait_cycle(lambda state: state["state"] == "drain_unconfirmed")
                assert parked["rounds_started"] == 1 and parked["rounds_completed"] == 0
                assert not owner.cycle.shutdown_drained and start_cycle("6" * 32) == "failed"
                history_lock.close()
                history_lock = None
                assert stop_cycle(new_cycle).status_code == 202
                positive_exit.set()
                assert stop_cycle(new_cycle).status_code == 200
                recovered = wait_cycle(lambda state: state["state"] == "partial")
                assert recovered["failure_reason"] == "DRAIN_RECOVERED" and recovered["rounds_completed"] == 1
                assert owner.cycle.shutdown_drained and host.calls == 4
                drained = owner.read_collection_evidence(int(recovered["last"]["task_id"]))
                assert drained.payload == payload and drained.task.state == "FAILED"
                if radio_statistics:
                    from netconsole.repositories.v2_mr_runtime_dispatch_origins import (
                        admit_mr_radio_cycle_round, bind_resident_mr_radio_cycle,
                    )
                    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task

                    assert read_terminal(**(original | {"cycle_id": new_cycle})) == (drained.item,)
                    dynamic_before = (site.directory / "dynamic.sqlite3").read_bytes()
                    with closing(site._open("history")) as db:
                        facts_before = db.execute("SELECT * FROM mr_radio_statistics_facts ORDER BY session_id, ordinal").fetchall()
                    pending_cycle = "7" * 32
                    sibling_cycle = "8" * 32
                    history_lock = connect((site.directory / "history.sqlite3").as_uri() + "?mode=ro", uri=True,
                                           isolation_level=None)
                    history_lock.execute("BEGIN")
                    history_lock.execute("SELECT COUNT(*) FROM collection_history_index").fetchone()

                    def fail_raw(*_args, **_kwargs):
                        raise OSError("synthetic Raw preparation failure")

                    with monkeypatch.context() as failure:
                        failure.setattr(runtime, "provision_finite_raw", fail_raw)
                        assert start_cycle(pending_cycle) == "accepted"
                        pending = wait_cycle(lambda state: state["state"] == "drain_unconfirmed")
                        assert (pending["rounds_started"], pending["rounds_completed"], pending["last"]) == (1, 0, None)
                        assert stop_cycle(pending_cycle).status_code == 202
                        assert not owner.cycle.shutdown_drained and start_cycle(sibling_cycle) == "failed"
                        with closing(site._open("tasks")) as db:
                            original_task, original_session = db.execute(
                                """SELECT a.task_id,a.session_id FROM mr_radio_statistics_cycle_rounds r
                                   JOIN collection_admissions a USING(task_id) JOIN tasks t USING(task_id)
                                   WHERE r.cycle_id=? AND t.state='ADMITTED'""", (pending_cycle,),
                            ).fetchone()
                        assert read_collection_history_task(view, original_task) is None
                        same_generation_target = replace(old_slot.target, source=SourceDeviceKey(
                            local_source, local_generation, old_slot.target.source.local_device_id,
                        ))
                        with pytest.raises(PermissionError, match="unfinished original round"):
                            admit_mr_radio_cycle_round(
                                view, target=same_generation_target, launch_id=cold_launch, cycle_id=sibling_cycle,
                                round_number=1, address=old_slot.address, radio=old_slot.radio, period_seconds=5,
                            )
                        assert host.calls == 4

                    history_lock.close()
                    history_lock = None
                    assert stop_cycle(pending_cycle).status_code == 200
                    terminal, = read_terminal(**(original | {"cycle_id": pending_cycle}))
                    stopped = wait_cycle(lambda state: state["state"] == "failed")
                    assert (stopped["rounds_started"], stopped["rounds_completed"]) == (1, 1)
                    assert (terminal.task_id, terminal.session_id, terminal.outcome, terminal.raw_locator) == (
                        original_task, original_session, "FAILED", None,
                    )
                    assert stop_cycle(pending_cycle).status_code == 200 and owner.cycle.shutdown_drained
                    assert read_terminal(**(original | {"cycle_id": pending_cycle})) == (terminal,)
                    assert not (site.directory / "raw" / "mr_radio_statistics" / f"session-{original_session}").exists()
                    assert (site.directory / "dynamic.sqlite3").read_bytes() == dynamic_before
                    with closing(site._open("history")) as db:
                        assert db.execute("SELECT * FROM mr_radio_statistics_facts ORDER BY session_id, ordinal").fetchall() == facts_before
                    assert host.calls == 4

                    plan_revision = "a" * 64
                    rejected_id = "81" * 16
                    resident_id = "82" * 16
                    resident_proof = original | {"cycle_id": resident_id, "resident_plan_sha256": plan_revision}
                    binding = dict(launch_id=launch, source_id=local_source, generation_id=local_generation,
                                   device_id=int(selected_target.device_id), address_id=int(selected_target.address_id),
                                   role=selected_target.role, address=selected_target.address, radio=selected_target.radio,
                                   period_seconds=5, plan_sha256=plan_revision)
                    for cycle_id in (rejected_id, resident_id):
                        bind_resident_mr_radio_cycle(view, cycle_id=cycle_id, **binding)

                    def confirm_gate(proof):
                        assert read_terminal(**proof) == ()
                        assert owner.cycle.snapshot()["rounds_started"] == 0
                        assert host.calls == 4

                    def reject_activation():
                        confirm_gate(resident_proof | {"cycle_id": rejected_id})
                        raise PermissionError("fixture resident activation rejected")

                    with pytest.raises(PermissionError, match="original plan binding"):
                        owner.cycle.start_resident(
                            "83" * 16, selected_target, 5, radio_plan_sha256=plan_revision,
                            before_dispatch=lambda: pytest.fail("unbound cycle reached activation"),
                        )
                    assert owner.cycle.shutdown_drained and not owner._cycle_reservations
                    with pytest.raises(PermissionError, match="fixture resident activation rejected"):
                        owner.cycle.start_resident(
                            rejected_id, selected_target, 5, radio_plan_sha256=plan_revision, before_dispatch=reject_activation,
                        )
                    assert wait_cycle(lambda state: not state["active"])["rounds_started"] == 0
                    assert owner.cycle.shutdown_drained and not owner._cycle_reservations

                    cycle_close_pending = False
                    monkeypatch.setattr(host, "send_command_timing", original_command)
                    owner.cycle.start_resident(
                        resident_id, selected_target, 5, radio_plan_sha256=plan_revision,
                        before_dispatch=lambda: confirm_gate(resident_proof),
                    )
                    resident_round = wait_cycle(lambda state: state["rounds_completed"] == 1 and state["state"] == "waiting")
                    assert stop_cycle(resident_id).status_code in (200, 202)
                    assert wait_cycle(lambda state: not state["active"])["state"] == "stopped"
                    assert owner.cycle.shutdown_drained and host.calls == 5
                    resident_row, = read_terminal(**resident_proof)
                    last = resident_round["last"]
                    assert (str(resident_row.task_id), str(resident_row.session_id), resident_row.raw_receipt_sha256) == (
                        last["task_id"], last["session_id"], last["raw_receipt_sha256"],
                    )
                    with pytest.raises(PermissionError, match="original plan binding"):
                        read_terminal(**(resident_proof | {"resident_plan_sha256": None}))
                    resident_raw = site.directory / "raw" / resident_row.raw_locator
                    resident_raw.write_bytes(payload + b" ")
                    try:
                        with pytest.raises(PermissionError, match="Raw differs"):
                            read_terminal(**resident_proof)
                    finally:
                        resident_raw.write_bytes(payload)
                    assert read_terminal(**resident_proof) == (resident_row,)
            return

        if switch:
            assert [row["reported_switched_at"] for row in item["observations"]]==["01-01 00:00:01","12-31 23:59:59"]
            assert all(row["event_at_ns"] is None and row["ap_device_id"] is None for row in item["observations"])
            assert owner.read_collection_evidence(int(result.json()["task_id"])).payload==payload
            raw_url=f"{history_url}/{item['task_id']}/raw"
            raw_params=params|{"role":"BACKUP"}
            raw_response=TestClient(app).get(raw_url,params=raw_params)
            assert raw_response.status_code==200 and raw_response.content==payload
            assert raw_response.headers["x-netconsole-raw-payload-sha256"]==sha256(payload).hexdigest()
            assert raw_response.headers["x-netconsole-raw-receipt-sha256"]==item["raw_receipt_sha256"]
            exact_raw_url=f"{history_url}/{item['task_id']}/result/raw"
            exact_raw_params=raw_params|{"session_id":str(item["session_id"]),"receipt_sha256":item["raw_receipt_sha256"]}
            exact_raw=TestClient(app).get(exact_raw_url,params=exact_raw_params)
            assert exact_raw.status_code==200 and exact_raw.content==payload, exact_raw.text
            assert exact_raw.headers["x-netconsole-raw-receipt-sha256"]==item["raw_receipt_sha256"]
            assert TestClient(app).get(exact_raw_url,params=exact_raw_params|{"receipt_sha256":"f"*64}).status_code==403
            assert TestClient(app).get(raw_url,params=raw_params|{"role":"PRIMARY"}).status_code==403
            assert TestClient(app).get(raw_url,params=raw_params|{"device_id":"999"}).status_code==403
            assert TestClient(app).get(history_url,params=history_params|{"role":"PRIMARY"}).status_code==403
            from datetime import datetime, UTC, timedelta
            import base64
            stamp=datetime.fromtimestamp(observed/1_000_000_000,UTC)
            export_params=params|{"role":"BACKUP","operation":"MR_MESH_SWITCH_HISTORY","origin":"NATIVE_CAPTURE",
                "from_at":(stamp-timedelta(seconds=1)).isoformat(timespec="milliseconds"),
                "before_at":(stamp+timedelta(seconds=1)).isoformat(timespec="milliseconds"),"format":"json"}
            exported=TestClient(app).get("/api/v2/integer/history-index/mesh-observation-export",params=export_params)
            assert exported.status_code==200,exported.text
            exported_command,=exported.json()["items"]
            assert exported_command["operation"]=="MR_MESH_SWITCH_HISTORY" and exported_command["fact_count"]==2
            assert exported_command["raw_receipt_sha256"]==item["raw_receipt_sha256"]
            assert base64.b64decode(exported_command["raw_payload_base64"])==payload
            explicit_archive = TestClient(app).get("/api/v2/integer/history-index/mesh-observation-export",
                                                   params=export_params | {"include_raw_only": "true"})
            assert explicit_archive.status_code == 200, explicit_archive.text
            assert explicit_archive.json()["items"] == [exported_command]
            assert TestClient(app).post(f"/api/v2/integer/catalog/{route}/collect",params=params,headers={header:dispatch_id}).status_code in (403,503)
            # Two independent verified commands with identical receipt time
            # and identical reported device rows remain distinct by task/ordinal.
            monkeypatch.setattr(dispatch,"time_ns",lambda:observed)
            second_dispatch="e"*32
            second_scope=owner.prepare(old_slot.target.device_id,old_slot.target.address_id,second_dispatch)
            owner.provide(second_dispatch,second_scope,22,"fixture","secret")
            second=TestClient(app).post(f"/api/v2/integer/catalog/{route}/collect",params=params,headers={header:second_dispatch})
            assert second.status_code==200 and second.json()["task_id"]!=result.json()["task_id"]
            first_page=TestClient(app).get(history_url,params=history_params|{"limit":1}).json()
            assert first_page["has_more"] and len(first_page["items"])==1
            cursor=first_page["next_cursor"]
            second_page=TestClient(app).get(history_url,params=history_params|{"limit":1,
                "after_ns":cursor["received_ns"],"after_task_id":str(cursor["task_id"])}).json()
            assert not second_page["has_more"] and len(second_page["items"])==1
            assert [r["task_id"] for r in first_page["items"]]==[result.json()["task_id"]]
            assert [r["task_id"] for r in second_page["items"]]==[second.json()["task_id"]]
            assert first_page["items"][0]["observations"]==second_page["items"][0]["observations"]
            # Reopened product page can read the actual persisted switch-history
            # Task while its command is blocked, then stop exactly that owner.
            entered=Event();released=Event()
            class BlockingSwitchHistory:
                host=old_slot.address
                def send_command_timing(self,actual,**kwargs):
                    entered.set()
                    assert released.wait(timeout=8)
                    return payload.decode()
            @contextmanager
            def open_blocked(slot,*,credential_provider,budget,sample,stop):
                assert credential_provider(slot).slot==slot
                yield BlockingSwitchHistory()
            with monkeypatch.context() as isolated:
                isolated.setattr(approvals,"open_native_mr_mesh_ssh_session",open_blocked)
                isolated.setattr(dispatch,"time_ns",lambda:observed+2)
                active_ticket="7"*32
                selected_scope=owner.prepare(old_slot.target.device_id,old_slot.target.address_id,active_ticket)
                owner.provide(active_ticket,selected_scope,22,"fixture","secret")
                with ThreadPoolExecutor(1) as pool:
                    future=pool.submit(TestClient(app).post,f"/api/v2/integer/catalog/{route}/collect",params=params,headers={header:active_ticket})
                    try:
                        assert entered.wait(timeout=8)
                        assert owner.current_target()==(int(params["device_id"]),int(params["address_id"]))
                        current=owner.control_snapshot(scheduler)
                        task,=current["tasks"]
                        assert current["status"]=="READ" and task["state"]=="RUNNING"
                        assert task["operation"]=="MR_MESH_SWITCH_HISTORY" and task["individual_cancel_available"]
                        with pytest.raises(PermissionError):
                            owner.cancel_exact_task(scheduler,int(task["task_id"])+1,int(task["session_id"]))
                        pending=owner.cancel_exact_task(scheduler,int(task["task_id"]),int(task["session_id"]))
                        assert pending["drain"]=="DRAIN_PENDING"
                    finally:
                        released.set()
                    stopped=future.result(timeout=10)
                assert stopped.status_code==200 and stopped.json()["status"]=="raw_only",stopped.text
                assert owner.cancel_exact_task(scheduler,int(task["task_id"]),int(task["session_id"]))["drain"]=="DRAINED"
                saved=owner.read_collection_evidence(int(stopped.json()["task_id"]))
                assert saved.payload==payload and saved.item.outcome=="RAW_ONLY"
            # Normal unsupported command response must remain discoverable in
            # the same selected device's separate, non-Facts history after restart.
            payload=f"<MR>{command}\n% Unrecognized command\n<MR>\n".encode()
            third_dispatch="f"*32
            third_scope=owner.prepare(old_slot.target.device_id,old_slot.target.address_id,third_dispatch)
            owner.provide(third_dispatch,third_scope,22,"fixture","secret")
            third=TestClient(app).post(f"/api/v2/integer/catalog/{route}/collect",params=params,headers={header:third_dispatch})
            assert third.status_code==200 and third.json()["status"]=="raw_only",third.text
            owner.request_shutdown();assert owner.shutdown_drained
            cold_launch="1"*32
            cold_runtime=runtime.ProductRuntimeAdmission(selection,receipt,cold_launch)
            cold_app=FastAPI()
            cold_app.middleware("http")(desktop)
            install_runtime_mr_history(cold_app,cold_runtime,lease_active=lambda:True)
            from netconsole.backend.v2_product_tasks_history import install_persisted_task_history
            cold_catalog_view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
            install_persisted_task_history(cold_app,cold_catalog_view,cold_launch,cold_runtime)
            cold_scope=history_params|{"requested_launch_id":cold_launch}
            with TestClient(cold_app) as cold:
                facts=cold.get(history_url,params=cold_scope)
                assert facts.status_code==200 and len(facts.json()["items"])==2,facts.text
                raw_page=cold.get(history_url,params=cold_scope|{"outcome":"RAW_ONLY"})
                assert raw_page.status_code==200,raw_page.text
                assert raw_page.json()["evidence"]=="NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED"
                original,=raw_page.json()["items"]
                assert original["task_id"]==third.json()["task_id"]
                assert original["observation_semantics"]=="RAW_ONLY_UNPARSED" and original["observations"]==[]
                assert original["raw_sha256"]==sha256(payload).hexdigest()
                cold_raw=f"{history_url}/{original['task_id']}/raw"
                cold_raw_scope=params|{"requested_launch_id":cold_launch,"role":"BACKUP"}
                restored=cold.get(cold_raw,params=cold_raw_scope)
                assert restored.status_code==200 and restored.content==payload,restored.text
                assert cold.get(cold_raw,params=cold_raw_scope|{"role":"PRIMARY"}).status_code==403
                # Mature archive Save uses this same existing generic native
                # Main download endpoint, with exact immutable task receipt.
                for entry in [facts.json()["items"][0],original]:
                    save_path=f"/api/v2/integer/tasks/history/{entry['task_id']}/raw"
                    save_scope={"site_id":"8","requested_launch_id":cold_launch,"session_id":str(entry["session_id"]),"receipt_sha256":entry["raw_receipt_sha256"]}
                    saved_response=cold.get(save_path,params=save_scope)
                    assert saved_response.status_code==200,saved_response.text
                    assert saved_response.headers["x-netconsole-raw-receipt-sha256"]==entry["raw_receipt_sha256"]
                    assert saved_response.headers["x-netconsole-raw-payload-sha256"]==entry["raw_sha256"]==sha256(saved_response.content).hexdigest()
                    assert cold.get(save_path,params=save_scope|{"session_id":"999"}).status_code==409
                    assert cold.get(save_path,params=save_scope|{"receipt_sha256":"f"*64}).status_code==409
                (site.directory/"raw"/original["raw_locator"]).write_bytes(b"tampered")
                assert cold.get(save_path,params=save_scope).status_code==409
                assert cold.get(cold_raw,params=cold_raw_scope).status_code==503
                assert cold.get(history_url,params=cold_scope|{"outcome":"RAW_ONLY"}).status_code==503
            return
        assert [row["reported_link_state"] for row in item["observations"]]==["Active(ax)","Standby(a)"]
        assert [row["raw_line_number"] for row in item["observations"]]==[3,4]
        for row in item["observations"]:
            assert row["interface"].encode() in _RESPONSE.splitlines()[row["raw_line_number"]-1]
        assert history.json()["has_more"] is False
        from datetime import datetime,UTC
        import base64
        def boundary(value):return datetime.fromtimestamp(value/1000,UTC).isoformat(timespec="milliseconds").replace("+00:00","Z")
        export_params=params|{"role":"BACKUP","operation":"MR_MESH_LINK","origin":"NATIVE_CAPTURE","from_at":boundary(observed//1_000_000),
                              "before_at":boundary(observed//1_000_000+1),"format":"json"}
        export_path="/api/v2/integer/history-index/mesh-observation-export"
        exported=TestClient(app).get(export_path,params=export_params)
        assert exported.status_code==200,exported.text
        assert int(exported.headers["content-length"])==len(exported.content)
        command,=exported.json()["items"]
        assert base64.b64decode(command["raw_payload_base64"])==_RESPONSE
        assert command["observations"]==item["observations"] and command["origin"]=="NATIVE_CAPTURE"
        assert command["operation"]=="MR_MESH_LINK" and command["fact_count"]==2
        assert command["task_id"]==item["task_id"] and command["session_id"]==item["session_id"]
        assert base64.b64decode(command["raw_receipt_base64"])==base64.b64decode(command["original_receipt_base64"])
        assert command["raw_payload_sha256"]==sha256(_RESPONSE).hexdigest()
        assert command["raw_receipt_sha256"]==sha256(base64.b64decode(command["raw_receipt_base64"])).hexdigest()
        assert exported.json()["summary"]=={"commands":1,"observations":2,"complete_selected_committed_range":True}

        # Recover the previously verified single-device repeating owner over
        # the current two-slot MR preparation and shared native scheduler.
        from types import SimpleNamespace
        from io import StringIO
        from time import monotonic,sleep
        import json
        allowed_credential=True
        class Store:
            def __init__(self,runtime):assert runtime is admission
            def status(self,device,address):
                assert (device,address)==(old_slot.target.device_id,old_slot.target.address_id)
                return {"configured":allowed_credential,"unreadable":False,"role":"BACKUP","address":old_slot.address,"scope_key":"private"}
            def resolve(self,device,address,expected_scope):
                assert expected_scope=="private"
                return SimpleNamespace(port=22,username="fixture",password="secret")
        monkeypatch.setattr(cycles,"ProductSshCredentialStore",Store)
        target={"device_id":scope["device_id"],"address_id":scope["address_id"],"role":"BACKUP","address":old_slot.address}
        def start_cycle(role,request):
            output=StringIO()
            assert cycles.runtime_mesh_cycle_private_command({"command":"start-mesh-cycle","operation":"mr-mesh-link",
                "request_id":request,"site_id":"8","launch_id":launch,"period_seconds":5,"target":target|{"role":role}},
                coordinators={"MR_MESH_LINK":owner},site_id=8,launch_id=launch,running=lambda:True,output=output)
            assert "secret" not in output.getvalue()
            return json.loads(output.getvalue())["status"]
        assert start_cycle("PRIMARY","1"*32)=="failed"
        assert host.calls==1
        activations = []
        def publish_active():
            assert host.calls == 1
            persisted, = owner.cycle.read_resident_sessions(origin_launch_id=launch, cycle_id="2" * 32,
                target_ids=((int(target["device_id"]), int(target["address_id"])),), period_seconds=5)
            assert owner.cycle.snapshot()["rounds_started"] == 0 and persisted.state == "RUNNING"
            activations.append(persisted.online_session_id)
        owner.cycle.start_resident("2" * 32, cycles.parse_mesh_cycle_target(target), 5, before_dispatch=publish_active)
        cycle_path="/api/v2/integer/catalog/mesh-cycle/mr-mesh-link"
        cycle_params={"site_id":"8","requested_launch_id":launch}
        def wait_for(condition):
            deadline=monotonic()+9
            while monotonic()<deadline:
                snap=TestClient(app).get(cycle_path,params=cycle_params).json()
                if condition(snap):return snap
                if snap["state"] in {"failed","partial","drain_unconfirmed"}:pytest.fail(str(snap))
                sleep(.03)
            pytest.fail(str(snap))
        first=wait_for(lambda snap:snap["rounds_completed"]==1 and snap["state"]=="waiting")
        with pytest.raises(PermissionError):owner.prepare(int(scope["device_id"]),int(scope["address_id"]),"3"*32)
        # No global owner fence: an unrelated actual finite MR can execute
        # while the selected MR cycle reserves only its own slot.
        independent=site.register_device("cycle-independent-mr",kind="mr")
        independent_addr=site.register_management_address(independent,"PRIMARY","192.0.2.62")
        independent_host=Host();independent_host.host="192.0.2.62"
        @contextmanager
        def open_other(slot,*,credential_provider,budget,sample,stop):
            assert credential_provider(slot).slot==slot
            selected_host=independent_host if slot.address==independent_host.host else host
            selected_host.stop=stop
            yield selected_host
        monkeypatch.setattr(approvals,"open_native_mr_mesh_ssh_session",open_other)
        independent_ticket="a"*32
        independent_scope=owner.prepare(independent,independent_addr,independent_ticket)
        owner.provide(independent_ticket,independent_scope,22,"fixture","other-secret")
        independent_result=TestClient(app).post(f"/api/v2/integer/catalog/{route}/collect",params=params|{"device_id":str(independent),"address_id":str(independent_addr)},headers={header:independent_ticket})
        assert independent_result.status_code==200 and independent_result.json()["status"]=="observed",independent_result.text
        assert owner.read_collection_evidence(int(independent_result.json()["task_id"])).payload==_RESPONSE
        assert independent_host.calls==1
        assert TestClient(app).post(cycle_path+"/stop",params=cycle_params|{"cycle_id":"4"*32}).status_code==409
        second=wait_for(lambda snap:snap["rounds_completed"]==2 and snap["state"]=="waiting")
        assert first["last"]["task_id"]!=second["last"]["task_id"]
        online_id=first["online_session_id"]
        assert online_id.isdecimal() and second["online_session_id"]==online_id
        assert activations == [int(online_id)]
        online_url=f"{cycle_path}/sessions/{online_id}"
        with TestClient(app) as client:
            page=client.get(online_url,params=cycle_params|{"limit":"1"})
            assert page.status_code==200 and page.headers["cache-control"]=="no-store",page.text
            page=page.json()
            assert page["state"]=="RUNNING" and page["target"]==target and page["next_round"]==1
            assert "group" not in page
            history = client.get(f"{cycle_path}/sessions", params=cycle_params)
            assert history.status_code == 200 and history.json()["items"] == []
            head,=page["items"]
            assert head["round_number"]==1 and head["confirmed"]
            assert (head["task_id"],head["session_id"],head["raw_receipt_sha256"])==tuple(
                first["last"][key] for key in ("task_id","session_id","raw_receipt_sha256"))
            assert client.get(online_url,params=cycle_params|{"limit":"33"}).status_code==400
            assert client.get(online_url,params=cycle_params|{"after_round":"01"}).status_code==400
            assert client.get(online_url,params=[*cycle_params.items(),("limit","1"),("limit","2")]).status_code==400
            assert client.get(f"{cycle_path}/sessions/{'0'+online_id}",params=cycle_params).status_code==400
            assert client.get(online_url,params=cycle_params|{"requested_launch_id":"7"*32}).status_code==409
        for snap in [first,second]:
            evidence=owner.read_collection_evidence(int(snap["last"]["task_id"]))
            assert evidence.payload==_RESPONSE and evidence.item.fact_count==2 and evidence.item.raw_receipt_sha256==snap["last"]["raw_receipt_sha256"]
        stopped=TestClient(app).post(cycle_path+"/stop",params=cycle_params|{"cycle_id":"2"*32})
        assert stopped.status_code in (200,202)
        final=wait_for(lambda snap:not snap["active"])
        assert final["state"]=="stopped" and final["rounds_completed"]==2 and host.calls==3
        with admission.hold_site() as (owned,_,__):
            interrupted=cycles.create_online_mr_session(owned,launch_id=launch,device_id=int(target["device_id"]),
                address_id=int(target["address_id"]),role="BACKUP",address=target["address"],period_seconds=5)
        # Restore the crash window after the last round's terminal commit and before its confirmation.
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE mr_online_sessions SET state='RUNNING',closed_at_ns=NULL WHERE online_session_id=?", (online_id,))
            db.execute("UPDATE mr_online_session_rounds SET confirmed=0 WHERE online_session_id=? AND round_number=2", (online_id,))
        cold_launch="7"*32
        cold_runtime=runtime.ProductRuntimeAdmission(selection,receipt,cold_launch)
        cold_owner=ProductRuntimeMeshCoordinator(cold_runtime,"MR_MESH_LINK",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
        cold_app=FastAPI()
        @cold_app.middleware("http")
        async def authenticated_cold_desktop(request,call_next):
            request.state.desktop_session_authenticated=request.headers.get("x-test-session")=="fixture"
            return await call_next(request)
        with monkeypatch.context() as isolated:
            isolated.setattr(cycles,"ProductSshCredentialStore",lambda *_:pytest.fail("historical read opened credentials"))
            cycles.install_runtime_mesh_cycles(cold_app,view,cold_launch,scheduler=scheduler,mr=cold_owner,ac=None)
            resident_scope = dict(origin_launch_id=launch, cycle_id="2" * 32,
                                  target_ids=((int(target["device_id"]), int(target["address_id"])),), period_seconds=5)
            original, = cold_owner.cycle.read_resident_sessions(**resident_scope)
            assert str(original.online_session_id) == online_id and original.read_state(cold_launch) == "INTERRUPTED"
            assert cold_owner.cycle.read_resident_sessions(**(resident_scope | {"origin_launch_id": cold_launch})) is None
            with pytest.raises(PermissionError, match="original resident plan"):
                cold_owner.cycle.read_resident_sessions(**(resident_scope | {"period_seconds": 6}))
            install_runtime_mr_history(cold_app,cold_runtime,lease_active=view.active)
            from netconsole.backend.v2_product_tasks_history import install_persisted_task_history
            install_persisted_task_history(cold_app,view,cold_launch,cold_runtime)
            cold_scope=cycle_params|{"requested_launch_id":cold_launch}
            with TestClient(cold_app) as cold:
                assert cold.get(online_url,params=cold_scope).status_code==401
                session_list_url = f"{cycle_path}/sessions"
                assert cold.get(session_list_url, params=cold_scope).status_code == 401
                cold.headers["x-test-session"]="fixture"
                history = cold.get(session_list_url, params=cold_scope)
                assert history.status_code == 200 and history.headers["cache-control"] == "no-store"
                assert [(item["online_session_id"], item["state"], item["target"])
                        for item in history.json()["items"]] == [
                            (str(interrupted.online_session_id), "INTERRUPTED", target), (online_id, "INTERRUPTED", target),
                        ]
                assert history.json()["next_session_id"] is None
                older = cold.get(session_list_url, params=cold_scope | {"before_session_id": str(interrupted.online_session_id)})
                assert [item["online_session_id"] for item in older.json()["items"]] == [online_id]
                for invalid in ("0", "01", "9223372036854775808"):
                    assert cold.get(session_list_url, params=cold_scope | {"before_session_id": invalid}).status_code == 400
                duplicated = [*cold_scope.items(), ("before_session_id", "1"), ("before_session_id", "2")]
                assert cold.get(session_list_url, params=duplicated).status_code == 400
                assert cold.get(session_list_url, params=cold_scope | {"site_id": "9"}).status_code == 409
                assert cold.get(session_list_url, params=cold_scope | {"requested_launch_id": launch}).status_code == 409
                result=cold.get(online_url,params=cold_scope|{"after_round":"1"})
                assert result.status_code==200,result.text
                tail=result.json()
                assert tail["online_session_id"]==online_id and tail["state"]=="INTERRUPTED"
                assert tail["next_round"] is None and tail["closed_at_ns"] is None
                round_two,=tail["items"]
                assert round_two["confirmed"] and round_two["round_number"]==2
                raw_scope=cold_scope|{"device_id":target["device_id"],"address_id":target["address_id"],
                    "role":"BACKUP","session_id":round_two["session_id"],"receipt_sha256":round_two["raw_receipt_sha256"]}
                raw_url=f"{history_url}/{round_two['task_id']}/result/raw"
                raw=cold.get(raw_url,params=raw_scope)
                assert raw.status_code==200 and raw.content==_RESPONSE,raw.text
                assert cold.get(raw_url,params=raw_scope|{"receipt_sha256":"f"*64}).status_code==403
                stale=cold.get(f"{cycle_path}/sessions/{interrupted.online_session_id}",params=cold_scope)
                assert stale.status_code==200 and stale.json()["state"]=="INTERRUPTED" and stale.json()["items"]==[]
                assert cold.get(cycle_path,params=cold_scope).json()["state"]=="idle"
            assert not cold_owner._prepared and host.calls==3
        entered_cycle=Event()
        def blocked(*args,**kwargs):
            host.calls+=1;entered_cycle.set()
            assert host.stop.wait(8),"cycle stop did not reach active native command"
            return _RESPONSE.decode()
        with monkeypatch.context() as isolated:
            isolated.setattr(host,"send_command_timing",blocked)
            assert start_cycle("BACKUP","5"*32)=="accepted"
            assert entered_cycle.wait(3)
            active=TestClient(app).get(cycle_path,params=cycle_params).json()
            assert active["active"] and active["rounds_started"]==1
            admitted=TestClient(app).get(f"{cycle_path}/sessions/{active['online_session_id']}",params=cycle_params).json()
            current_round,=admitted["items"]
            assert admitted["state"]=="RUNNING" and current_round["state"]=="RUNNING" and not current_round["confirmed"]
            # A second actual finite device runs while the cycle's native
            # command is blocked; the shared scheduler permits unrelated
            # devices but never allows an extra command on the reserved one.
            other_ticket="b"*32
            other_scope=owner.prepare(independent,independent_addr,other_ticket)
            owner.provide(other_ticket,other_scope,22,"fixture","other-secret")
            simultaneous=TestClient(app).post(f"/api/v2/integer/catalog/{route}/collect",params=params|{"device_id":str(independent),"address_id":str(independent_addr)},headers={header:other_ticket})
            assert simultaneous.status_code==200 and simultaneous.json()["status"]=="observed",simultaneous.text
            assert independent_host.calls==2 and owner.cycle.active
            stopped=TestClient(app).post(cycle_path+"/stop",params=cycle_params|{"cycle_id":"5"*32})
            assert stopped.status_code in (200,202)
            final=wait_for(lambda snap:not snap["active"])
            assert final["state"]=="stopped" and final["rounds_completed"]==1 and host.calls==4
            assert final["last"]["outcome"]=="RAW_ONLY"
            drain_evidence=owner.read_collection_evidence(int(final["last"]["task_id"]))
            assert drain_evidence.payload==_RESPONSE and drain_evidence.item.raw_receipt_sha256==final["last"]["raw_receipt_sha256"]

        # A Raw provision failure still closes its precisely admitted round
        # without entering the scheduler or overwriting previous Raw.
        calls_before_failure=host.calls
        def fail_provision(*args,**kwargs):
            raise OSError("fixture could not prepare Raw")
        with monkeypatch.context() as isolated:
            isolated.setattr(runtime,"provision_finite_raw",fail_provision)
            assert start_cycle("BACKUP","6"*32)=="accepted"
            failed=wait_for(lambda snap:snap["state"]=="failed")
            assert failed["failure_reason"]=="TASK_PREPARATION_FAILED" and host.calls==calls_before_failure
            assert failed["rounds_started"]==failed["rounds_completed"]==1
            failed_page=TestClient(app).get(f"{cycle_path}/sessions/{failed['online_session_id']}",params=cycle_params).json()
            failed_round,=failed_page["items"]
            assert failed_page["state"]=="FAILED" and failed_round["confirmed"] and failed_round["outcome"]=="FAILED"
            assert failed_round["raw_receipt_sha256"] is None and failed_round["task_id"]==failed["last"]["task_id"]

        # A reader holding History open can prevent the failed preparation's
        # terminal write. The product status poll must reconcile the original round.
        blocked_cycle_id = "a1" * 16
        with monkeypatch.context() as isolated, TestClient(app) as client:
            isolated.setattr(runtime, "provision_finite_raw", fail_provision)
            with closing(connect(site.directory / "history.sqlite3", isolation_level=None)) as reader:
                reader.execute("BEGIN")
                reader.execute("SELECT COUNT(*) FROM collection_history_index").fetchone()
                assert start_cycle("BACKUP", blocked_cycle_id) == "accepted"
                parked = wait_for(lambda snap: snap["state"] == "drain_unconfirmed")
                stop_params = cycle_params | {"cycle_id": blocked_cycle_id}
                assert client.post(cycle_path + "/stop", params=stop_params).status_code == 202
                assert not owner.cycle.shutdown_drained
                assert client.get(cycle_path, params=cycle_params).json()["state"] == "drain_unconfirmed"
                original_url = f"{cycle_path}/sessions/{parked['online_session_id']}"
                pending, = client.get(original_url, params=cycle_params).json()["items"]
                assert pending["state"] == "ADMITTED" and not pending["confirmed"]
                assert start_cycle("BACKUP", "a2" * 16) == "failed"

            assert client.post(cycle_path + "/stop", params=stop_params | {"cycle_id": "a3" * 16}).status_code == 409
            assert client.post(cycle_path + "/stop", params=stop_params | {"requested_launch_id": "a4" * 16}).status_code == 409
            assert client.get(original_url, params=cycle_params).json()["items"] == [pending]
            gate = admission.pins.reservation.runtime_guard.transaction_gate
            with ThreadPoolExecutor(max_workers=1) as worker:
                for lock in (owner._lock, gate):
                    with lock:
                        polled = worker.submit(client.get, cycle_path, params=cycle_params).result(timeout=3)
                        assert polled.status_code == 200 and polled.json()["state"] == "drain_unconfirmed"
            reconciled = client.get(cycle_path, params=cycle_params)
            assert reconciled.status_code == 200, reconciled.text
            status = reconciled.json()
            assert status["cycle_id"] == blocked_cycle_id
            assert status["state"] == "failed"
            assert status["failure_reason"] == "TASK_PREPARATION_FAILED"
            assert status["rounds_started"] == status["rounds_completed"] == 1
            assert client.get(cycle_path, params=cycle_params).json() == status
            assert client.post(cycle_path + "/stop", params=stop_params).json() == status
            finished = client.get(original_url, params=cycle_params).json()
            recovered, = finished["items"]
            assert finished["state"] == "FAILED" and recovered["confirmed"] and recovered["outcome"] == "FAILED"
            assert (recovered["task_id"], recovered["session_id"]) == (pending["task_id"], pending["session_id"])
            assert recovered["raw_receipt_sha256"] is None and host.calls == calls_before_failure
            assert not owner._cycle_reservations and owner.cycle.shutdown_drained
            from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task

            with admission.hold_site() as (held_site, _, __):
                history = read_collection_history_task(held_site, int(recovered["task_id"]))
                assert (history.session_id, history.outcome, history.raw_receipt_sha256) == (
                    int(recovered["session_id"]), "FAILED", None,
                )

        # Positive exit proof can close a parked session that retained Raw
        # from a failed command. No later round can start while it is parked.
        with monkeypatch.context() as isolated:
            isolated.setattr(approvals,"open_native_mr_mesh_ssh_session",open_session)
            cycle_close_pending=True
            positive_exit.clear()
            try:
                assert start_cycle("BACKUP","7"*32)=="accepted"
                parked=wait_for(lambda snap:snap["state"]=="drain_unconfirmed")
                assert not owner.cycle.shutdown_drained
                parked_url=f"{cycle_path}/sessions/{parked['online_session_id']}"
                with TestClient(app) as client, TestClient(cold_app) as cold:
                    cold.headers["x-test-session"]="fixture"
                    blocked=client.get(parked_url,params=cycle_params).json()
                    blocked_round,=blocked["items"]
                    assert blocked["state"]=="DRAIN_UNCONFIRMED" and not blocked_round["confirmed"]
                    assert blocked_round["raw_receipt_sha256"] and start_cycle("BACKUP","8"*32)=="failed"
                    exact_path=f"/api/v2/integer/tasks/history/{blocked_round['task_id']}/raw"
                    exact_scope=cold_scope|{"session_id":blocked_round["session_id"],
                        "receipt_sha256":blocked_round["raw_receipt_sha256"]}
                    assert cold.get(exact_path,params=exact_scope).status_code==409
                    positive_exit.set()
                    assert client.post(cycle_path+"/stop",params=cycle_params|{"cycle_id":"7"*32}).status_code==200
                    recovered=client.get(parked_url,params=cycle_params).json()
                    confirmed,=recovered["items"]
                    assert recovered["state"]=="PARTIAL" and confirmed["confirmed"] and confirmed["outcome"]=="FAILED"
                    assert confirmed["raw_receipt_sha256"]==blocked_round["raw_receipt_sha256"]
                    original=cold.get(exact_path,params=exact_scope)
                    assert original.status_code==200 and original.content==_RESPONSE,original.text
                    assert original.headers["cache-control"]=="no-store"
                    assert original.headers["x-netconsole-raw-receipt-sha256"]==confirmed["raw_receipt_sha256"]
                    assert original.headers["x-netconsole-raw-payload-sha256"]==sha256(_RESPONSE).hexdigest()
                    from netconsole.core.v2_integer_identity import SQLITE_MAX_ID
                    from netconsole.repositories.v2_vehicle_online_mr_rounds import read_vehicle_online_mr_rounds

                    failed_task = int(confirmed["task_id"])

                    def vehicle_round():
                        with cold_runtime.hold_site() as (vehicle_site, _, __), cold_runtime.hold_local_source(vehicle_site) as local:
                            rows, _ = read_vehicle_online_mr_rounds(
                                vehicle_site, launch_id=cold_launch, device_id=int(target["device_id"]),
                                address_id=int(target["address_id"]), role="BACKUP",
                                source_id=local.source_id, generation_id=local.generation_id,
                                start_ns=1, before_ns=SQLITE_MAX_ID, after=None, limit=100,
                            )
                        selected, = (row for row in rows if row.task_id == failed_task)
                        return selected

                    selected_failure = vehicle_round()
                    assert selected_failure.outcome == "FAILED"
                    assert selected_failure.session_id == int(confirmed["session_id"])
                    assert selected_failure.raw_receipt_sha256 == confirmed["raw_receipt_sha256"]
                    for wrong in ({"session_id":round_two["session_id"]},{"receipt_sha256":"f"*64}):
                        assert cold.get(exact_path,params=exact_scope|wrong).status_code==409
                    with closing(connect(site.directory/"tasks.sqlite3")) as db:
                        for table,column,invalid in (
                            ("collection_admissions","error_code","HOST_CLOSE_UNCONFIRMED"),
                            ("mr_online_session_rounds","confirmed",0),
                        ):
                            previous,=db.execute(f"SELECT {column} FROM {table} WHERE task_id=?",(failed_task,)).fetchone()
                            with db:
                                db.execute(f"UPDATE {table} SET {column}=? WHERE task_id=?",(invalid,failed_task))
                            try:
                                assert cold.get(exact_path,params=exact_scope).status_code==409
                                assert vehicle_round().raw_receipt_sha256 is None
                            finally:
                                with db:
                                    db.execute(f"UPDATE {table} SET {column}=? WHERE task_id=?",(previous,failed_task))
                    raw_path=site.directory/"raw"/"mr_mesh_link"/f"session-{confirmed['session_id']}"/"1.raw"
                    raw_path.write_bytes(b"tampered")
                    try:
                        assert cold.get(exact_path,params=exact_scope).status_code==409
                    finally:
                        raw_path.write_bytes(_RESPONSE)

                    # The successful host-exit transaction committed before the process lost round confirmation.
                    with closing(connect(site.directory / "tasks.sqlite3")) as db, db:
                        db.execute("UPDATE mr_online_sessions SET state='DRAIN_UNCONFIRMED' WHERE online_session_id=?",
                                   (parked["online_session_id"],))
                        db.execute("UPDATE mr_online_session_rounds SET confirmed=0 WHERE task_id=?", (failed_task,))
                    assert cold.get(exact_path, params=exact_scope).status_code == 409
                    assert vehicle_round().raw_receipt_sha256 is None
                    host_calls = host.calls
                    new_launch = "9" * 32
                    new_runtime = runtime.ProductRuntimeAdmission(selection, receipt, new_launch)
                    fresh_app = FastAPI()
                    fresh_app.middleware("http")(authenticated_cold_desktop)
                    install_persisted_task_history(fresh_app, view, new_launch, new_runtime)
                    from netconsole.repositories.v2_online_mr_sessions import read_online_mr_session

                    with new_runtime.hold_site() as (reopened, _, __):
                        saved, rounds, _ = read_online_mr_session(reopened, int(parked["online_session_id"]))
                        assert saved.read_state(new_launch) == "DRAIN_UNCONFIRMED"
                        assert rounds[0].confirmed and rounds[0].outcome == "FAILED"
                    with TestClient(fresh_app) as fresh:
                        fresh.headers["x-test-session"] = "fixture"
                        response = fresh.get(exact_path, params=exact_scope | {"requested_launch_id": new_launch})
                        assert response.status_code == 200 and response.content == _RESPONSE, response.text
                    assert vehicle_round().raw_receipt_sha256 == confirmed["raw_receipt_sha256"]
                    assert host.calls == host_calls
            finally:
                positive_exit.set()
                cycle_close_pending=False
                owner.cycle.shutdown_drained

        # The real next cycle revalidates the saved credential before creating
        # a task. A user removing that credential after an observed round must
        # see why the next round never started, without overwriting prior Raw.
        assert start_cycle("BACKUP","c"*32)=="accepted"
        before_revocation=wait_for(lambda snap:snap["rounds_completed"]==1 and snap["state"]=="waiting")
        calls_before_revocation=host.calls
        allowed_credential=False
        try:
            revoked=wait_for(lambda snap:not snap["active"])
            assert revoked["state"]=="failed" and revoked["failure_reason"]=="TARGET_OR_CREDENTIAL_CHANGED"
            assert revoked["rounds_started"]==revoked["rounds_completed"]==1 and revoked["last"]==before_revocation["last"]
            assert host.calls==calls_before_revocation
            assert owner.read_collection_evidence(int(revoked["last"]["task_id"])).payload==_RESPONSE
            assert owner.cycle.shutdown_drained
            assert "private" not in json.dumps(revoked) and "secret" not in json.dumps(revoked)
        finally:
            allowed_credential=True

        # Two distinct devices run independently under the existing shared
        # scheduler. A missing second credential and same-device two roles
        # reject before the first worker/admission is started.
        from threading import Barrier
        target2={"device_id":str(independent),"address_id":str(independent_addr),"role":"PRIMARY","address":independent_host.host}
        available_second=False
        class GroupStore(Store):
            def status(self,device,address):
                if (device,address)==(independent,independent_addr):
                    return {"configured":available_second,"unreadable":False,"role":"PRIMARY","address":independent_host.host,"scope_key":"private"}
                return super().status(device,address)
        monkeypatch.setattr(cycles,"ProductSshCredentialStore",GroupStore)
        def start_group(targets,request):
            output=StringIO()
            assert cycles.runtime_mesh_cycle_private_command({"command":"start-mesh-cycle","operation":"mr-mesh-link",
                "request_id":request,"site_id":"8","launch_id":launch,"period_seconds":5,"targets":targets},
                coordinators={"MR_MESH_LINK":owner},site_id=8,launch_id=launch,running=lambda:True,output=output)
            return json.loads(output.getvalue())["status"]
        assert start_group([target,target2],"d"*32)=="failed" and owner.cycle.shutdown_drained
        assert start_group([target,target|{"role":"PRIMARY"}],"e"*32)=="failed" and owner.cycle.shutdown_drained
        available_second=True
        together=Barrier(3)
        class CycleGroupHost:
            def __init__(self,slot,stop):self.host=slot.address;self.stop=stop
            def send_command_timing(self,actual,**kwargs):
                together.wait(timeout=8)
                assert self.stop.wait(8)
                return _RESPONSE.decode()
        @contextmanager
        def open_cycle_group(slot,*,credential_provider,budget,sample,stop):
            assert credential_provider(slot).slot==slot
            yield CycleGroupHost(slot,stop)
        monkeypatch.setattr(approvals,"open_native_mr_mesh_ssh_session",open_cycle_group)
        assert start_group([target,target2],"f"*32)=="accepted"
        together.wait(timeout=8)
        group=TestClient(app).get(cycle_path,params=cycle_params).json()
        assert group["active"] and len(group["members"])==2 and group["rounds_started"]==2
        assert {m["target"]["device_id"] for m in group["members"]}=={target["device_id"],target2["device_id"]}
        group_ids = [member["online_session_id"] for member in group["members"]]
        assert len(set(group_ids)) == 2 and all(value.isdecimal() for value in group_ids)
        assert all(m["active"] and m["state"]=="running" for m in group["members"])

        # A sibling's legitimate History rollback journal exists until its
        # transaction ends. The other member must wait on the shared writer gate.
        from threading import Thread
        probe_owner = owner.cycle._members[0]._current[1]
        entered_reserve, finished_reserve = Event(), Event()
        probe_errors = []

        @contextmanager
        def reserve_with_probe(*args, **kwargs):
            with reserve(*args, **kwargs) as held:
                entered_reserve.set()
                yield held

        def check_sibling_scope():
            try:
                with probe_owner._reserve():
                    pass
            except Exception as exc:
                probe_errors.append(exc)
            finally:
                finished_reserve.set()

        with monkeypatch.context() as isolated:
            isolated.setattr(approvals, "_reserve_persistent_v2_collector", reserve_with_probe)
            history_db = site.directory / "history.sqlite3"
            gate = admission.pins.reservation.runtime_guard.transaction_gate
            with gate, closing(connect(history_db)) as writer:
                writer.execute("BEGIN IMMEDIATE")
                writer.execute("UPDATE site_meta SET version=version+1")
                assert history_db.with_name(history_db.name + "-journal").is_file()
                probe_thread = Thread(target=check_sibling_scope)
                probe_thread.start()
                try:
                    assert entered_reserve.wait(3)
                    overlapping_probe_rejected = finished_reserve.wait(0.1)
                finally:
                    writer.rollback()
            probe_thread.join(3)
            assert not overlapping_probe_rejected and finished_reserve.is_set() and not probe_errors, probe_errors

        with pytest.raises(PermissionError):owner.prepare(int(target["device_id"]),int(target["address_id"]),"1"*32)
        third=site.register_device("third-cycle-mr",kind="mr")
        third_addr=site.register_management_address(third,"PRIMARY","192.0.2.64")
        with pytest.raises(RuntimeError):owner.prepare(third,third_addr,"2"*32)
        assert TestClient(app).post(cycle_path+"/stop",params=cycle_params|{"cycle_id":"0"*32}).status_code==409
        # Exercise actual private owner lock contention immediately after a
        # real native command future returns. Never fabricate receipt/Task
        # success: first exact proof must report busy, second uses real data.
        original_proof=cycles.ProductMeshCycle._prove_terminal
        contention_seen=Event()
        def with_transient_native_lock(member,native_owner,selected_target):
            if selected_target.device_id!=target2["device_id"] or contention_seen.is_set():
                return original_proof(member,native_owner,selected_target)
            acquired,released=Event(),Event()
            def occupy():
                with native_owner._lock:
                    acquired.set()
                    released.wait(3)
            waiter=Thread(target=occupy);waiter.start()
            try:
                assert acquired.wait(3)
                contention_seen.set()
                return original_proof(member,native_owner,selected_target)
            finally:
                released.set();waiter.join(3)
        monkeypatch.setattr(cycles.ProductMeshCycle,"_prove_terminal",with_transient_native_lock)
        # Separate actual readback-lock contention can occur between task
        # snapshot and immutable Raw read. Detect its real lock exception.
        from netconsole.backend.v2_product_runtime_mesh import RuntimeMrMeshOwner
        original_read=RuntimeMrMeshOwner.read_collection_evidence
        read_contention=Event()
        def with_readback_lock(native_owner,task_id):
            if native_owner._binding.slot.target.device_id!=int(target["device_id"]) or read_contention.is_set():
                return original_read(native_owner,task_id)
            acquired,released=Event(),Event()
            def occupy():
                with native_owner._lock:
                    acquired.set()
                    released.wait(3)
            waiter=Thread(target=occupy);waiter.start()
            try:
                assert acquired.wait(3)
                read_contention.set()
                return original_read(native_owner,task_id)
            finally:
                released.set();waiter.join(3)
        monkeypatch.setattr(RuntimeMrMeshOwner,"read_collection_evidence",with_readback_lock)
        stopped=TestClient(app).post(cycle_path+"/stop",params=cycle_params|{"cycle_id":"f"*32})
        assert stopped.status_code in (200,202)
        group=wait_for(lambda snap:not snap["active"])
        assert group["state"]=="stopped" and group["rounds_completed"]==2 and owner.cycle.shutdown_drained, group
        assert contention_seen.is_set() and read_contention.is_set()
        for member in group["members"]:
            assert member["last"]["outcome"]=="RAW_ONLY"
            evidence=owner.read_collection_evidence(int(member["last"]["task_id"]))
            assert evidence.payload==_RESPONSE and evidence.item.raw_receipt_sha256==member["last"]["raw_receipt_sha256"]

        from netconsole.repositories.v2_online_mr_sessions import require_resident_mr_terminal
        selected_ids = tuple((int(row["device_id"]), int(row["address_id"])) for row in (target, target2))
        selected_endpoints = tuple((*ids, row["role"], row["address"])
                                   for ids, row in zip(selected_ids, (target, target2), strict=True))
        terminal_scope = dict(launch_id=launch, targets=selected_endpoints, period_seconds=5,
                              source_id=local_source, generation_id=local_generation)
        members = require_resident_mr_terminal(view, cycle_id="f" * 32, **terminal_scope)
        assert tuple(str(member.online_session_id) for member in members) == tuple(group_ids)

        pair_url = f"{cycle_path}/sessions/groups/{launch}/{'f' * 32}"
        with monkeypatch.context() as isolated:
            isolated.setattr(cycles, "ProductSshCredentialStore", lambda *_: pytest.fail("group replay opened credentials"))
            with TestClient(cold_app) as cold:
                cold.headers["x-test-session"] = "fixture"
                pair = cold.get(pair_url, params=cold_scope)
                assert pair.status_code == 200 and pair.headers["cache-control"] == "no-store", pair.text
                groups = pair.json()
                assert (groups["origin_launch_id"], groups["cycle_id"]) == (launch, "f" * 32)
                assert [item["online_session_id"] for item in groups["members"]] == group_ids
                assert [item["target"] for item in groups["members"]] == [target, target2]
                assert cold.get(pair_url.replace(launch, cold_launch), params=cold_scope).status_code == 404
                assert cold.get(pair_url.replace("f" * 32, "0" * 32), params=cold_scope).status_code == 404
                assert cold.get(pair_url.replace("f" * 32, "2" * 32), params=cold_scope).status_code == 409
                for member, result in zip(groups["members"], group["members"], strict=True):
                    detail = cold.get(f"{cycle_path}/sessions/{member['online_session_id']}", params=cold_scope).json()
                    row, = detail["items"]
                    assert row["confirmed"] and row["raw_receipt_sha256"] == result["last"]["raw_receipt_sha256"]
                    assert (row["task_id"], row["session_id"]) == (result["last"]["task_id"], result["last"]["session_id"])
                    exact_raw = cold.get(f"{history_url}/{row['task_id']}/result/raw", params=cold_scope | {
                        key: member["target"][key] for key in ("device_id", "address_id", "role")
                    } | {"session_id": row["session_id"], "receipt_sha256": row["raw_receipt_sha256"]})
                    assert exact_raw.status_code == 200 and exact_raw.content == _RESPONSE, exact_raw.text
                assert cold.get(cycle_path, params=cold_scope).json()["state"] == "idle"
            assert not cold_owner._prepared

        # The already-started first thread is still behind the group gate.
        # A second worker start failure must close both durable members without dispatch.
        failed_group_id = "c0" * 16
        thread_starts = 0

        def start_cycle_thread(*args, **kwargs):
            nonlocal thread_starts
            thread_starts += 1
            thread = Thread(*args, **kwargs)
            if thread_starts == 2:
                def reject_start():
                    raise RuntimeError("fixture second worker failed to start")
                thread.start = reject_start
            return thread

        with monkeypatch.context() as isolated:
            isolated.setattr(cycles, "Thread", start_cycle_thread)
            assert start_group([target, target2], failed_group_id) == "failed"
        failed_group = wait_for(lambda snap: not snap["active"])
        assert owner.cycle.shutdown_drained and not owner._cycle_reservations
        assert failed_group["state"] == "failed" and failed_group["rounds_started"] == 0
        failed_pair = TestClient(app).get(f"{cycle_path}/sessions/groups/{launch}/{failed_group_id}", params=cycle_params).json()
        assert [member["state"] for member in failed_pair["members"]] == ["STOPPED", "FAILED"]
        for member in failed_pair["members"]:
            response = TestClient(app).get(f"{cycle_path}/sessions/{member['online_session_id']}", params=cycle_params)
            assert response.status_code == 200 and response.json()["items"] == []
        assert start_group([target, target2], failed_group_id) == "failed"

        rejected_id = "c1" * 16
        selected_targets = tuple(cycles.parse_mesh_cycle_target(row) for row in (target, target2))
        def reject_active():
            sessions = owner.cycle.read_resident_sessions(origin_launch_id=launch, cycle_id=rejected_id,
                target_ids=selected_ids, period_seconds=5)
            assert tuple((member.device_id, member.address_id) for member in sessions) == selected_ids
            assert owner.cycle.snapshot()["rounds_started"] == 0
            raise PermissionError("fixture resident activation publication failed")
        with pytest.raises(PermissionError, match="activation publication failed"):
            owner.cycle.start_resident(rejected_id, selected_targets, 5, before_dispatch=reject_active)
        rejected = wait_for(lambda snap: not snap["active"])
        assert rejected["cycle_id"] == rejected_id and rejected["rounds_started"] == 0
        assert owner.cycle.shutdown_drained and not owner._cycle_reservations
        sessions = require_resident_mr_terminal(view, cycle_id=rejected_id, **terminal_scope)
        assert tuple(member.state for member in sessions) == ("STOPPED", "STOPPED")

        assert TestClient(app).get("/api/v2/integer/history-index/mr-mesh",params=history_params | {"role":"PRIMARY"}).status_code==403
        raw_path=site.directory/"raw"/f"mr_mesh_link/session-{item['session_id']}/1.raw"
        raw_path.write_bytes(b"changed")
        assert TestClient(app).get("/api/v2/integer/history-index/mr-mesh",params=history_params).status_code==503

        # Two simultaneously active, independently selected MR devices use the
        # same native Scheduler; cancelling one exact Task never stops the other.
        from threading import Barrier
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
        alternate=site.register_device("second-mr",kind="mr")
        alternate_address=site.register_management_address(alternate,"PRIMARY","192.0.2.45")
        entered=Barrier(3);release=Barrier(3)
        class BlockingHost:
            def __init__(self,address):self.host=address
            def send_command_timing(self,actual,**kwargs):
                entered.wait(timeout=8);release.wait(timeout=8)
                return _RESPONSE.decode()
        @contextmanager
        def open_parallel(slot,*,credential_provider,budget,sample,stop):
            assert credential_provider(slot).slot==slot
            yield BlockingHost(slot.address)
        monkeypatch.setattr(approvals,"open_native_mr_mesh_ssh_session",open_parallel)
        first_dispatch="7"*32;second_dispatch="8"*32
        one=owner.prepare(old_slot.target.device_id,old_slot.target.address_id,first_dispatch)
        two=owner.prepare(alternate,alternate_address,second_dispatch)
        owner.provide(first_dispatch,one,22,"fixture","secret")
        owner.provide(second_dispatch,two,22,"fixture","secret")
        second_params=params|{"device_id":str(alternate),"address_id":str(alternate_address)}
        with ThreadPoolExecutor(2) as pool:
            one_call=pool.submit(TestClient(app).post,f"/api/v2/integer/catalog/{route}/collect",params=params,headers={header:first_dispatch})
            two_call=pool.submit(TestClient(app).post,f"/api/v2/integer/catalog/{route}/collect",params=second_params,headers={header:second_dispatch})
            entered.wait(timeout=8)
            try:
                active=owner.control_tasks(scheduler)
                assert len(active)==2 and all(t["state"]=="RUNNING" for t in active)
                selected=next(t for t in active if str(t["target"]["device_id"])==str(alternate))
                pending=owner.cancel_exact_task(scheduler,int(selected["task_id"]),int(selected["session_id"]))
                assert pending["drain"]=="DRAIN_PENDING"
            finally:
                release.wait(timeout=8)
            one_result=one_call.result(timeout=10);two_result=two_call.result(timeout=10)
        assert one_result.status_code==200 and one_result.json()["status"]=="observed",one_result.text
        assert two_result.status_code==200 and two_result.json()["status"]=="raw_only",two_result.text
        with admission.hold_site() as (held_site,_,__):
            for owned_result,expect in ((one_result,"OBSERVED"),(two_result,"RAW_ONLY")):
                indexed,payload,_receipt=read_collection_raw_evidence(held_site,int(owned_result.json()["task_id"]))
                assert indexed.outcome==expect and payload==_RESPONSE
        assert owner.cancel_exact_task(scheduler,int(selected["task_id"]),int(selected["session_id"]))["drain"]=="DRAINED"
        # Same address and identical receive nanoseconds: a later RAW_ONLY
        # command must win by task ID, never fall back to obsolete Facts.
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
        with admission.hold_site() as (held_site,_,__):
            previous=read_collection_history_task(held_site,int(one_result.json()["task_id"]))
        monkeypatch.setattr(dispatch,"time_ns",lambda:previous.observed_at_ns)
        unsupported = (
            f"<MR>{mesh.mr_command_contract('MR_MESH_LINK')[2]}\n% Unrecognized command\n".encode() + b"X" * (80 * 1024)
        )
        class UnsupportedHost:
            host=old_slot.address
            def send_command_timing(self,actual,**kwargs):return unsupported.decode()
        @contextmanager
        def open_unsupported(slot,*,credential_provider,budget,sample,stop):
            assert credential_provider(slot).slot==slot
            yield UnsupportedHost()
        monkeypatch.setattr(approvals,"open_native_mr_mesh_ssh_session",open_unsupported)
        newest_ticket="9"*32
        newest_scope=owner.prepare(old_slot.target.device_id,old_slot.target.address_id,newest_ticket)
        owner.provide(newest_ticket,newest_scope,22,"fixture","secret")
        newest_result=TestClient(app).post(f"/api/v2/integer/catalog/{route}/collect",params=params,headers={header:newest_ticket})
        assert newest_result.status_code==200 and newest_result.json()["status"]=="raw_only",newest_result.text
        owner.request_shutdown();assert owner.shutdown_drained
        # A fresh launch must show the exact selected recent command even if
        # the first command at that same device address is old/tampered.
        cold_launch="6"*32
        cold_admission=runtime.ProductRuntimeAdmission(selection,receipt,cold_launch)
        # The mature Raw archive uses this same native collection index,
        # not only the parsed-observation query. Verify an exclusive end
        # boundary and exact equal-time continuation against the cold root.
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history
        with cold_admission.hold_site() as (cold_site,_,__):
            window=dict(operation="MR_MESH_LINK",device_id=int(params["device_id"]),address_id=int(params["address_id"]),
                        after_observed_at_ns=previous.observed_at_ns,before_observed_at_ns=previous.observed_at_ns+1,limit=1)
            older,=read_collection_history(cold_site,**window)
            assert older.task_id==int(one_result.json()["task_id"]) and older.outcome=="OBSERVED"
            newer,=read_collection_history(cold_site,**window,after_task_id=older.task_id)
            assert newer.task_id==int(newest_result.json()["task_id"]) and newer.outcome=="RAW_ONLY"
            assert newer.observed_at_ns==older.observed_at_ns and newer.raw_receipt_sha256!=older.raw_receipt_sha256
            assert read_collection_raw_evidence(cold_site,older.task_id)[1]==_RESPONSE
            assert read_collection_raw_evidence(cold_site,newer.task_id)[1]==unsupported
            assert read_collection_history(cold_site,**window,after_task_id=newer.task_id)==()
        from netconsole.backend import v2_persistent_catalog as product

        @contextmanager
        def cold_static_scope(enrollment, **_kwargs):
            assert enrollment == cold_admission.live_static_enrollment
            view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
            try:
                yield view
            finally:
                view.closed.set()

        monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", cold_static_scope)
        cold_owner = ProductRuntimeMeshCoordinator(cold_admission, "MR_MESH_LINK", budget=budget,
                                                   sample=lambda: ResourceSample(budget.disk_soft_bytes+1))
        token = "synthetic-mr-desktop-session-token"
        with product.open_v2_persistent_catalog(
            cold_admission.enrollment, session_token=token, launch_id=cold_launch,
            live_static_enrollment=cold_admission.live_static_enrollment, runtime_admission=cold_admission,
            runtime_finite_owners={"MR_MESH_LINK": cold_owner},
        ) as catalog_app, TestClient(catalog_app) as cold:
            browser = {"x-netconsole-session": token}
            target = params | {"requested_launch_id": cold_launch}
            launch_scope = {"site_id": "8", "requested_launch_id": cold_launch}
            start, end = str(older.observed_at_ns), str(older.observed_at_ns + 1)
            generic = "/api/v2/integer/collection-history"
            page = cold.get(generic, headers=browser, params=target | {
                "operation": "MR_MESH_LINK", "after_observed_at_ns": start, "before_observed_at_ns": end,
            })
            assert page.status_code == 200 and page.json()["items"] == []
            assert cold.get(f"{generic}/{older.task_id}/raw", headers=browser, params=launch_scope).status_code == 403

            archive_url = history_url + "/archive"
            query = target | {"role": "BACKUP", "from_ns": start, "before_ns": end, "limit": 1}
            first = cold.get(archive_url, headers=browser, params=query)
            assert first.status_code == 200, first.text
            assert first.headers["cache-control"] == "no-store"
            first_page = first.json()
            assert first_page["evidence"] == "NATIVE_LOCAL_SOURCE_TASKS_INDEXED"
            observed, = first_page["items"]
            assert observed["task_id"] == older.task_id and observed["outcome"] == "OBSERVED", first_page
            assert first_page["next_cursor"] == {"observed_at_ns": start, "task_id": older.task_id}
            cursor = {"after_ns": start, "after_task_id": str(older.task_id)}
            second = cold.get(archive_url, headers=browser, params=query | cursor)
            assert second.status_code == 200, second.text
            raw_only, = second.json()["items"]
            assert raw_only["task_id"] == newer.task_id and raw_only["outcome"] == "RAW_ONLY", second.json()
            assert raw_only["fact_count"] is None and second.json()["next_cursor"] is None

            export_stamp = newer.observed_at_ns // 1_000_000
            scoped_export = target | {
                "role": "BACKUP", "operation": "MR_MESH_LINK", "origin": "NATIVE_CAPTURE", "format": "json",
                "from_at": boundary(export_stamp), "before_at": boundary(export_stamp + 1),
            }
            export_scope = scoped_export | {"include_raw_only": "true"}
            from netconsole.backend import v2_mesh_observation_export
            with monkeypatch.context() as pages:
                pages.setattr(v2_mesh_observation_export, "_PAGE", 1)
                archive_export = cold.get(export_path, headers=browser, params=export_scope)
            assert archive_export.status_code == 200, archive_export.text
            document = archive_export.json()
            assert document["coverage"] == "COMPLETE_SELECTED_COMMITTED_OBSERVED_AND_RAW_ONLY_COMMANDS"
            assert document["evidence"] == "NATIVE_LOCAL_SOURCE_TASKS_RAW_AND_AVAILABLE_FACTS_RECONCILED"
            assert document["summary"]["complete_selected_committed_range"] is True
            entries = {entry["task_id"]: entry for entry in document["items"]}
            assert entries[older.task_id]["outcome"] == "OBSERVED"
            retained = entries[newer.task_id]
            assert retained["outcome"] == "RAW_ONLY" and retained["fact_count"] is None and retained["observations"] == []
            assert retained["session_id"] == newer.session_id and retained["raw_locator"] == newer.raw_locator
            assert base64.b64decode(retained["raw_payload_base64"]) == unsupported
            assert retained["raw_payload_sha256"] == sha256(unsupported).hexdigest()
            assert sha256(base64.b64decode(retained["original_receipt_base64"])).hexdigest() == newer.raw_receipt_sha256
            observations_export = cold.get(export_path, headers=browser, params=scoped_export)
            assert observations_export.status_code == 200, observations_export.text
            observations = observations_export.json()
            assert observations["coverage"] == "COMPLETE_SELECTED_COMMITTED_OBSERVATIONS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED"
            assert all(entry["outcome"] == "OBSERVED" for entry in observations["items"])
            assert newer.task_id not in {entry["task_id"] for entry in observations["items"]}
            for invalid in (export_scope | {"origin": "MACHINE_RETURN"}, export_scope | {"operation": "AC_MESH_LINK"},
                            export_scope | {"include_raw_only": "false"},
                            [*export_scope.items(), ("include_raw_only", "true")]):
                rejected = cold.get(export_path, headers=browser, params=invalid)
                assert rejected.status_code == 400 and "content-disposition" not in rejected.headers
            stale = cold.get(export_path, headers=browser, params=export_scope | {"requested_launch_id": launch})
            assert stale.status_code == 409 and "content-disposition" not in stale.headers
            with monkeypatch.context() as limits:
                limits.setattr(v2_mesh_observation_export, "_MAX_COMMANDS", 1)
                limited = cold.get(export_path, headers=browser, params=export_scope)
                assert limited.status_code == 409 and "content-disposition" not in limited.headers

            assert cold.get(archive_url, params=query).status_code == 401
            assert cold.get(archive_url, headers=browser, params=query | {"requested_launch_id": launch}).status_code == 409
            assert cold.get(archive_url, headers=browser, params=query | {"site_id": "99"}).status_code == 409
            assert cold.get(archive_url, headers=browser, params=query | {"role": "PRIMARY"}).status_code == 403
            assert cold.get(archive_url, headers=browser, params=query | {"address_id": second_params["address_id"]}).status_code == 403
            assert cold.get(archive_url, headers=browser, params=query | {"after_ns": end, "after_task_id": str(newer.task_id)}).status_code == 400
            assert cold.get(archive_url, headers=browser, params=query | cursor | {"after_task_id": str(2**63-1)}).status_code == 503
            body = cold.get(archive_url, headers=browser, params=query | {"from_ns": "1", "limit": 50})
            assert body.status_code == 400  # arbitrarily large scans are outside the MR archive window

            other_source = site.register_source("local-collector:archive-other")
            other_generation = site.enroll_source_generation(other_source)

            @contextmanager
            def different_profile(_runtime):
                yield None, None, runtime.LocalSourceIdentity(other_source, other_generation, "local-collector:archive-other",
                    old_slot.target.device_id, old_slot.target.address_id, 1, "COMMITTED"), "c"*32

            with monkeypatch.context() as changed:
                changed.setattr(runtime, "hold_profile", different_profile)
                other_page = cold.get(archive_url, headers=browser, params=query)
                assert other_page.status_code == 200 and other_page.json()["items"] == []
                assert cold.get(archive_url, headers=browser, params=query | cursor).status_code == 503

            for entry, original in ((older, _RESPONSE), (newer, unsupported)):
                exact = target | {"role": "BACKUP", "session_id": str(entry.session_id), "receipt_sha256": entry.raw_receipt_sha256}
                raw_url = f"{history_url}/{entry.task_id}/result/raw"
                response = cold.get(raw_url, headers=browser, params=exact)
                assert response.status_code == 200 and response.content == original, response.text
                assert response.headers["x-netconsole-raw-receipt-sha256"] == entry.raw_receipt_sha256
                assert cold.get(raw_url, headers=browser, params=exact | {"receipt_sha256": "f"*64}).status_code == 403
                path = site.directory / "raw" / entry.raw_locator
                try:
                    path.write_bytes(b"tampered archive response")
                    assert cold.get(raw_url, headers=browser, params=exact).status_code == 503
                finally:
                    path.write_bytes(original)
                with monkeypatch.context() as changed:
                    changed.setattr(runtime, "hold_profile", different_profile)
                    assert cold.get(raw_url, headers=browser, params=exact).status_code == 403
            assert not cold_owner.owns_task(older.task_id) and not cold_owner.owns_task(newer.task_id)

        cold_app=FastAPI();cold_app.middleware("http")(desktop)
        install_runtime_mr_history(cold_app,cold_admission,lease_active=lambda:True)
        from netconsole.backend.v2_product_tasks_history import install_persisted_task_history
        cold_catalog_view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        install_persisted_task_history(cold_app,cold_catalog_view,cold_launch,cold_admission)
        with TestClient(cold_app) as cold:
            cycle_item=drain_evidence.item
            task_history="/api/v2/integer/tasks/history"
            task_scope={"site_id":"8","requested_launch_id":cold_launch}
            task_page=cold.get(task_history,params=task_scope|{"operation":"MR_MESH_LINK"})
            assert task_page.status_code==200,task_page.text
            selected=next(row for row in task_page.json()["items"] if str(row["task_id"])==str(cycle_item.task_id))
            assert selected["raw_receipt_sha256"]==cycle_item.raw_receipt_sha256 and selected["state"]=="RAW_ONLY"
            saved=cold.get(f"{task_history}/{cycle_item.task_id}/raw",params=task_scope|{"session_id":str(cycle_item.session_id),"receipt_sha256":cycle_item.raw_receipt_sha256})
            assert saved.status_code==200 and saved.content==drain_evidence.payload
            latest_scope=params|{"requested_launch_id":cold_launch,"role":"BACKUP"}
            latest_path=history_url+"/latest"
            latest=cold.get(latest_path,params=latest_scope)
            assert latest.status_code==200,latest.text
            last=latest.json();last_command=last["command"]
            assert last["coverage"]=="LATEST_NATIVE_OBSERVED_OR_RAW_ONLY_COMMAND_NOT_LIVE_LINK_STATE"
            assert last["outcome"]=="RAW_ONLY" and last["fact_count"] is None and last_command["observations"]==[]
            assert last_command["task_id"]==newest_result.json()["task_id"] and last_command["received_ns"]==str(previous.observed_at_ns)
            assert last_command["raw_sha256"]==sha256(unsupported).hexdigest()
            assert cold.get(latest_path,params=latest_scope|{"role":"PRIMARY"}).status_code==403
            (site.directory/"raw"/last_command["raw_locator"]).write_bytes(b"changed")
            assert cold.get(latest_path,params=latest_scope).status_code==503
            for capture,scope_,role_,outcome_,count_ in ((one_result,params,"BACKUP","OBSERVED",2),
                                                           (two_result,second_params,"PRIMARY","RAW_ONLY",None)):
                result_=capture.json()
                selection_=scope_|{"requested_launch_id":cold_launch,"role":role_,"session_id":str(result_["session_id"]),
                                  "receipt_sha256":result_["raw_receipt_sha256"]}
                exact_path=f"{history_url}/{result_['task_id']}/result"
                verified=cold.get(exact_path,params=selection_)
                assert verified.status_code==200,verified.text
                body=verified.json();cmd=body["command"]
                assert body["outcome"]==outcome_ and body["fact_count"]==count_
                assert cmd["task_id"]==result_["task_id"] and cmd["session_id"]==result_["session_id"]
                assert cmd["raw_sha256"]==sha256(_RESPONSE).hexdigest() and len(cmd["observations"])==(count_ or 0)
                assert cmd["observation_semantics"]==("OBSERVATION_ONLY" if count_ is not None else "RAW_ONLY_UNPARSED")
                original=cold.get(exact_path+"/raw",params=selection_)
                assert original.status_code==200 and original.content==_RESPONSE
                assert original.headers["x-netconsole-raw-receipt-sha256"]==result_["raw_receipt_sha256"]
                assert cold.get(exact_path,params=selection_|{"session_id":"999"}).status_code==403
                assert cold.get(exact_path,params=selection_|{"receipt_sha256":"f"*64}).status_code==403
                assert cold.get(exact_path,params=selection_|{"role":"PRIMARY" if role_=="BACKUP" else "BACKUP"}).status_code==403
                if capture is one_result:
                    assert cold.get(f"{history_url}/{item['task_id']}/result",params=selection_).status_code==403
                rawpath=site.directory/"raw"/cmd["raw_locator"]
                rawpath.write_bytes(b"tampered")
                assert cold.get(exact_path,params=selection_).status_code==503
                assert cold.get(exact_path+"/raw",params=selection_).status_code==503
    finally:
        if history_lock is not None:
            history_lock.close()
        owner.request_shutdown();scheduler.shutdown();view.closed.set()
    assert owner.shutdown_drained


def test_mesh_cycle_terminal_proof_does_not_retry_definite_identity_failure(monkeypatch):
    from netconsole.backend.v2_product_mesh_cycle import ProductMeshCycle
    calls=[]
    def mismatch(*_):
        calls.append(True)
        raise ValueError("Raw receipt identity changed")
    member=object.__new__(ProductMeshCycle)
    monkeypatch.setattr(member,"_prove_terminal",mismatch)
    with pytest.raises(ValueError,match="Raw receipt identity changed"):
        member._prove_terminal_after_dispatch(None,None)
    assert calls==[True]


@pytest.mark.parametrize("native_mr", ["MR_CHANNEL_BUSY"], indirect=True)
def test_channel_busy_facts_commit_with_exact_tasks_history_and_receipt(native_mr):
    from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task, transition_collection_task
    from netconsole.repositories.v2_persistent_mr_channel_busy import (
        commit_channel_busy_observations, read_channel_busy_observations,
    )

    _site, slot, _raw, _receipt, _events, _confirmed_response = native_mr
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as owned:
        admission = bind_existing_collection_task(
            owned, task_id=slot.task_id, session_id=slot.session_id, operation=slot.operation,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        transition_collection_task(owned, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
        digest = "a" * 64
        rows = ((slot.session_id, 1, 1, slot.target.device_id, slot.target.address_id,
                 slot.target.source.source_id, slot.target.source.generation_id, 1_700_000_000_000_000_000,
                 2, 1, "12:34:56", 11, 22, 33, 4, 149, "5GHz", 80.0, 60, digest),)
        assert commit_channel_busy_observations(
            owned, admission, rows, raw_receipt_sha256=digest, raw_file_id="b" * 32,
            receipt_file_id="c" * 32, sequence=1,
        ) == 1
        assert read_channel_busy_observations(owned, rows) == rows


@pytest.mark.parametrize("native_mr", ["MR_CHANNEL_BUSY"], indirect=True)
def test_channel_busy_raw_projects_radio_facts_tasks_and_verified_result(native_mr):
    from netconsole.backend.v2_product_runtime_mr_history import _verified_command
    from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task, read_collection_history_task, transition_collection_task
    from netconsole.repositories.v2_persistent_mr_channel_busy import read_channel_busy_observations

    site, slot, _raw, _receipt, _events, confirm = native_mr
    payload = _CHANNEL_BUSY_RESPONSE
    approval = confirm(payload)
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as owned:
        admission = bind_existing_collection_task(
            owned, task_id=slot.task_id, session_id=slot.session_id, operation=slot.operation,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        transition_collection_task(owned, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    assert mesh.project_mr_mesh(approval) == 2
    read_site = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static", "dynamic", "tasks", "history"))
    item = read_collection_history_task(read_site, slot.task_id)
    assert item is not None and (item.operation, item.outcome, item.fact_count) == ("MR_CHANNEL_BUSY", "OBSERVED", 2)
    with mesh._held_verified_mr_observations(approval, publish=False) as (_owned, rows, _state):
        assert read_channel_busy_observations(read_site, rows) == rows
    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        command, raw, receipt = _verified_command(read_site, root, item, include_raw=True)
    assert raw == payload and sha256(receipt).hexdigest() == item.raw_receipt_sha256
    assert [row["radio"] for row in command["observations"]] == [2, 2]
    read_site.closed.set()


@pytest.mark.parametrize(("outcome", "fault"), [
    ("OBSERVED", None), ("RAW_ONLY", None), ("OBSERVED", "same_launch"),
    ("OBSERVED", "other_source"), ("OBSERVED", "other_generation"), ("OBSERVED", "session"),
    ("OBSERVED", "address"), ("OBSERVED", "raw"), ("OBSERVED", "receipt"), ("OBSERVED", "history"),
    ("FAILED", None), ("FAILED", "raw"), ("FAILED", "receipt"), ("FAILED", "address"),
    ("FAILED", "other_generation"), ("FAILED", "session"), ("FAILED", "unproven_exit"), ("FAILED", "invalid_exit"),
])
def test_online_mr_startup_recovers_only_exact_committed_round(native_mr, outcome, fault):
    from json import loads

    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories import v2_online_mr_sessions as sessions
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, bind_existing_collection_task, confirm_collection_drain, finish_collection_task,
        read_collection_task, read_exact_persisted_task_raw, transition_collection_task,
    )

    site, slot, raw, receipt, events, confirm = native_mr
    payload = b"<MR>\n% Unrecognized command\n<MR>\n" if outcome == "RAW_ONLY" else _RESPONSE
    projection = confirm(payload)
    source = slot.target.source
    target = dict(device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role)
    old_launch = "a" * 32
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    owner = sessions.create_online_mr_session(view, launch_id=old_launch, address=slot.address, period_seconds=30, **target)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("INSERT INTO mr_online_session_rounds(online_session_id,round_number,task_id,session_id) VALUES(?,1,?,?)",
                   (owner.online_session_id, slot.task_id, slot.session_id))
    admission = bind_existing_collection_task(
        view, task_id=slot.task_id, session_id=slot.session_id, operation=slot.operation,
        source_id=source.source_id, generation_id=source.generation_id, **target,
    )
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    if outcome == "OBSERVED":
        assert mesh.project_mr_mesh(projection, finalize_closed_task=True) == 2
    elif outcome == "RAW_ONLY":
        mesh.index_closed_mr_mesh_raw_only(
            view, admission, sequence=slot.sequence, observed_at_ns=loads(receipt.read_bytes())["received_ns"],
            raw_receipt_sha256=projection.receipt_sha256, raw_file_id=slot.raw_file_id,
            receipt_file_id=slot.receipt_file_id, error_code="RESPONSE_UNRECOGNIZED",
        )
    else:
        received = loads(receipt.read_bytes())["received_ns"]
        owner = sessions.finish_online_mr_session(view, owner, launch_id=old_launch, state="DRAIN_UNCONFIRMED")
        finish_collection_task(
            view, admission, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED",
            raw_receipt_sha256=projection.receipt_sha256, raw_file_id=slot.raw_file_id,
            receipt_file_id=slot.receipt_file_id, raw_locator=f"mr_mesh_link/session-{slot.session_id}/1.raw",
            observed_at_ns=received,
        )
        if fault != "unproven_exit":
            confirm_collection_drain(view, admission, confirmed_at_ns=received + 1)
        if fault is None:
            with pytest.raises(PermissionError, match="confirmed original session round"):
                read_exact_persisted_task_raw(view, slot.task_id, slot.session_id, projection.receipt_sha256)
    if fault == "session":
        unrelated = admit_collection_task(
            view, operation=slot.operation, session_id=None,
            source_id=source.source_id, generation_id=source.generation_id, **target,
        )
        transition_collection_task(view, unrelated, expected="ADMITTED", state="DISPATCH_CLAIMED")
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE mr_online_session_rounds SET session_id=? WHERE task_id=?",
                       (unrelated.session_id, slot.task_id))
    elif fault == "address":
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE mr_online_sessions SET address='192.0.2.99' WHERE online_session_id=?", (owner.online_session_id,))
    elif fault == "history":
        with closing(site._open("history", writable=True)) as db, db:
            db.execute("DELETE FROM collection_history_index WHERE task_id=?", (slot.task_id,))
    elif fault == "invalid_exit":
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE collection_admissions SET error_code=? WHERE task_id=?",
                       ("HOST_CLOSE_UNCONFIRMED;CONFIRMED_1", slot.task_id))
    elif fault in {"raw", "receipt"}:
        path = raw if fault == "raw" else receipt
        path.write_bytes(path.read_bytes() + b"x")
    view.closed.set()

    class Runtime:
        launch_id = old_launch if fault == "same_launch" else "b" * 32

        @contextmanager
        def hold_site(self, *, exclusive):
            assert exclusive
            with mesh._reserve_persistent_v2_collector(
                slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
            ) as owned, mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
                yield owned, root, None

        @contextmanager
        def hold_local_source(self, _site):
            yield SimpleNamespace(source_id=source.source_id + (fault == "other_source"),
                                  generation_id=source.generation_id + (fault == "other_generation"))

    runtime = Runtime()
    unchanged = (raw, receipt, site.directory / "history.sqlite3", site.directory / "dynamic.sqlite3")
    before = [path.read_bytes() for path in unchanged]
    for _ in range(2):
        ProductRuntimeAdmission._recover_mr_mesh_pre_dispatch_tasks(runtime)
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT confirmed FROM mr_online_session_rounds WHERE task_id=?",
                              (slot.task_id,)).fetchone() == (int(fault is None),)
        assert [path.read_bytes() for path in unchanged] == before and events == ["1.raw", "1.receipt"]
    if fault is None:
        with runtime.hold_site(exclusive=True) as (reopened, _, __):
            saved, rounds, _ = sessions.read_online_mr_session(reopened, owner.online_session_id)
            expected_state = "DRAIN_UNCONFIRMED" if outcome == "FAILED" else "INTERRUPTED"
            assert saved == owner and saved.read_state(runtime.launch_id) == expected_state
            assert rounds[0].confirmed and rounds[0].outcome == outcome
            assert read_collection_task(reopened, slot.task_id).raw_receipt_sha256 == projection.receipt_sha256
            if outcome == "FAILED":
                history, original = read_exact_persisted_task_raw(reopened, slot.task_id, slot.session_id, projection.receipt_sha256)
                assert history.outcome == "FAILED" and history.fact_count is None and original == payload


def test_native_mr_latest_remains_readable_and_current_can_be_backfilled(native_mr):
    from contextlib import contextmanager
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.v2_native_mesh_latest import install_native_mesh_latest
    from netconsole.backend.v2_product_runtime_mr_history import _verified_command
    from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task, finish_collection_task, transition_collection_task
    from netconsole.repositories.v2_persistent_mr_mesh_link import (
        backfill_mr_mesh_current_from_verified_command, read_latest_native_mesh_history, read_native_mr_mesh_current,
    )

    site, slot, _raw, _receipt, _events, confirm = native_mr
    approval = confirm()
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as owned:
        admission = bind_existing_collection_task(
            owned, task_id=slot.task_id, session_id=slot.session_id, operation=slot.operation,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        transition_collection_task(owned, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    assert mesh.project_mr_mesh(approval) == 2
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as owned:
        admission = bind_existing_collection_task(
            owned, task_id=slot.task_id, session_id=slot.session_id, operation=slot.operation,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        finish_collection_task(
            owned, admission, outcome="OBSERVED", fact_count=2, raw_receipt_sha256=approval.receipt_sha256,
            raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
            raw_locator="mr_mesh_link/session-12/1.raw", observed_at_ns=approval.received_ns,
        )

    with connect(site.directory / "dynamic.sqlite3") as db:
        db.execute("DELETE FROM mr_mesh_link_current WHERE device_id=? AND address_id=? AND role=?",
                   (slot.target.device_id, slot.target.address_id, slot.target.role))
    view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static", "dynamic", "tasks", "history"))
    item = read_latest_native_mesh_history(
        view, operation="MR_MESH_LINK", device_id=slot.target.device_id, address_id=slot.target.address_id,
        role=slot.target.role, source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
    )
    assert item is not None and read_native_mr_mesh_current(
        view, device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
    ) is None

    @contextmanager
    def hold_site(*, exclusive=False):
        with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
            yield view, root, None

    @contextmanager
    def hold_local_source(_site):
        yield SimpleNamespace(source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id)

    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id), launch_id="a" * 32,
                              hold_site=hold_site, hold_local_source=hold_local_source)
    app = FastAPI()

    @app.middleware("http")
    async def desktop(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    install_native_mesh_latest(app, runtime, lease_active=view.active, verify_command=_verified_command)
    params = {
        "site_id": str(site.site_id), "requested_launch_id": runtime.launch_id,
        "device_id": str(slot.target.device_id), "address_id": str(slot.target.address_id),
        "role": slot.target.role,
    }
    with TestClient(app) as client:
        response = client.get("/api/v2/integer/history-index/mr-mesh/latest", params=params)
    assert response.status_code == 200, response.text
    assert response.json()["command"]["observations"]
    assert response.json()["current_projection"] == "MISSING_BACKFILL_REQUIRED"

    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        command = _verified_command(view, root, item)
    observations = tuple((
        row.get("peer_name"), row.get("peer_mac"), row.get("bssid"), row.get("interface"),
        row.get("reported_link_state"), row.get("rssi"), row.get("radio_mode"), row.get("reported_online_time"),
    ) for row in command["observations"])
    assert backfill_mr_mesh_current_from_verified_command(view, item, observations) == 2
    assert read_native_mr_mesh_current(
        view, device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
    ) is not None
    view.closed.set()


@pytest.mark.parametrize("native_mr", ["MR_CHANNEL_BUSY"], indirect=True)
def test_channel_busy_history_index_and_exact_raw_http_routes(native_mr, monkeypatch):
    from contextlib import contextmanager
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from netconsole.backend.v2_product_runtime_mr_history import install_runtime_mr_history
    from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task, transition_collection_task

    site, slot, _raw, _receipt, _events, confirm = native_mr
    payload = _CHANNEL_BUSY_RESPONSE
    approval = confirm(payload)
    with mesh._reserve_persistent_v2_collector(
        slot.reservation, approved_static_file_id=slot.static_file_id, approved_tasks_file_id=slot.tasks_file_id,
    ) as owned:
        admission = bind_existing_collection_task(
            owned, task_id=slot.task_id, session_id=slot.session_id, operation=slot.operation,
            source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id,
            device_id=slot.target.device_id, address_id=slot.target.address_id, role=slot.target.role,
        )
        transition_collection_task(owned, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    assert mesh.project_mr_mesh(approval) == 2

    launch = "a" * 32
    read_site = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static", "dynamic", "tasks", "history"))
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
    committed = read_collection_history_task(read_site, slot.task_id)
    assert committed is not None

    @contextmanager
    def hold_site(*, exclusive=False):
        with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
            yield read_site, root, None

    @contextmanager
    def hold_local_source(_site):
        yield SimpleNamespace(source_id=slot.target.source.source_id, generation_id=slot.target.source.generation_id)

    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=site.site_id), launch_id=launch,
                              hold_site=hold_site, hold_local_source=hold_local_source)
    app = FastAPI()

    @app.middleware("http")
    async def desktop(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    install_runtime_mr_history(app, runtime, lease_active=read_site.active)
    params = {
        "site_id": str(site.site_id), "requested_launch_id": launch,
        "device_id": str(slot.target.device_id), "address_id": str(slot.target.address_id), "role": slot.target.role,
        "from_ns": str(committed.observed_at_ns - 1), "before_ns": str(committed.observed_at_ns + 1),
    }
    with TestClient(app) as client:
        page_response = client.get("/api/v2/integer/history-index/mr-channel-busy", params=params)
        assert page_response.status_code == 200, page_response.text
        page = page_response.json()
        assert page["operation"] == "MR_CHANNEL_BUSY"
        assert page["evidence"] == "NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED"
        assert len(page["items"]) == 1
        item = page["items"][0]
        assert int(item["task_id"]) == slot.task_id
        assert item["observation_semantics"] == "OBSERVATION_ONLY"
        assert [row["radio"] for row in item["observations"]] == [2, 2]

        exact = {
            "site_id": params["site_id"],
            "requested_launch_id": launch,
            "device_id": params["device_id"],
            "address_id": params["address_id"],
            "role": params["role"],
            "session_id": str(slot.session_id),
            "receipt_sha256": item["raw_receipt_sha256"],
        }
        result_path = f"/api/v2/integer/history-index/mr-channel-busy/{slot.task_id}/result"
        result_response = client.get(result_path, params=exact)
        assert result_response.status_code == 200, result_response.text
        result = result_response.json()
        assert result["operation"] == "MR_CHANNEL_BUSY" and result["fact_count"] == 2
        assert [row["radio"] for row in result["command"]["observations"]] == [2, 2]

        raw_response = client.get(result_path + "/raw", params=exact)
        assert raw_response.status_code == 200 and raw_response.content == payload
        assert raw_response.headers["x-netconsole-raw-receipt-sha256"] == item["raw_receipt_sha256"]
        assert raw_response.headers["x-netconsole-raw-payload-sha256"] == sha256(payload).hexdigest()
        assert client.get(result_path + "/raw", params=exact | {"receipt_sha256": "f" * 64}).status_code == 403

        archive = client.get("/api/v2/integer/history-index/mr-channel-busy/archive", params=params | {"limit": 1})
        assert archive.status_code == 200, archive.text
        archived = archive.json()
        assert archived["operation"] == "MR_CHANNEL_BUSY"
        assert archived["evidence"] == "NATIVE_LOCAL_SOURCE_TASKS_INDEXED"
        assert archived["items"] == [{
            "site_id": site.site_id, "operation": "MR_CHANNEL_BUSY", "device_id": slot.target.device_id,
            "address_id": slot.target.address_id, "role": slot.target.role, "task_id": slot.task_id,
            "session_id": slot.session_id, "observed_at_ns": str(committed.observed_at_ns),
            "outcome": "OBSERVED", "fact_count": 2, "raw_receipt_sha256": item["raw_receipt_sha256"],
            "raw_locator": committed.raw_locator,
        }]
        assert archived["next_cursor"] is None
        assert client.get("/api/v2/integer/history-index/mr-channel-busy/archive", params=params | {
            "from_ns": "1", "before_ns": str(committed.observed_at_ns + 1),
        }).status_code == 400

        from base64 import b64decode
        from datetime import UTC, datetime, timedelta
        received = datetime.fromtimestamp(committed.observed_at_ns / 1_000_000_000, UTC)
        export_scope = {
            "site_id": str(site.site_id), "requested_launch_id": launch,
            "device_id": str(slot.target.device_id), "address_id": str(slot.target.address_id),
            "role": slot.target.role, "operation": "MR_CHANNEL_BUSY", "origin": "NATIVE_CAPTURE",
            "from_at": (received - timedelta(minutes=1)).isoformat(timespec="milliseconds"),
            "before_at": (received + timedelta(minutes=1)).isoformat(timespec="milliseconds"), "format": "json",
        }
        exported = client.get("/api/v2/integer/history-index/mesh-observation-export", params=export_scope)
        assert exported.status_code == 200, exported.text
        body = exported.json()
        exported_command, = body["items"]
        assert exported_command["operation"] == "MR_CHANNEL_BUSY"
        assert exported_command["outcome"] == "OBSERVED" and exported_command["fact_count"] == 2
        assert exported_command["raw_receipt_sha256"] == item["raw_receipt_sha256"]
        assert b64decode(exported_command["raw_payload_base64"]) == payload
        assert b64decode(exported_command["raw_receipt_base64"]) == b64decode(exported_command["original_receipt_base64"])
        assert body["summary"] == {"commands": 1, "observations": 2, "complete_selected_committed_range": True}
        explicit_archive = client.get("/api/v2/integer/history-index/mesh-observation-export",
                                      params=export_scope | {"include_raw_only": "true"})
        assert explicit_archive.status_code == 200, explicit_archive.text
        assert explicit_archive.json()["items"] == [exported_command]
        assert client.get("/api/v2/integer/history-index/mesh-observation-export", params=export_scope | {
            "origin": "MACHINE_RETURN",
        }).status_code == 409

    read_site.closed.set()
