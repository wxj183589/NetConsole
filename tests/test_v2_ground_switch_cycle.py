from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from functools import partial
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_switch_lldp as lldp_raw
from netconsole.application.rail_transit import v2_persistent_switch_port_capture as port_raw
from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.backend import v2_catalog_switch_parent_child_adapter as switch_adapter
from netconsole.backend import v2_ground_switch_cycle as ground
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_switch_cycle as switch_cycle_runtime
from netconsole.backend import v2_product_switch_lldp_approval as fixed_lldp
from netconsole.backend import v2_product_switch_ports_approval as fixed_ports
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.backend.v2_product_ssh_credentials import SshConfiguration
from netconsole.backend.v2_product_switch_cycle import read_ground_switch_round_evidence
from netconsole.backend.v2_product_switch_port_history import read_exact_switch_lldp_history, read_exact_switch_port_history
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories import v2_persistent_collection_tasks as collection
from netconsole.repositories.v2_ground_switch_dispatch_origins import (
    GroundSwitchDispatch,
    admit_ground_switch_dispatch,
    close_ground_switch_cycle,
    complete_ground_switch_round,
    create_ground_switch_cycle_origin,
    read_ground_switch_cycle_origin,
    read_ground_switch_dispatch_origins,
    start_ground_switch_round,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collector_source import require_unused_peer_stores
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, read_collection_history_task, read_collection_raw_evidence,
    read_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_device_import import preview_device_import
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from netconsole.repositories.v2_switch_collection_admission import require_switch_device_available
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_product_ssh_credentials import configured_store  # noqa: F401
from test_v2_runtime_metadata_write import admitted  # noqa: F401


_LLDP_OPERATION = "SWITCH_LLDP"
_PORT_OPERATION = "SWITCH_PORT_INVENTORY"


def _selection(operation, device, address):
    return {"operation": operation, "device_id": str(device), "address_id": str(address)}


def _use_native_fixture(monkeypatch):
    for module in (lldp_raw, fixed_lldp, port_raw, fixed_ports):
        if hasattr(module, "pin_persistent_windows_root"):
            monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        if hasattr(module, "_reserve_persistent_v2_collector"):
            monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    for module in (lldp_raw, port_raw, ports):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    for module in (lldp_raw, port_raw):
        original = module._publish_approved_empty_pair
        monkeypatch.setattr(module, "_publish_approved_empty_pair", lambda *args, _original=original, **kwargs: _original(
            *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
        ))


@pytest.mark.parametrize("invalid", [
    None, {}, [None],
    [{"operation": _LLDP_OPERATION, "device_id": 1, "address_id": "2"}],
    [_selection(_LLDP_OPERATION, "01", 2)],
    [_selection(_LLDP_OPERATION, 1, 2**63)],
    [_selection("AC_FIT_AP_RESOURCES", 1, 2)],
    [_selection(_LLDP_OPERATION, 1, 2) | {"address": "192.0.2.68"}],
    [_selection(_LLDP_OPERATION, 1, 2)] * 2,
    [_selection(_LLDP_OPERATION, 1, 2), _selection(_PORT_OPERATION, 1, 3)],
    [_selection(_LLDP_OPERATION, device, device + 2) for device in (1, 2, 3)],
    [_selection(_LLDP_OPERATION, 1, 2)] * 5,
])
def test_ground_switch_selection_rejects_unbounded_or_inexact_requests(invalid):
    with pytest.raises(ValueError):
        ground.parse_unattended_switch_targets(invalid)


def test_ground_switch_selection_keeps_input_order_and_full_integer_precision():
    assert ground.parse_unattended_switch_targets([]) == ()
    assert ground.parse_unattended_switch_targets([
        _selection(_PORT_OPERATION, 9007199254740993, 3), _selection(_LLDP_OPERATION, 9007199254740993, 3),
        _selection(_LLDP_OPERATION, 2, 4), _selection(_PORT_OPERATION, 2, 4),
    ]) == ((_PORT_OPERATION, 9007199254740993, 3), (_LLDP_OPERATION, 9007199254740993, 3),
           (_LLDP_OPERATION, 2, 4), (_PORT_OPERATION, 2, 4))


def test_ground_switch_cycle_reads_native_history_and_retries_exact_stop(ordinary, monkeypatch):  # noqa: F811
    f = ordinary
    device = f.site.register_device("Ground switch", kind="switch")
    primary = f.site.register_management_address(device, "PRIMARY", "192.0.2.68")
    address = f.site.register_management_address(device, "BACKUP", "192.0.2.69")
    pending_close = False
    exit_confirmed = False
    connections = []
    credential_status = []
    credential_resolve = []
    budget = ResourceBudget()

    _use_native_fixture(monkeypatch)
    port_outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    lldp_output = (_HEADER + _ROW + _END).decode()

    class Host:
        host = "192.0.2.69"

        def __init__(self, operation):
            self.operation = operation

        def send_command_timing(self, command, **_kwargs):
            return lldp_output if self.operation == _LLDP_OPERATION else port_outputs[command]

    @contextmanager
    def session(operation, slot, *, credential_provider, **_kwargs):
        assert slot.approved_address == Host.host
        assert credential_provider(slot).slot is slot
        connections.append((operation, slot.session_id))
        yield Host(operation)
        if pending_close and operation == _LLDP_OPERATION:
            raise HostFitApSshCloseUnconfirmed("synthetic SSH close pending", lambda: exit_confirmed)

    class Credentials:
        def __init__(self, runtime):
            assert runtime.enrollment == f.runtime.enrollment

        def status(self, selected_device, selected_address):
            credential_status.append((selected_device, selected_address))
            assert selected_device == device
            if selected_address == primary:
                return {"configured": False, "unreadable": False, "role": "PRIMARY", "address": "192.0.2.68"}
            assert selected_address == address
            return {"configured": True, "unreadable": False, "role": "BACKUP", "address": Host.host,
                    "scope_key": "synthetic-exact-scope"}

        def resolve(self, selected_device, selected_address, *, expected_scope):
            credential_resolve.append((selected_device, selected_address))
            assert (selected_device, selected_address, expected_scope) == (device, address, "synthetic-exact-scope")
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    monkeypatch.setattr(ground, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(switch_adapter, "ProductSshCredentialStore", Credentials)
    monkeypatch.setattr(fixed_lldp, "open_native_switch_ssh_session", partial(session, _LLDP_OPERATION))
    monkeypatch.setattr(fixed_ports, "open_native_switch_ssh_session", partial(session, _PORT_OPERATION))

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    lldp = ProductRuntimeSwitchLldpCoordinator(f.runtime, _LLDP_OPERATION, budget=budget, sample=sample)
    port = ProductRuntimeSwitchPortCoordinator(f.runtime, _PORT_OPERATION, budget=budget, sample=sample)
    parsed = ground.parse_unattended_switch_targets([_selection(_PORT_OPERATION, device, address),
                                                     _selection(_LLDP_OPERATION, device, address)])
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        service = CatalogSwitchCollectionService(view, scheduler, lldp_owner=lldp, port_owner=port)
        dispatches = []
        run = service._run

        def record_dispatch(owner, device_id, address_id, dispatch_id, *, connection_hold_stop):
            dispatches.append(dispatch_id)
            return run(owner, device_id, address_id, dispatch_id, connection_hold_stop=connection_hold_stop)

        monkeypatch.setattr(service, "_run", record_dispatch)
        with pytest.raises(PermissionError, match="current switch"):
            ground.reserve_ground_switch_cycle(service, f.runtime, ((_LLDP_OPERATION, f.ap, f.backup),))
        with pytest.raises(PermissionError, match="vendor"):
            ground.reserve_ground_switch_cycle(service, f.runtime, parsed)
        assert not credential_status
        write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
        before = {p: p.read_bytes() for p in f.site.directory.rglob("*") if p.is_file()}
        with pytest.raises(PermissionError, match="credential"):
            ground.reserve_ground_switch_cycle(service, f.runtime, ((_LLDP_OPERATION, device, primary),))
        assert {p: p.read_bytes() for p in f.site.directory.rglob("*") if p.is_file()} == before
        cycle = ground.reserve_ground_switch_cycle(service, f.runtime, parsed)
        assert {p: p.read_bytes() for p in f.site.directory.rglob("*") if p.is_file() and p.name != "tasks.sqlite3"} == {
            path: contents for path, contents in before.items() if path.name != "tasks.sqlite3"
        }
        with closing(f.site._open("tasks")) as db:
            assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
        assert credential_status == [(device, primary), (device, address)]
        assert not connections and not credential_resolve
        with pytest.raises(PermissionError, match="reserved"):
            service.prepare(_LLDP_OPERATION, device, primary, "d" * 32)
        first, fault = cycle.run_round()
        assert fault is None and first[0]["status"] == "COMPLETED"
        items = first[0]["items"]
        assert [(row["operation"], row["session_id"]) for row in items] == connections
        assert [row["outcome"] for row in items] == ["OBSERVED", "OBSERVED"]
        assert all((row["device_id"], row["address_id"], row["role"]) == (device, address, "BACKUP") for row in items)
        for row, reader in zip(items, (read_exact_switch_port_history, read_exact_switch_lldp_history), strict=True):
            evidence = reader(f.runtime, row["task_id"], row["session_id"], row["raw_receipt_sha256"])
            assert evidence["captured_address"] == Host.host and len(evidence["items"]) == row["fact_count"]
        assert len(connections) == 2

        pending_close = True
        failed, fault = cycle.run_round()
        assert fault == "SWITCH_ROUND_UNCONFIRMED" and failed[0]["status"] == "UNCONFIRMED"
        retained = failed[0]["items"]
        assert len(retained) == 1 and retained[0]["outcome"] == "OBSERVED"
        assert (retained[0]["operation"], retained[0]["session_id"]) == connections[2]
        assert cycle.stop() is False
        with pytest.raises(RuntimeError, match="occupied"):
            service.reserve_cycle(parsed)
        original = cycle._cycle._attempt.admission
        with f.runtime.hold_site() as (site, _, __):
            prior_task = read_collection_task(site, original.task_id)
            prior_history = read_collection_history_task(site, original.task_id)
            assert prior_task.state == prior_history.outcome == "DRAIN_UNCONFIRMED"
            assert prior_history.raw_receipt_sha256
        cold = admission.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
        cold_lldp = ProductRuntimeSwitchLldpCoordinator(cold, _LLDP_OPERATION, budget=budget, sample=sample)
        cold_ports = ProductRuntimeSwitchPortCoordinator(cold, _PORT_OPERATION, budget=budget, sample=sample)
        cold_service = CatalogSwitchCollectionService(view, scheduler, lldp_owner=cold_lldp, port_owner=cold_ports)
        round_scope = {"launch_id": f.runtime.launch_id, "cycle_id": cycle.cycle_id}
        assert read_ground_switch_round_evidence(cold, **{**round_scope, "launch_id": cold.launch_id}, round_number=1) == ()
        assert read_ground_switch_round_evidence(cold, **{**round_scope, "cycle_id": "0" * 32}, round_number=1) == ()
        assert read_ground_switch_round_evidence(cold, **round_scope, round_number=3) == ()
        cold_first = read_ground_switch_round_evidence(cold, **round_scope, round_number=1)
        cold_second = read_ground_switch_round_evidence(cold, **round_scope, round_number=2)
        assert [evidence.outcome for _, evidence in cold_first] == ["OBSERVED", "OBSERVED"]
        assert [evidence.outcome for _, evidence in cold_second] == ["OBSERVED", "DRAIN_UNCONFIRMED"]
        assert cold_second[1][0].admission == original
        dispatch_ids = []
        for round_number, entries, expected_connections in ((1, cold_first, connections[:2]), (2, cold_second, connections[2:])):
            for position, ((origin, evidence), (operation, session_id)) in enumerate(zip(entries, expected_connections, strict=True), 1):
                assert (origin.launch_id, origin.dispatch.cycle_id, origin.dispatch.round_number, origin.dispatch.position) == (
                    f.runtime.launch_id, cycle.cycle_id, round_number, position,
                )
                dispatch_ids.append(origin.dispatch.dispatch_id)
                assert (evidence.operation, evidence.session_id, origin.address) == (operation, session_id, Host.host)
                assert (origin.admission.task_id, origin.admission.source_id, origin.admission.generation_id) == (
                    evidence.task_id, evidence.source_id, evidence.generation_id,
                )
        assert dispatch_ids == dispatches and len(set(dispatch_ids)) == 4
        with pytest.raises(RuntimeError, match="confirmed drain"):
            ground.reserve_ground_switch_cycle(cold_service, cold, ((_PORT_OPERATION, device, primary),))
        with pytest.raises(RuntimeError, match="confirmed drain"):
            cold_service.prepare(_PORT_OPERATION, device, primary, "f" * 32)
        with pytest.raises(RuntimeError, match="confirmed drain"):
            cold_service.prepare(_LLDP_OPERATION, device, address, "d" * 32)
        with cold.hold_site() as (site, _, __):
            assert read_collection_task(site, original.task_id) == prior_task
            assert read_collection_history_task(site, original.task_id) == prior_history
        assert len(connections) == 4
        exit_confirmed = True

        def fail_close(*_args):
            raise RuntimeError("synthetic interruption before sealing the original cycle")

        with monkeypatch.context() as patch:
            patch.setattr(switch_cycle_runtime, "close_ground_switch_cycle", fail_close)
            assert cycle.stop() is False
            with pytest.raises(RuntimeError, match="occupied"):
                service.reserve_cycle(parsed)
            with cold.hold_site() as (site, _, __):
                open_cycle = read_ground_switch_cycle_origin(site, **round_scope)
            assert (open_cycle.rounds_started, open_cycle.rounds_completed, open_cycle.closed_at_ns) == (2, 1, None)
        assert cycle.stop() is True
        with cold.hold_site() as (site, _, __):
            closed_cycle = read_ground_switch_cycle_origin(site, **round_scope)
        assert (closed_cycle.rounds_started, closed_cycle.rounds_completed) == (2, 1)
        assert closed_cycle.closed_at_ns is not None
        recovered = cycle.last_round_items()
        assert recovered[0] == retained[0] and len(recovered) == 2
        assert (recovered[1]["operation"], recovered[1]["session_id"]) == connections[3]
        assert recovered[1]["outcome"] == "FAILED"
        with f.runtime.hold_site() as (site, _, __):
            indexed, raw, _ = read_collection_raw_evidence(site, recovered[1]["task_id"])
        assert indexed.raw_receipt_sha256 == recovered[1]["raw_receipt_sha256"] and raw
        closed_round = read_ground_switch_round_evidence(cold, **round_scope, round_number=2)
        assert closed_round[0] == cold_second[0]
        assert closed_round[1][0] == cold_second[1][0]
        assert (closed_round[1][1].outcome, closed_round[1][1].raw_receipt_sha256) == ("FAILED", indexed.raw_receipt_sha256)
        successor = ground.reserve_ground_switch_cycle(cold_service, cold, parsed)
        assert successor.cycle_id != cycle.cycle_id
        assert cycle.stop() is True
        with pytest.raises(PermissionError, match="reserved"):
            cold_service.prepare(_LLDP_OPERATION, device, address, "e" * 32)
        assert successor.stop() is True
        assert len(connections) == 4

        unused = f.site.register_device("Unused switch", kind="switch")
        f.site.register_management_address(unused, "PRIMARY", "192.0.2.79")
        with pytest.raises(ValueError, match="requires no collection evidence"):
            f.site.save_device("Unused switch", device_id=unused, kind="switch",
                               primary_address="192.0.2.80", backup_address=None)
        with pytest.raises(ValueError, match="collector source registration"):
            require_unused_peer_stores(f.site.directory, f.site.site_id)

        with closing(f.site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE ground_switch_dispatch_origins SET generation_id=generation_id+1 WHERE task_id=?",
                       (original.task_id,))
        with pytest.raises(PermissionError, match="differs from its original Task and Session"):
            read_ground_switch_round_evidence(cold, **round_scope, round_number=2)
        with closing(f.site._open("tasks", writable=True)) as db, db:
            db.execute("UPDATE ground_switch_dispatch_origins SET generation_id=? WHERE task_id=?",
                       (original.generation_id, original.task_id))
            db.execute("UPDATE ground_switch_dispatch_origins SET address=? WHERE task_id=?", ("192.0.2.98", original.task_id))
        with pytest.raises(PermissionError, match="differs from its original cycle selection"):
            read_ground_switch_round_evidence(cold, **round_scope, round_number=2)
        with closing(f.site._open("tasks", writable=True)) as db, db:
            db.execute("CREATE INDEX invalid_switch_origin_index ON ground_switch_dispatch_origins(address)")
        with pytest.raises(ValueError, match="origin schema has unexpected objects"):
            read_ground_switch_round_evidence(cold, **round_scope, round_number=2)


@pytest.mark.parametrize("release_reader", [True, False], ids=["short-reader", "reader-timeout"])
def test_ground_switch_round_commit_with_overlapping_tasks_reader(ordinary, monkeypatch, release_reader):  # noqa: F811
    f = ordinary
    device = f.site.register_device("Ground switch", kind="switch")
    address = f.site.register_management_address(device, "PRIMARY", "192.0.2.68")
    with f.runtime.hold_site() as (site, _, __), f.runtime.hold_local_source(site) as source:
        selection = {"device_id": device, "address_id": address, "role": "PRIMARY", "address": "192.0.2.68"}
        exact = {"launch_id": f.runtime.launch_id, "cycle_id": "a" * 32}
        origin = create_ground_switch_cycle_origin(
            site, **exact, source_id=source.source_id, generation_id=source.generation_id,
            targets=[selection | {"operation": _LLDP_OPERATION}],
        )
        open_round = start_ground_switch_round(site, origin)
        target = SimpleNamespace(kind="switch", source_id=source.source_id, generation_id=source.generation_id, **selection)
        dispatch = GroundSwitchDispatch(origin.cycle_id, 1, 1, "b" * 32)
        admitted = admit_ground_switch_dispatch(site, launch_id=origin.launch_id, dispatch=dispatch,
                                               operation=_LLDP_OPERATION, target=target, require_cycle_origin=True)
        members = ((admitted.task_id, admitted.session_id),)
        busy = Event()
        commit = collection._commit_collection_transaction

        class CommitObserver:
            def __init__(self, db):
                self.db = db

            @property
            def in_transaction(self):
                return self.db.in_transaction

            def execute(self, sql):
                try:
                    return self.db.execute(sql)
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                        busy.set()
                    raise

        def trace_commit(db, view, scope, *, wait_for_readers):
            return commit(CommitObserver(db), view, scope, wait_for_readers=wait_for_readers)

        tasks_uri = (site.directory / "tasks.sqlite3").as_uri() + "?mode=ro"
        with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as worker:
            patch.setattr(collection, "_commit_collection_transaction", trace_commit)
            with closing(sqlite3.connect(tasks_uri, uri=True, isolation_level=None)) as reader:
                reader.execute("BEGIN")
                assert reader.execute("SELECT task_id FROM tasks").fetchall() == [(admitted.task_id,)]
                closing_round = worker.submit(complete_ground_switch_round, site, open_round, members)
                assert busy.wait(3), closing_round.exception(timeout=1)
                if not release_reader:
                    with pytest.raises(sqlite3.OperationalError) as blocked:
                        closing_round.result(timeout=2)
                    assert blocked.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
                    assert reader.execute("SELECT rounds_completed FROM ground_switch_cycle_origins").fetchone() == (0,)
            if release_reader:
                completed = closing_round.result(timeout=2)
            else:
                assert read_ground_switch_cycle_origin(site, **exact) == open_round
                with pytest.raises(PermissionError, match="round members differ"):
                    complete_ground_switch_round(site, open_round, ())
                completed = complete_ground_switch_round(site, open_round, members)
        sealed = close_ground_switch_cycle(site, completed)
        assert read_ground_switch_cycle_origin(site, **exact) == sealed
        assert (sealed.rounds_started, sealed.rounds_completed) == (1, 1) and sealed.closed_at_ns is not None
        retained, = read_ground_switch_dispatch_origins(site, **exact, round_number=1)
        assert (retained.dispatch, retained.admission) == (dispatch, admitted)
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT task_id FROM tasks").fetchall() == [(admitted.task_id,)]
            assert db.execute("SELECT session_id FROM sessions").fetchall() == [(admitted.session_id,)]


def test_switch_admission_blocks_unfinished_same_source_device(ordinary):  # noqa: F811
    f = ordinary
    device = f.site.register_device("Orphaned switch", kind="switch")
    address = f.site.register_management_address(device, "PRIMARY", "192.0.2.69")
    with f.runtime.hold_site() as (site, _, __), f.runtime.hold_local_source(site) as local:
        scope = {"source_id": local.source_id, "generation_id": local.generation_id, "device_id": device}
        original = admit_collection_task(site, operation=_PORT_OPERATION, session_id=None, address_id=address,
                                         role="PRIMARY", **scope)
        for current, following in (("ADMITTED", "DISPATCH_CLAIMED"), ("DISPATCH_CLAIMED", "RUNNING")):
            with pytest.raises(RuntimeError, match="confirmed drain"):
                require_switch_device_available(site, **scope)
            transition_collection_task(site, original, expected=current, state=following)
        with pytest.raises(RuntimeError, match="confirmed drain"):
            require_switch_device_available(site, **scope)
        require_switch_device_available(site, **{**scope, "device_id": f.ap})
        require_switch_device_available(site, **{**scope, "source_id": local.source_id + 1})
        require_switch_device_available(site, **{**scope, "generation_id": local.generation_id + 1})
        assert read_collection_task(site, original.task_id).state == "RUNNING"
        assert read_collection_history_task(site, original.task_id) is None
        finish_collection_task(site, original, outcome="FAILED", error_code="SYNTHETIC_CONFIRMED_FAILURE")
        require_switch_device_available(site, **scope)


@pytest.mark.parametrize("operation", [_LLDP_OPERATION, _PORT_OPERATION])
@pytest.mark.parametrize("correct_during_prepare", [False, True])
def test_ground_switch_cycle_rejects_same_id_address_correction(
    admitted, configured_store, monkeypatch, operation, correct_during_prepare,  # noqa: F811
):
    runtime = admitted.owner
    device, address = admitted.device, 1
    before_ip, corrected_ip = "192.0.2.1", "192.0.2.4"
    config = SshConfiguration(22, "synthetic-user", "synthetic-secret")
    monkeypatch.setattr(local_source, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    monkeypatch.setattr(admission, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    _use_native_fixture(monkeypatch)
    connections = []
    port_outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))

    class Host:
        host = corrected_ip

        def send_command_timing(self, command, **_kwargs):
            return (_HEADER + _ROW + _END).decode() if operation == _LLDP_OPERATION else port_outputs[command]

    @contextmanager
    def session(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot).slot is slot
        connections.append(slot.approved_address)
        yield Host()

    monkeypatch.setattr(fixed_lldp, "open_native_switch_ssh_session", session)
    monkeypatch.setattr(fixed_ports, "open_native_switch_ssh_session", session)

    def configure(site):
        anchor = site.save_device("source anchor", kind="switch", org_id=admitted.line, primary_address="192.0.2.2")
        with closing(site._open("static")) as db:
            anchor_address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (anchor,)).fetchone()
        write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
        return anchor, anchor_address

    with runtime.metadata_writer().open(runtime=runtime) as writer:
        anchor, anchor_address = writer.mutate(configure, device_metadata=True)
    runtime.register_local_source(anchor, anchor_address)
    configured_store.save(device, address, config)
    original_scope = configured_store.status(device, address)["scope_key"]

    def correct_address():
        source = f"名称\t类型\t主地址\t备用地址\nbefore\tswitch\t{corrected_ip}\t\n"
        destination = (admitted.line, "line", "line", None)
        with runtime.hold_site() as (site, _, __):
            prepared = preview_device_import(site, source, destination, "DEVICE_NAME", "UPDATE_ONLY")
        issue, = prepared["errors"]
        assert "requires no collection evidence" in issue["message"]
        # Exercise the dispatch fence against an externally altered Static store.
        with closing(admitted.site._open("static", writable=True)) as db, db:
            db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", (corrected_ip, address))
        target = runtime.preview_target(device, address)
        assert (target.device_id, target.address_id, target.address, target.role) == (device, address, corrected_ip, "PRIMARY")
        status = configured_store.status(device, address)
        assert not status["configured"] and status["unreadable"] and status["scope_key"] != original_scope
        with pytest.raises(PermissionError, match="scope changed"):
            configured_store.resolve(device, address, expected_scope=original_scope)
        configured_store.save(device, address, config, replace_existing=True, expected_scope=status["scope_key"])
        assert configured_store.status(device, address)["configured"]

    budget = ResourceBudget()

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    lldp = ProductRuntimeSwitchLldpCoordinator(runtime, _LLDP_OPERATION, budget=budget, sample=sample)
    port = ProductRuntimeSwitchPortCoordinator(runtime, _PORT_OPERATION, budget=budget, sample=sample)
    view = _ReadOnlySite(admitted.site.directory, admitted.site.site_id, Event(), domains=("static",))
    selected = ((operation, device, address),)
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        service = CatalogSwitchCollectionService(view, scheduler, lldp_owner=lldp, port_owner=port)
        assert runtime.preview_target(device, address).address == before_ip
        cycle = ground.reserve_ground_switch_cycle(service, runtime, selected)
        raw_before = tuple((admitted.site.directory / "raw").rglob("*"))
        if not correct_during_prepare:
            correct_address()
        with monkeypatch.context() as patch:
            if correct_during_prepare:
                allocate = runtime.allocate_target

                def correct_before_binding(*args, **kwargs):
                    correct_address()
                    return allocate(*args, **kwargs)

                patch.setattr(runtime, "allocate_target", correct_before_binding)
            results, fault = cycle.run_round()
        assert not connections
        with runtime.hold_site() as (site, _, __), closing(site._open("static")) as db:
            assert db.execute("SELECT 1 FROM source_device_bindings WHERE device_id=?", (device,)).fetchone() is None
        with closing(admitted.site._open("tasks")) as db:
            assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM sqlite_schema WHERE name='ground_switch_dispatch_origins'").fetchone() == (0,)
            assert db.execute(
                "SELECT rounds_started,rounds_completed,closed_at_ns FROM ground_switch_cycle_origins WHERE cycle_id=?",
                (cycle.cycle_id,),
            ).fetchone() == (1, 0, None)
        assert tuple((admitted.site.directory / "raw").rglob("*")) == raw_before
        assert fault == "SWITCH_ROUND_UNCONFIRMED"
        assert results == [{"owner": "switch_collection", "status": "UNCONFIRMED", "items": []}]
        with pytest.raises(RuntimeError, match="occupied"):
            ground.reserve_ground_switch_cycle(service, runtime, selected)
        assert cycle.stop() is True
        successor = ground.reserve_ground_switch_cycle(service, runtime, selected)
        assert cycle.stop() is True
        renewed, fault = successor.run_round()
        assert fault is None and renewed[0]["status"] == "COMPLETED"
        assert connections == [corrected_ip]
        assert successor.stop() is True
