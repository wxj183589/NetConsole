from contextlib import contextmanager, nullcontext
from sqlite3 import connect
from types import SimpleNamespace
from threading import Event

import pytest

from netconsole.backend.v2_catalog_switch_parent_child_adapter import (
    CatalogSwitchParentChildAdapter, ParentChildEvidence, ParentChildUnresolved, PreparedSwitchChild,
)
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend import v2_product_runtime_admission as runtime_admission
from netconsole.backend import v2_product_switch_lldp_approval as switch_lldp_owner
from netconsole.backend import v2_product_switch_ports_approval as switch_port_owner
from netconsole.application.rail_transit import v2_persistent_switch_lldp as switch_lldp_raw
from netconsole.application.rail_transit import v2_persistent_switch_port_capture as switch_port_raw
from netconsole.application.rail_transit import v2_persistent_switch_ports as switch_port_protocol
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401

_SWITCH_SCOPE = SimpleNamespace(targets=(SimpleNamespace(device_id="21", kind="switch", organization_id=None),))
_SWITCH_IDENTITY = SimpleNamespace(child_kind="SWITCH_LLDP", target_id=21)


@contextmanager
def _hold_switch_site():
    def open_static(domain):
        assert domain == "static"
        db = connect(":memory:")
        db.execute("CREATE TABLE devices(device_id INTEGER, kind TEXT, retired INTEGER, org_id INTEGER)")
        db.execute("INSERT INTO devices VALUES (21, 'switch', 0, NULL)")
        return db

    yield SimpleNamespace(transaction_guard=nullcontext, _open=open_static), None, None


class _Owner:
    def __init__(self, operation, device_id=21, address_id=31, task_id=101, session_id=102,
                 task_state="COMPLETED", unattended_state="ATTEMPTED"):
        self._admission = SimpleNamespace(
            task_id=task_id, session_id=session_id, operation=operation, source_id=3, generation_id=4,
            device_id=device_id, address_id=address_id, role="PRIMARY",
        )
        self.pending = SimpleNamespace(scope={"switch_id": str(device_id)})
        self._stop = Event()
        self._task_state = task_state
        self.unattended_state = unattended_state

    def _drain_admission(self):
        return self._admission

    def task_snapshot(self):
        task = self._admission
        return {"status": "READ", "tasks": [{"task_id": str(task.task_id), "session_id": str(task.session_id),
                                                "state": self._task_state}]}


class _Coordinator:
    def __init__(self, operation):
        self.operation = operation
        self._admission = SimpleNamespace(hold_site=_hold_switch_site)
        self.owner = _Owner(operation)
        self.prepared = None
        self.provided = None
        self.cancelled = None

    def prepare_parent_child_target(self, **kwargs):
        admission = kwargs["admit"](3, 4)
        assert admission.child_ref == kwargs["child_ref"]
        self.prepared = SimpleNamespace(
            request_id=kwargs["request_id"], owner=self.owner, device_id=21, address_id=31,
        )
        return self.prepared

    def provide(self, *args):
        self.provided = args

    def cancel_exact_task(self, scheduler, task_id, session_id):
        self.cancelled = (scheduler, task_id, session_id)
        return {"drain": "DRAINED"}


class _Service:
    def __init__(self):
        self.scheduler = object()
        self.owners = {name: _Coordinator(name) for name in ("SWITCH_LLDP", "SWITCH_PORT_INVENTORY")}
        self.runs = []

    def _owner(self, operation):
        return self.owners[operation]

    def _run(self, owner, *args, connection_hold_stop, admission_active, prepare_connection):
        assert connection_hold_stop is owner.owner._stop and admission_active()
        prepare_connection()
        self.runs.append((owner.operation, *args))


class _Admission:
    child_ref = "c" * 64
    admission = SimpleNamespace(
        task_id=101, session_id=102, operation="SWITCH_LLDP", source_id=3, generation_id=4,
        device_id=21, address_id=31, role="PRIMARY",
    )


def test_prepare_keeps_atomic_admission_and_exact_owner_identity():
    service = _Service()
    adapter = CatalogSwitchParentChildAdapter(service)
    calls = []
    prepared = adapter.prepare_parent_child_target(
        parent_task_id=9, child_ref="c" * 64, scope=_SWITCH_SCOPE,
        identity=_SWITCH_IDENTITY, request_id="a" * 32,
        admit=lambda source, generation: calls.append((source, generation)) or _Admission(),
    )
    assert calls == [(3, 4)]
    assert type(prepared) is PreparedSwitchChild
    assert (prepared.parent_task_id, prepared.child_ref, prepared.operation) == (9, "c" * 64, "SWITCH_LLDP")


def test_dispatch_uses_exact_saved_credential_and_original_switch_owner(monkeypatch):
    service = _Service()
    adapter = CatalogSwitchParentChildAdapter(service)
    prepared = adapter.prepare_parent_child_target(
        parent_task_id=9, child_ref="c" * 64, scope=_SWITCH_SCOPE,
        identity=_SWITCH_IDENTITY, request_id="a" * 32,
        admit=lambda source, generation: _Admission(),
    )

    class _Credentials:
        def __init__(self, runtime):
            assert runtime is service.owners["SWITCH_LLDP"]._admission

        def status(self, device, address):
            assert (device, address) == (21, 31)
            return {"configured": True, "unreadable": False, "role": "PRIMARY", "scope_key": "scope"}

        def resolve(self, device, address, *, expected_scope):
            assert expected_scope == "scope"
            return SimpleNamespace(port=22, username="u", password="p")

    monkeypatch.setattr(
        "netconsole.backend.v2_catalog_switch_parent_child_adapter.ProductSshCredentialStore", _Credentials,
    )
    evidence = ParentChildEvidence(101, 102, "SWITCH_LLDP", 3, 4, 21, 31, "PRIMARY", "OBSERVED", 1, "d" * 64, ())
    monkeypatch.setattr(adapter, "read_parent_child", lambda task, session: evidence)
    assert adapter.dispatch_parent_child(prepared) == evidence
    assert service.owners["SWITCH_LLDP"].provided[1:] == ({"switch_id": "21"}, 22, "u", "p")
    assert service.runs == [("SWITCH_LLDP", 21, 31, "a" * 32)]
    with pytest.raises(PermissionError, match="identity changed"):
        adapter.dispatch_parent_child(PreparedSwitchChild(
            9, "c" * 64, "SWITCH_LLDP", "b" * 32, 21, 31, prepared.coordinator, prepared.owner,
        ))


def test_cancel_requires_exact_prepared_task_and_confirms_native_drain():
    service = _Service()
    adapter = CatalogSwitchParentChildAdapter(service)
    adapter.prepare_parent_child_target(
        parent_task_id=9, child_ref="c" * 64, scope=_SWITCH_SCOPE,
        identity=_SWITCH_IDENTITY, request_id="a" * 32,
        admit=lambda source, generation: _Admission(),
    )
    assert adapter.cancel_parent_child(101, 102) is True
    assert service.owners["SWITCH_LLDP"].cancelled == (service.scheduler, 101, 102)
    assert adapter.cancel_parent_child(999, 1000) is False


def test_cancel_after_reaping_requires_exact_terminal_persisted_evidence(monkeypatch):
    adapter = CatalogSwitchParentChildAdapter(_Service())
    monkeypatch.setattr(
        adapter, "read_parent_child",
        lambda task, session: ParentChildUnresolved(task, session, "RUNNING", "History evidence unavailable"),
    )
    assert adapter.cancel_parent_child(101, 102) is False

    def terminal_evidence(outcome):
        return ParentChildEvidence(
            101, 102, "SWITCH_LLDP", 3, 4, 21, 31, "PRIMARY", outcome,
            0 if outcome == "OBSERVED" else None,
            "d" * 64 if outcome in {"OBSERVED", "RAW_ONLY"} else None, (),
        )

    for outcome in ("OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"):
        terminal = terminal_evidence(outcome)
        monkeypatch.setattr(
            adapter, "read_parent_child", lambda task, session, terminal=terminal: terminal,
        )
        assert adapter.cancel_parent_child(101, 102) is True
    monkeypatch.setattr(adapter, "read_parent_child", lambda task, session: (_ for _ in ()).throw(PermissionError("scope unavailable")))
    assert adapter.cancel_parent_child(101, 102) is False
def test_parent_adapter_prunes_only_terminal_bindings_at_bounded_capacity():
    from netconsole.backend.v2_catalog_switch_parent_child_adapter import _MAX_RETAINED_BINDINGS

    service = _Service()
    adapter = CatalogSwitchParentChildAdapter(service)
    terminal_key = (500, 501)
    active_key = (502, 503)
    for index in range(_MAX_RETAINED_BINDINGS):
        key = terminal_key if index == 0 else (1000 + index, 2000 + index)
        state = "COMPLETED" if index == 0 else "RUNNING"
        owner = _Owner("SWITCH_LLDP", task_id=key[0], session_id=key[1], task_state=state,
                       unattended_state="ATTEMPTED" if index == 0 else "BUSY")
        adapter._prepared[key] = PreparedSwitchChild(
            9, "c" * 64, "SWITCH_LLDP", f"{index:032x}", 21, 31, service.owners["SWITCH_LLDP"], owner,
        )
        if index == 1:
            active_key = key

    prepared = adapter.prepare_parent_child_target(
        parent_task_id=9, child_ref="c" * 64, scope=_SWITCH_SCOPE,
        identity=_SWITCH_IDENTITY, request_id="e" * 32,
        admit=lambda source, generation: _Admission(),
    )
    assert prepared.child_ref == "c" * 64
    assert terminal_key not in adapter._prepared
    assert active_key in adapter._prepared
    assert len(adapter._prepared) == _MAX_RETAINED_BINDINGS


@pytest.mark.parametrize(
    ("operation", "coordinator_type"),
    [("SWITCH_LLDP", ProductRuntimeSwitchLldpCoordinator),
     ("SWITCH_PORT_INVENTORY", ProductRuntimeSwitchPortCoordinator)],
)
def test_runtime_switch_coordinator_preparation_binds_parent_admission(ordinary, operation, coordinator_type):  # noqa: F811
    f = ordinary
    device = f.site.register_device(f"parent {operation}", kind="switch")
    address = f.site.register_management_address(device, "BACKUP", "192.0.2.199")
    write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    budget = ResourceBudget()
    coordinator = coordinator_type(f.runtime, operation, budget=budget, sample=lambda: ResourceSample(0))
    scope = SimpleNamespace(
        site_id=str(f.site.site_id), address_role="BACKUP",
        targets=(SimpleNamespace(
            device_id=str(device), kind="switch", organization_id=None,
            ready=True,
            addresses=(SimpleNamespace(address_id=str(address), role="BACKUP", address="192.0.2.199"),),
        ),),
    )
    identity = SimpleNamespace(
        child_kind=operation, scope_target_id=device, target_id=device, address_id=address, address_role="BACKUP",
    )

    def admit(source_id, generation_id):
        from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task
        with f.runtime.hold_site() as (site, _, __):
            native = admit_collection_task(
                site, operation=operation, session_id=None, source_id=source_id, generation_id=generation_id,
                device_id=device, address_id=address, role="BACKUP",
            )
        return SimpleNamespace(child_ref="e" * 64, admission=native)

    service = _Service()
    service.owners[operation] = coordinator
    adapter = CatalogSwitchParentChildAdapter(service)
    prepared = adapter.prepare_parent_child_target(
        parent_task_id=5, child_ref="e" * 64, scope=scope, identity=identity, request_id="f" * 32, admit=admit,
    )
    assert prepared.owner._drain_admission().operation == operation
    evidence = adapter.cancel_unstarted_parent_child(
        prepared.owner._drain_admission().task_id, prepared.owner._drain_admission().session_id,
    )
    assert evidence.outcome == "CANCELLED"
    assert (evidence.operation, evidence.device_id, evidence.address_id, evidence.role) == (operation, device, address, "BACKUP")


def test_switch_cycle_reservation_is_checked_before_manual_or_parent_allocation(ordinary, monkeypatch):  # noqa: F811
    from contextlib import closing
    from io import StringIO
    import json

    from netconsole.application.rail_transit.v2_frozen_static_scope import capture_frozen_static_scope
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
    from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
    from netconsole.backend.v2_product_trackside_optical_parent import TracksideOpticalChildKind, TracksideOpticalParentService
    from netconsole.repositories import v2_parent_child_journal as journal

    f = ordinary
    device = f.site.register_device("cycle switch", kind="switch")
    address = f.site.register_management_address(device, "PRIMARY", "192.0.2.198")
    backup = f.site.register_management_address(device, "BACKUP", "192.0.2.197")
    independent = f.site.register_device("independent switch", kind="switch")
    independent_address = f.site.register_management_address(independent, "PRIMARY", "192.0.2.196")
    scope = capture_frozen_static_scope(f.site, address_role="PRIMARY")
    write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    write_device_metadata(f.site, independent, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    budget = ResourceBudget()
    lldp = ProductRuntimeSwitchLldpCoordinator(f.runtime, "SWITCH_LLDP", budget=budget, sample=lambda: ResourceSample(0))
    ports = ProductRuntimeSwitchPortCoordinator(f.runtime, "SWITCH_PORT_INVENTORY", budget=budget, sample=lambda: ResourceSample(0))
    switch_kind = TracksideOpticalChildKind.SWITCH_PORT_INVENTORY
    child = journal.ParentChildIdentity(switch_kind.value, device, device, None, address, "PRIMARY")
    selection = (("SWITCH_LLDP", device, address),)
    provisions = []
    provision = runtime_admission.provision_finite_raw

    def record_provision(*args, **kwargs):
        provisions.append(kwargs["session_id"])
        return provision(*args, **kwargs)

    monkeypatch.setattr(runtime_admission, "provision_finite_raw", record_provision)
    with open_catalog_collection_scheduler() as scheduler, f.runtime.hold_site() as (site, _, __):
        service = CatalogSwitchCollectionService(site, scheduler, lldp_owner=lldp, port_owner=ports)
        adapter = CatalogSwitchParentChildAdapter(service)
        parent_service = TracksideOpticalParentService(journal, {switch_kind: adapter})

        def desktop_prepare(token):
            result = StringIO()
            message = {
                "command": "prepare-runtime-collection", "request_id": token, "operation": "switch-port-inventory",
                "site_id": str(site.site_id), "launch_id": f.launch, "device_id": str(device), "address_id": str(address),
            }
            assert runtime_finite_private_command(
                message, coordinators={"SWITCH_PORT_INVENTORY": ports}, site_id=site.site_id, launch_id=f.launch,
                running=lambda: True, output=result,
            )
            return json.loads(result.getvalue())["status"]

        assert desktop_prepare("1" * 32) == "prepared"
        with pytest.raises(RuntimeError, match="occupied"):
            service.reserve_cycle(selection)
        assert service.cancel("SWITCH_PORT_INVENTORY", device, address, "1" * 32)["drain"] == "DRAINED"

        with pytest.raises(ValueError, match="distinct operations"):
            service.reserve_cycle((*selection, *selection))
        with pytest.raises(ValueError, match="one address"):
            service.reserve_cycle((*selection, ("SWITCH_PORT_INVENTORY", device, backup)))
        with pytest.raises(ValueError, match="two devices"):
            service.reserve_cycle((*selection, ("SWITCH_LLDP", independent, independent_address), ("SWITCH_LLDP", 999, 999)))
        cycle = service.reserve_cycle(selection)
        with pytest.raises(RuntimeError, match="occupied"):
            service.reserve_cycle(selection)
        with pytest.raises(PermissionError, match="reserved"):
            service.prepare("SWITCH_PORT_INVENTORY", device, address, "2" * 32)
        assert desktop_prepare("2" * 32) == "failed"
        parent = parent_service.create(site, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="3" * 32,
                                       scope=scope, children=(child,))
        settled, evidence = parent_service.start_pending(site, parent, scope, request_id_factory=lambda: "4" * 32)
        assert (settled.aggregate_state, evidence) == ("FAILED", ())
        assert journal.read_parent_children(site, parent.parent_task_id)[0].latest_attempt is None
        with closing(site._open("tasks")) as tasks:
            assert tasks.execute("SELECT operation FROM collection_admissions").fetchall() == [("SWITCH_PORT_INVENTORY",)]
        assert len(provisions) == 1

        service.prepare("SWITCH_PORT_INVENTORY", independent, independent_address, "7" * 32)
        assert service.cancel("SWITCH_PORT_INVENTORY", independent, independent_address, "7" * 32)["drain"] == "DRAINED"
        assert cycle.stop() is True
        parent = parent_service.create(site, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="5" * 32,
                                       scope=scope, children=(child,))

        def stop_prepared(prepared, *, stop_requested):
            with pytest.raises(RuntimeError, match="occupied"):
                service.reserve_cycle(selection)
            admission = prepared.owner._drain_admission()
            return adapter.cancel_unstarted_parent_child(admission.task_id, admission.session_id)

        monkeypatch.setattr(adapter, "dispatch_parent_child", stop_prepared)
        settled, evidence = parent_service.start_pending(site, parent, scope, request_id_factory=lambda: "6" * 32)
        assert settled.aggregate_state == "CANCELLED" and len(evidence) == 1
        assert len(provisions) == 3
        assert service.reserve_cycle(selection).stop() is True


@pytest.mark.parametrize("fixed_operation", ["SWITCH_LLDP", "SWITCH_PORT_INVENTORY"])
@pytest.mark.parametrize("same_runtime", [True, False])
def test_fixed_switch_route_shares_cycle_reservation(ordinary, monkeypatch, fixed_operation, same_runtime):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    from threading import Event

    from fastapi.testclient import TestClient

    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite

    f = ordinary
    device = f.site.register_device("fixed cycle switch", kind="switch")
    address = f.site.register_management_address(device, "PRIMARY", "192.0.2.198")
    budget = ResourceBudget()

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    lldp = ProductRuntimeSwitchLldpCoordinator(f.runtime, "SWITCH_LLDP", budget=budget, sample=sample)
    ports = ProductRuntimeSwitchPortCoordinator(f.runtime, "SWITCH_PORT_INVENTORY", budget=budget, sample=sample)
    if fixed_operation == "SWITCH_LLDP":
        owner_type = switch_lldp_owner.ProductSwitchLldpOwner
        owner_param = "switch_lldp_owner"
        route, header = "switch-lldp", "x-netconsole-switch-request"
        other_runtime, route_runtime = ports, lldp
    else:
        owner_type = switch_port_owner.ProductSwitchPortOwner
        owner_param = "switch_port_owner"
        route, header = "switch-port-inventory", "x-netconsole-switch-port-request"
        other_runtime, route_runtime = lldp, ports
    target = SimpleNamespace(site_id=f.site.site_id, device_id=device, address_id=address)
    slot = SimpleNamespace(reservation=SimpleNamespace(enrollment=f.runtime.enrollment), request=target, target=target,
                           static_file_id=f.runtime.live_static_enrollment.approved_static_file_id)
    grant = SimpleNamespace(slot=slot, launch=f.launch)
    started, release = Event(), Event()
    approved_dispatch = "d" * 32
    calls = []

    @contextmanager
    def hold_grant(*_args):
        yield grant

    @contextmanager
    def live_scope(_enrollment, **_kwargs):
        site = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        try:
            yield site
        finally:
            site.closed.set()

    def collect(_owner, *, dispatch_id):
        if dispatch_id != approved_dispatch:
            raise PermissionError("fixed grant requires its exact private dispatch")
        calls.append(dispatch_id)
        started.set()
        assert release.wait(5)
        return {"status": "observed"}

    monkeypatch.setattr(owner_type, "_hold_grant", hold_grant)
    monkeypatch.setattr(owner_type, "run", collect)
    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    fixed = owner_type(f.runtime._selection, f.runtime._receipt, f.launch,
                       credential_provider=lambda *_: None, budget=budget, sample=sample)
    owners = {other_runtime.operation: other_runtime}
    if same_runtime:
        owners[route_runtime.operation] = route_runtime
    with product.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token="b" * 32, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime,
        runtime_finite_owners=owners, **{owner_param: fixed},
    ) as app:
        service = app.state.catalog_switch_collection_service
        params = {"site_id": str(f.site.site_id), "requested_launch_id": f.launch,
                  "device_id": str(device), "address_id": str(address)}
        headers = {DESKTOP_SESSION_HEADER: "b" * 32, header: approved_dispatch}
        path = f"/api/v2/integer/catalog/{route}/collect"
        selection = ((other_runtime.operation, device, address),)
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as worker:
            cycle = service.reserve_cycle(selection)
            release.set()
            try:
                response = client.post(path, params=params, headers=headers)
                assert response.status_code == 403 and calls == [], response.text
            finally:
                assert cycle.stop() is True
                release.clear()
            wrong = client.post(path, params=params | {"address_id": str(address + 1)}, headers=headers)
            assert wrong.status_code == 403 and calls == [], wrong.text
            unapproved = client.post(path, params=params, headers=headers | {header: "e" * 32})
            assert unapproved.status_code == 403 and calls == [], unapproved.text
            request = worker.submit(client.post, path, params=params, headers=headers)
            try:
                assert started.wait(5)
                with pytest.raises(RuntimeError, match="occupied"):
                    service.reserve_cycle(selection)
            finally:
                release.set()
            response = request.result(timeout=5)
            assert response.status_code == 200 and response.json()["status"] == "observed", response.text
            assert calls == [approved_dispatch]
            assert service.reserve_cycle(selection).stop() is True


@pytest.mark.parametrize("failure", [
    "preparation", "terminal_write", "credential_missing", "credential_scope", "credential_stop", "credential_write",
])
def test_parent_continues_other_switch_child_after_exact_admission_fails_before_dispatch(
    ordinary, monkeypatch, failure,  # noqa: F811
):
    from itertools import count

    from netconsole.application.rail_transit.v2_frozen_static_scope import capture_frozen_static_scope
    from netconsole.backend import v2_product_runtime_ssh_drain, v2_product_runtime_switch_lldp, v2_product_runtime_switch_ports
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
    from netconsole.backend.v2_product_trackside_optical_parent import (
        TracksideOpticalChildKind, TracksideOpticalParentService,
    )
    from netconsole.repositories import v2_parent_child_journal as journal
    from netconsole.repositories.v2_persistent_collection_tasks import (
        finish_collection_task, read_collection_history_task, read_collection_task,
    )

    f = ordinary
    device = f.site.register_device("switch parent", kind="switch")
    address = f.site.register_management_address(device, "PRIMARY", "192.0.2.198")
    scope = capture_frozen_static_scope(f.site, address_role="PRIMARY")
    write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    budget = ResourceBudget()

    def sample():
        return ResourceSample(0)

    lldp = ProductRuntimeSwitchLldpCoordinator(f.runtime, "SWITCH_LLDP", budget=budget, sample=sample)
    ports = ProductRuntimeSwitchPortCoordinator(f.runtime, "SWITCH_PORT_INVENTORY", budget=budget, sample=sample)
    kinds = (TracksideOpticalChildKind.SWITCH_LLDP, TracksideOpticalChildKind.SWITCH_PORT_INVENTORY)
    identities = tuple(journal.ParentChildIdentity(kind.value, device, device, None, address, "PRIMARY") for kind in kinds)
    provision = runtime_admission.provision_finite_raw
    preparations, dispatches = [], []

    def fail_first_provision(*args, **kwargs):
        preparations.append(kwargs["session_id"])
        if len(preparations) == 1 and failure in {"preparation", "terminal_write"}:
            raise OSError("switch Raw slot preparation failed")
        return provision(*args, **kwargs)

    monkeypatch.setattr(runtime_admission, "provision_finite_raw", fail_first_provision)
    if failure == "terminal_write":
        def fail_first_terminal_write(site, admission, **kwargs):
            if admission.session_id == preparations[0]:
                raise OSError("switch terminal History write failed")
            return finish_collection_task(site, admission, **kwargs)

        for module in (v2_product_runtime_switch_lldp, v2_product_runtime_switch_ports):
            monkeypatch.setattr(module, "finish_collection_task", fail_first_terminal_write)
    if failure == "credential_write":
        def fail_credential_terminal_once(site, admission, **kwargs):
            if not terminal_writes and admission.session_id == preparations[0]:
                terminal_writes.append(kwargs["outcome"])
                raise OSError("switch credential failure terminal index unavailable")
            return finish_collection_task(site, admission, **kwargs)

        terminal_writes = []
        monkeypatch.setattr(v2_product_runtime_ssh_drain, "finish_collection_task", fail_credential_terminal_once)

    with open_catalog_collection_scheduler() as scheduler, f.runtime.hold_site() as (site, _, __):
        switch_service = CatalogSwitchCollectionService(site, scheduler, lldp_owner=lldp, port_owner=ports)
        adapter = CatalogSwitchParentChildAdapter(switch_service)
        native_dispatch = adapter.dispatch_parent_child
        attempted = None

        class _Credentials:
            def __init__(self, runtime):
                assert runtime is f.runtime

            def status(self, device_id, address_id):
                assert (device_id, address_id) == (device, address)
                return {"configured": failure != "credential_missing", "unreadable": False,
                        "role": "PRIMARY", "scope_key": "exact"}

            def resolve(self, device_id, address_id, *, expected_scope):
                assert (device_id, address_id, expected_scope) == (device, address, "exact")
                if failure == "credential_stop":
                    attempted.owner.request_shutdown()
                raise PermissionError("local SSH target scope changed")

        monkeypatch.setattr("netconsole.backend.v2_catalog_switch_parent_child_adapter.ProductSshCredentialStore", _Credentials)
        monkeypatch.setattr(lldp, "run", lambda *args, **kwargs: pytest.fail("unavailable credentials reached SSH owner"))
        monkeypatch.setattr(ports, "run", lambda *args, **kwargs: pytest.fail("unavailable credentials reached SSH owner"))

        def stop_at_dispatch(prepared, *, stop_requested):
            nonlocal attempted
            owner = prepared.owner._drain_admission()
            dispatches.append(owner.session_id)
            if len(dispatches) == 1 and failure.startswith("credential_"):
                attempted = prepared
                return native_dispatch(prepared, stop_requested=stop_requested)
            return adapter.cancel_unstarted_parent_child(owner.task_id, owner.session_id)

        monkeypatch.setattr(adapter, "dispatch_parent_child", stop_at_dispatch)
        service = TracksideOpticalParentService(journal, {kind: adapter for kind in kinds})
        parent = service.create(site, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="1" * 32,
                                scope=scope, children=identities)
        tokens = count(1)

        def request_id():
            return f"{next(tokens):032x}"

        expected = "CANCELLED" if failure == "credential_stop" else "FAILED"
        if failure == "credential_write":
            with pytest.raises(PermissionError, match="local SSH target scope changed") as caught:
                service.start_pending(site, parent, scope, request_id_factory=request_id)
            assert isinstance(caught.value.__cause__, OSError)
            assert terminal_writes == ["FAILED"]
            interrupted = journal.read_parent_children(site, parent.parent_task_id)[0].latest_attempt
            assert read_collection_task(site, interrupted.owner_task_id).state == "ADMITTED"
            # A later stop retries the original credential failure terminal, using its exact owner.
            settled = service.cancel(site, parent.parent_task_id)
            assert settled.aggregate_state == "PARTIAL"
            evidence = (adapter.read_parent_child(interrupted.owner_task_id, interrupted.owner_session_id),)
        elif failure != "terminal_write":
            settled, evidence = service.start_pending(site, parent, scope, request_id_factory=request_id)
            assert settled.aggregate_state == ("CANCELLED" if expected == "CANCELLED" else "PARTIAL")
            assert [item.outcome for item in evidence] == [expected, "CANCELLED"]
        else:
            with pytest.raises(OSError, match="switch terminal History write failed"):
                service.start_pending(site, parent, scope, request_id_factory=request_id)
            settled = journal.read_parent_journal(site, parent.parent_task_id)
            assert settled.aggregate_state == "RUNNING"
        failed, cancelled = journal.read_parent_children(site, parent.parent_task_id)
        assert (failed.state, cancelled.state) == ("RUNNING" if failure == "terminal_write" else expected, "CANCELLED")
        assert [failed.latest_attempt.owner_session_id, cancelled.latest_attempt.owner_session_id] == preparations
        assert dispatches == (preparations if failure.startswith("credential_") else preparations[1:])
        history = read_collection_history_task(site, failed.latest_attempt.owner_task_id)
        if failure != "terminal_write":
            assert (history.task_id, history.session_id, history.operation, history.device_id, history.address_id,
                    history.role, history.outcome, history.raw_receipt_sha256) == (
                failed.latest_attempt.owner_task_id, failed.latest_attempt.owner_session_id, failed.identity.child_kind,
                device, address, "PRIMARY", expected, None,
            )
            assert read_collection_task(site, history.task_id).state == expected
            fresh_adapter = CatalogSwitchParentChildAdapter(switch_service)
            assert fresh_adapter.read_parent_child(history.task_id, history.session_id) == evidence[0]
        else:
            assert history is None
            assert read_collection_task(site, failed.latest_attempt.owner_task_id).state == "ADMITTED"
        assert service.start_pending(site, parent, scope, request_id_factory=request_id) == (settled, ())
        assert len(preparations) == 2


@pytest.mark.parametrize(
    ("operation", "coordinator_type"),
    [("SWITCH_LLDP", ProductRuntimeSwitchLldpCoordinator),
     ("SWITCH_PORT_INVENTORY", ProductRuntimeSwitchPortCoordinator)],
)
def test_parent_switch_adapter_dispatches_native_owner_and_returns_raw_receipt(ordinary, monkeypatch, operation, coordinator_type):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing, contextmanager
    from functools import partial
    from hashlib import sha256
    from itertools import count
    import json
    import sqlite3
    from threading import Event

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from netconsole.application.rail_transit.v2_frozen_static_scope import capture_frozen_static_scope
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    from netconsole.backend import v2_persistent_catalog, v2_product_tasks_history
    from netconsole.backend.desktop_session import DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
    from netconsole.backend.v2_product_trackside_optical_parent import TracksideOpticalChildKind, TracksideOpticalParentService
    from netconsole.repositories import v2_parent_child_journal as journal
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task

    f = ordinary
    device = f.site.register_device(f"parent dispatch {operation}", kind="switch")
    address = f.site.register_management_address(device, "PRIMARY", "192.0.2.198")
    sibling = f.site.register_device("sibling switch", kind="switch")
    sibling_address = f.site.register_management_address(sibling, "PRIMARY", "192.0.2.199")
    frozen_scope = capture_frozen_static_scope(f.site, address_role="PRIMARY")
    vendor_metadata = write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    write_device_metadata(f.site, sibling, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    for module in (switch_lldp_raw, switch_lldp_owner, switch_port_raw, switch_port_owner):
        if hasattr(module, "pin_persistent_windows_root"):
            monkeypatch.setattr(module, "pin_persistent_windows_root", runtime_admission.pin_persistent_windows_root)
        if hasattr(module, "_reserve_persistent_v2_collector"):
            monkeypatch.setattr(module, "_reserve_persistent_v2_collector", runtime_admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(switch_lldp_raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(switch_port_raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(switch_port_protocol, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    for module in (switch_lldp_raw, switch_port_raw):
        original = module._publish_approved_empty_pair
        monkeypatch.setattr(
            module, "_publish_approved_empty_pair",
            lambda *args, _original=original, **kwargs: _original(
                *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
            ),
        )

    from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
    from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL
    payload = _HEADER + _ROW + _END
    commands = dict(zip(switch_port_protocol._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    sent_commands = []

    class _Host:
        def __init__(self, host, kind):
            self.host = host
            self.kind = kind

        def send_command_timing(self, command, **kwargs):
            sent_commands.append(command)
            return payload.decode() if self.kind == "SWITCH_LLDP" else commands[command]

    close_at = None
    exit_confirmed = False
    connections = []
    entered = Event()
    resume = Event()
    block_session = False

    @contextmanager
    def session(kind, slot, *, credential_provider, **kwargs):
        assert slot.approved_address in {"192.0.2.198", "192.0.2.199"}
        connections.append(slot.session_id)
        if close_at == "setup":
            raise HostFitApSshCloseUnconfirmed("fixture SSH close pending", lambda: exit_confirmed)
        if block_session:
            entered.set()
            assert resume.wait(10)
        yield _Host(slot.approved_address, kind)
        if close_at == "exit":
            raise HostFitApSshCloseUnconfirmed("fixture SSH close pending", lambda: exit_confirmed)

    monkeypatch.setattr(switch_lldp_owner, "open_native_switch_ssh_session", partial(session, "SWITCH_LLDP"))
    monkeypatch.setattr(switch_port_owner, "open_native_switch_ssh_session", partial(session, "SWITCH_PORT_INVENTORY"))

    unavailable_address = None
    credential_targets = {device: address, sibling: sibling_address}

    class _Credentials:
        def __init__(self, runtime):
            assert runtime is f.runtime

        def status(self, selected_device, selected_address):
            assert credential_targets[selected_device] == selected_address
            return {"configured": True, "unreadable": selected_address == unavailable_address,
                    "role": "PRIMARY", "scope_key": "verified"}

        def resolve(self, selected_device, selected_address, *, expected_scope):
            assert expected_scope == "verified"
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    monkeypatch.setattr(
        "netconsole.backend.v2_catalog_switch_parent_child_adapter.ProductSshCredentialStore", _Credentials,
    )
    budget = ResourceBudget()

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    coordinator = coordinator_type(f.runtime, operation, budget=budget, sample=sample)
    if operation == "SWITCH_LLDP":
        other_operation = "SWITCH_PORT_INVENTORY"
        other = ProductRuntimeSwitchPortCoordinator(f.runtime, other_operation, budget=budget, sample=sample)
    else:
        other_operation = "SWITCH_LLDP"
        other = ProductRuntimeSwitchLldpCoordinator(f.runtime, other_operation, budget=budget, sample=sample)
    scope = SimpleNamespace(
        site_id=str(f.site.site_id), address_role="PRIMARY",
        targets=(SimpleNamespace(
            device_id=str(device), kind="switch", organization_id=None,
            ready=True,
            addresses=(SimpleNamespace(address_id=str(address), role="PRIMARY", address="192.0.2.198"),),
        ),),
    )
    identity = SimpleNamespace(
        child_kind=operation, scope_target_id=device, target_id=device, address_id=address, address_role="PRIMARY",
    )
    token = "9" * 32
    child_ref = "8" * 64

    def admit(source_id, generation_id):
        from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task
        with f.runtime.hold_site() as (site, _, __):
            native = admit_collection_task(
                site, operation=operation, session_id=None, source_id=source_id, generation_id=generation_id,
                device_id=device, address_id=address, role="PRIMARY",
            )
        return SimpleNamespace(child_ref=child_ref, admission=native)

    with open_catalog_collection_scheduler() as scheduler:
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        service = CatalogSwitchCollectionService(
            view, scheduler,
            lldp_owner=coordinator if operation == "SWITCH_LLDP" else other,
            port_owner=coordinator if operation == "SWITCH_PORT_INVENTORY" else other,
        )
        adapter = CatalogSwitchParentChildAdapter(service)
        prepared = adapter.prepare_parent_child_target(
            parent_task_id=7, child_ref=child_ref, scope=scope, identity=identity, request_id=token, admit=admit,
        )
        evidence = adapter.dispatch_parent_child(prepared)
        assert (evidence.operation, evidence.device_id, evidence.address_id, evidence.role, evidence.outcome) == (
            operation, device, address, "PRIMARY", "OBSERVED",
        )
        assert evidence.raw_receipt_sha256 and {item["kind"] for item in evidence.receipt_refs} == {"raw_payload", "raw_receipt"}
        with adapter._lock:
            del adapter._prepared[(evidence.task_id, evidence.session_id)]
        assert adapter.cancel_parent_child(evidence.task_id, evidence.session_id) is True
        persisted = adapter.read_parent_child(evidence.task_id, evidence.session_id)
        assert isinstance(persisted, ParentChildEvidence)
        assert (persisted.outcome, persisted.raw_receipt_sha256, persisted.receipt_refs) == (
            evidence.outcome, evidence.raw_receipt_sha256, evidence.receipt_refs,
        )
        current_options = {"device_id": device, "address_id": address}
        if operation == "SWITCH_LLDP":
            current_options.update(limit=10, cursor=None)
        current = coordinator.read_current(**current_options)
        rejected_output = "% Unrecognized command"
        if operation == "SWITCH_LLDP":
            payload = rejected_output.encode()
        else:
            commands[switch_port_protocol._COMMANDS[1]] = rejected_output
        failed = adapter.dispatch_parent_child(adapter.prepare_parent_child_target(
            parent_task_id=8, child_ref=child_ref, scope=scope, identity=identity, request_id="a" * 32, admit=admit,
        ))
        assert (failed.device_id, failed.address_id, failed.role, failed.outcome, failed.fact_count) == (
            device, address, "PRIMARY", "RAW_ONLY", None,
        )
        assert failed.session_id != evidence.session_id
        assert coordinator.read_current(**current_options) == current

        if operation == "SWITCH_LLDP":
            payload = _HEADER + _ROW + _END
        else:
            commands[switch_port_protocol._COMMANDS[1]] = _LLDP
        for close_at, request_id in (("exit", "e" * 32), ("setup", "f" * 32)):
            exit_confirmed = False
            prepared = adapter.prepare_parent_child_target(
                parent_task_id=9, child_ref=child_ref, scope=scope, identity=identity, request_id=request_id, admit=admit,
            )
            uncertain = adapter.dispatch_parent_child(prepared)
            native = prepared.owner._drain_admission()
            assert uncertain == adapter.read_parent_child(native.task_id, native.session_id)
            assert uncertain.outcome == "DRAIN_UNCONFIRMED" and uncertain.fact_count is None
            if close_at == "exit":
                assert uncertain.raw_receipt_sha256
                read_app = FastAPI()
                read_app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
                v2_product_tasks_history.install_persisted_task_history(read_app, view, f.launch, f.runtime)
                with TestClient(read_app) as read_client:
                    page = read_client.get("/api/v2/integer/tasks/history", params={
                        "site_id": str(f.site.site_id), "requested_launch_id": f.launch,
                        "operation": operation, "state": "DRAIN_UNCONFIRMED",
                    }, headers={"X-NetConsole-Session": "b" * 32})
                    assert page.status_code == 200, page.text
                    pending = next(row for row in page.json()["items"] if row["task_id"] == native.task_id)
                    assert pending["raw_receipt_sha256"] is None
                    denied = read_client.get(f"/api/v2/integer/tasks/history/{native.task_id}/raw", params={
                        "site_id": str(f.site.site_id), "requested_launch_id": f.launch,
                        "session_id": str(native.session_id), "receipt_sha256": uncertain.raw_receipt_sha256,
                    }, headers={"X-NetConsole-Session": "b" * 32})
                assert denied.status_code == 409, denied.text
            else:
                assert uncertain.raw_receipt_sha256 is None
            exit_confirmed = True
            assert service.recover(operation, device, address, request_id)
            closed = adapter.read_parent_child(native.task_id, native.session_id)
            assert (closed.outcome, closed.fact_count, closed.receipt_refs) == ("FAILED", None, uncertain.receipt_refs)
            if close_at == "exit":
                failed_with_raw = closed
            else:
                failed_without_raw = closed
            assert coordinator.read_current(**current_options) == current

        if operation == "SWITCH_LLDP":
            from netconsole.repositories import v2_persistent_collection_tasks as tasks

            close_at = None
            payload = rejected_output.encode()
            prepared = adapter.prepare_parent_child_target(
                parent_task_id=10, child_ref=child_ref, scope=scope, identity=identity,
                request_id="1" * 32, admit=admit,
            )
            native = prepared.owner._drain_admission()
            commit_finish = tasks._commit_collection_finish

            def interrupt_raw_index(db, site, task, **terminal):
                commit_finish(db, site, task, **terminal)
                if task == native and terminal["outcome"] == "RAW_ONLY":
                    raise sqlite3.OperationalError("injected switch child Raw index rollback")

            with monkeypatch.context() as fault:
                fault.setattr(tasks, "_commit_collection_finish", interrupt_raw_index)
                with pytest.raises(sqlite3.OperationalError, match="switch child Raw index rollback"):
                    adapter.dispatch_parent_child(prepared)
            unresolved = adapter.read_parent_child(native.task_id, native.session_id)
            assert isinstance(unresolved, ParentChildUnresolved) and unresolved.state == "RUNNING"
            assert prepared.owner.index_recovery_pending
            before_retry = connections.copy()
            raw_path = f.site.directory / "raw" / "switch_lldp" / f"session-{native.session_id}" / "1.raw"
            original_raw = raw_path.read_bytes()
            original_receipt = raw_path.with_suffix(".receipt").read_bytes()
            assert original_raw == payload and original_receipt
            assert adapter.cancel_parent_child(native.task_id, native.session_id + 1) is False
            raw_path.write_bytes(original_raw + b" changed fixture")
            try:
                assert adapter.cancel_parent_child(native.task_id, native.session_id) is False
                assert adapter.read_parent_child(native.task_id, native.session_id) == unresolved
            finally:
                raw_path.write_bytes(original_raw)
            assert adapter.cancel_parent_child(native.task_id, native.session_id) is True
            recovered = adapter.read_parent_child(native.task_id, native.session_id)
            assert (recovered.task_id, recovered.session_id, recovered.operation, recovered.source_id,
                    recovered.generation_id, recovered.device_id, recovered.address_id, recovered.role,
                    recovered.outcome, recovered.fact_count, recovered.raw_receipt_sha256) == (
                native.task_id, native.session_id, operation, native.source_id, native.generation_id, device,
                address, native.role, "RAW_ONLY", None, sha256(original_receipt).hexdigest(),
            )
            assert coordinator.read_current(**current_options) == current
            successor = adapter.prepare_parent_child_target(
                parent_task_id=11, child_ref=child_ref, scope=scope, identity=identity,
                request_id="2" * 32, admit=admit,
            ).owner._drain_admission()
            assert adapter.cancel_parent_child(native.task_id, native.session_id) is True
            with f.runtime.hold_site() as (site, _, __):
                assert read_collection_task(site, successor.task_id).state == "ADMITTED"
            assert adapter.cancel_parent_child(successor.task_id, successor.session_id) is True
            assert connections == before_retry

            prepared = adapter.prepare_parent_child_target(
                parent_task_id=12, child_ref=child_ref, scope=scope, identity=identity, request_id="7" * 32, admit=admit,
            )
            native = prepared.owner._drain_admission()
            cancelled_at = []

            def interrupt_cancelled_index(db, site, task, **terminal):
                commit_finish(db, site, task, **terminal)
                if task == native and terminal["outcome"] == "CANCELLED":
                    cancelled_at.append(terminal["completed"])
                    raise sqlite3.OperationalError("injected switch child no-Raw index rollback")

            block_session = True
            sent_before_cancel = sent_commands.copy()
            with monkeypatch.context() as fault:
                fault.setattr(tasks, "_commit_collection_finish", interrupt_cancelled_index)
                with ThreadPoolExecutor(max_workers=1) as executor:
                    pending_child = executor.submit(adapter.dispatch_parent_child, prepared)
                    try:
                        assert entered.wait(10)
                        assert adapter.cancel_parent_child(native.task_id, native.session_id) is False
                    finally:
                        resume.set()
                    with pytest.raises(sqlite3.OperationalError, match="switch child no-Raw index rollback"):
                        pending_child.result(timeout=10)
                assert adapter.cancel_parent_child(native.task_id, native.session_id) is False
            block_session = False
            entered.clear()
            resume.clear()

            unresolved = adapter.read_parent_child(native.task_id, native.session_id)
            assert isinstance(unresolved, ParentChildUnresolved) and unresolved.state == "RUNNING"
            assert adapter.cancel_parent_child(native.task_id, native.session_id + 1) is False
            raw_path = f.site.directory / "raw" / "switch_lldp" / f"session-{native.session_id}" / "1.raw"
            assert raw_path.read_bytes() == raw_path.with_suffix(".receipt").read_bytes() == b""
            raw_path.write_bytes(b"unexpected fixture bytes")
            try:
                assert adapter.cancel_parent_child(native.task_id, native.session_id) is False
                assert adapter.read_parent_child(native.task_id, native.session_id) == unresolved
            finally:
                raw_path.write_bytes(b"")
            assert adapter.cancel_parent_child(native.task_id, native.session_id) is True
            cancelled = adapter.read_parent_child(native.task_id, native.session_id)
            assert (cancelled.task_id, cancelled.session_id, cancelled.outcome, cancelled.fact_count,
                    cancelled.raw_receipt_sha256, cancelled.receipt_refs) == (
                native.task_id, native.session_id, "CANCELLED", None, None, (),
            )
            assert adapter.cancel_parent_child(native.task_id, native.session_id) is True
            assert adapter.read_parent_child(native.task_id, native.session_id) == cancelled
            with f.runtime.hold_site() as (site, _, __):
                history = read_collection_history_task(site, native.task_id)
                status = read_collection_task(site, native.task_id)
                assert (status.state, status.outcome, status.session_id, status.completed_at_ns) == (
                    "CANCELLED", "CANCELLED", native.session_id, history.observed_at_ns,
                )
                assert cancelled_at and set(cancelled_at) == {history.observed_at_ns}
            assert coordinator.read_current(**current_options) == current
            assert connections == [*before_retry, native.session_id]
            assert sent_commands == sent_before_cancel

        prepared = adapter.prepare_parent_child_target(
            parent_task_id=13, child_ref=child_ref, scope=scope, identity=identity, request_id="6" * 32, admit=admit,
        )
        native = prepared.owner._drain_admission()
        device_key = f"{f.site.site_id}:{device}"
        owner_module = switch_lldp_owner if operation == "SWITCH_LLDP" else switch_port_owner
        native_finish = owner_module.finish_collection_task

        def fail_after_commit(site, task, **terminal):
            native_finish(site, task, **terminal)
            if task == native and terminal["outcome"] == "CANCELLED":
                raise sqlite3.OperationalError("injected switch child no-Raw post-commit failure")

        before_postcommit = connections.copy()
        sent_before_postcommit = sent_commands.copy()
        close_at = None
        block_session = True
        with monkeypatch.context() as fault:
            fault.setattr(owner_module, "finish_collection_task", fail_after_commit)
            with ThreadPoolExecutor(max_workers=1) as executor:
                pending_child = executor.submit(adapter.dispatch_parent_child, prepared)
                try:
                    assert entered.wait(10)
                    assert adapter.cancel_parent_child(native.task_id, native.session_id) is False
                finally:
                    resume.set()
                with pytest.raises(sqlite3.OperationalError, match="no-Raw post-commit failure"):
                    pending_child.result(timeout=10)
        block_session = False
        entered.clear()
        resume.clear()

        with f.runtime.hold_site() as (site, _, __):
            terminal = read_collection_task(site, native.task_id)
            history = read_collection_history_task(site, native.task_id)
            assert (terminal.state, history.outcome) == ("CANCELLED", "CANCELLED")

        assert scheduler.owns_parked_device(device_key, prepared.owner)
        raw_operation = "switch_lldp" if operation == "SWITCH_LLDP" else "switch_port_inventory"
        raw_path = f.site.directory / "raw" / raw_operation / f"session-{native.session_id}" / "1.raw"
        assert raw_path.read_bytes() == raw_path.with_suffix(".receipt").read_bytes() == b""
        try:
            raw_path.write_bytes(b"unexpected fixture bytes")
            try:
                assert adapter.cancel_parent_child(native.task_id, native.session_id) is False
                assert scheduler.owns_parked_device(device_key, prepared.owner)
            finally:
                raw_path.write_bytes(b"")
            with prepared.owner._lock:
                assert adapter.cancel_parent_child(native.task_id, native.session_id) is False
            assert adapter.cancel_parent_child(native.task_id, native.session_id) is True
            assert not scheduler.owns_parked_device(device_key, prepared.owner)
        finally:
            prepared.owner.recover_drain()
        assert adapter.cancel_parent_child(native.task_id, native.session_id) is True
        with f.runtime.hold_site() as (site, _, __):
            assert read_collection_task(site, native.task_id) == terminal
            assert read_collection_history_task(site, native.task_id) == history
        assert coordinator.read_current(**current_options) == current
        assert connections == [*before_postcommit, native.session_id]
        assert sent_commands == sent_before_postcommit

        if operation == "SWITCH_LLDP":
            payload = _HEADER + _ROW + _END
        unavailable_address = address
        children = tuple(journal.ParentChildIdentity(operation, target, target, None, endpoint, "PRIMARY")
                         for target, endpoint in credential_targets.items())
        parent_service = TracksideOpticalParentService(journal, {TracksideOpticalChildKind(operation): adapter})
        sequence = count(1000)

        def next_request_id():
            return f"{next(sequence):032x}"

        with f.runtime.hold_site() as (site, _, __):
            parent = parent_service.create(site, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="3" * 32,
                                           scope=frozen_scope, children=children)
            connection_count = len(connections)
            settled, parent_evidence = parent_service.start_pending(site, parent, frozen_scope, request_id_factory=next_request_id)
            by_device = {item.device_id: item for item in parent_evidence}
            failed_credential = by_device[device]
            assert settled.aggregate_state == "PARTIAL"
            assert (failed_credential.outcome, failed_credential.receipt_refs) == ("FAILED", ())
            assert by_device[sibling].outcome == "OBSERVED"
            assert connections[connection_count:] == [by_device[sibling].session_id]
            assert coordinator.read_current(**current_options) == current

            unavailable_address = None
            later = parent_service.create(site, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="4" * 32,
                                          scope=frozen_scope, children=(children[0],))
            settled, retry_evidence = parent_service.start_pending(site, later, frozen_scope, request_id_factory=next_request_id)
            successor = retry_evidence[0]
            assert settled.aggregate_state == "SUCCEEDED"
            assert (successor.device_id, successor.address_id) == (device, address)
            assert successor.task_id != failed_credential.task_id and successor.session_id != failed_credential.session_id
            assert connections[connection_count:] == [by_device[sibling].session_id, successor.session_id]

            previous_current = coordinator.read_current(**current_options)
            stale = parent_service.create(site, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="5" * 32,
                                          scope=frozen_scope, children=(children[0],))
            native_provide = coordinator.provide
            stale_admission = None
            updated_metadata = None

            def provide_then_change_vendor(request_id, *args):
                nonlocal stale_admission, updated_metadata
                native_provide(request_id, *args)
                stale_owner = coordinator.exact_dispatch_owner(device, address, request_id)
                stale_admission = stale_owner._drain_admission()
                assert read_collection_task(site, stale_admission.task_id).state == "ADMITTED"
                updated_metadata = write_device_metadata(f.site, device, vendor="ZTE", model=None, serial=None,
                                                         expected_updated_at_ns=vendor_metadata.updated_at_ns)

            with monkeypatch.context() as change:
                change.setattr(coordinator, "provide", provide_then_change_vendor)
                settled, stale_evidence = parent_service.start_pending(site, stale, frozen_scope, request_id_factory=next_request_id)

            rejected = stale_evidence[0]
            assert settled.aggregate_state == "FAILED"
            assert (rejected.task_id, rejected.session_id, rejected.outcome, rejected.receipt_refs) == (
                stale_admission.task_id, stale_admission.session_id, "FAILED", (),
            )
            assert read_collection_task(site, rejected.task_id).state == "FAILED"
            assert read_collection_history_task(site, rejected.task_id).raw_receipt_sha256 is None
            with closing(site._open("tasks")) as tasks:
                assert tasks.execute("SELECT error_code FROM collection_admissions WHERE task_id=?", (rejected.task_id,)).fetchone() == (
                    "SWITCH_COLLECTION_REJECTED_BEFORE_CLAIM",
                )
            assert connections[connection_count:] == [by_device[sibling].session_id, successor.session_id]
            assert coordinator.read_current(**current_options) == previous_current

            write_device_metadata(f.site, device, vendor="H3C", model=None, serial=None,
                                  expected_updated_at_ns=updated_metadata.updated_at_ns)
            refreshed = parent_service.create(site, operation="TRACKSIDE_AP_UPDATE_ALL", idempotency_key="6" * 32,
                                              scope=frozen_scope, children=(children[0],))
            settled, new_evidence = parent_service.start_pending(site, refreshed, frozen_scope, request_id_factory=next_request_id)
            assert settled.aggregate_state == "SUCCEEDED"
            fresh = new_evidence[0]
            assert (fresh.device_id, fresh.address_id) == (device, address)
            assert fresh.task_id != rejected.task_id and fresh.session_id != rejected.session_id
            assert connections[connection_count:] == [by_device[sibling].session_id, successor.session_id, fresh.session_id]

        targets = ((operation, device, address), (other_operation, device, address))
        cycle = service.reserve_cycle(targets)
        retained = [(len(owner._prepared), len(owner._seen_requests)) for owner in (coordinator, other)]
        first = cycle.run_round()
        assert [item.operation for item in first] == [operation, other_operation]
        assert all(item.outcome == "OBSERVED" and item.raw_receipt_sha256 for item in first)
        assert [item.session_id for item in first] == connections[-2:]
        with pytest.raises(PermissionError, match="reserved"):
            service.prepare(other_operation, device, address, next_request_id())
        second = cycle.run_round()
        assert len({item.task_id for item in (*first, *second)}) == 4
        assert [item.session_id for item in second] == connections[-2:]
        assert cycle.last_round_evidence == second
        assert [(len(owner._prepared), len(owner._seen_requests)) for owner in (coordinator, other)] == retained
        assert cycle.stop() is True

        parked_cycle = service.reserve_cycle(targets)
        exit_confirmed = False
        close_at = "exit"
        with pytest.raises(HostFitApSshCloseUnconfirmed):
            parked_cycle.run_round()
        session_id = connections[-1]
        with f.runtime.hold_site() as (site, _, __), closing(site._open("tasks")) as tasks:
            task_id = tasks.execute("SELECT task_id FROM collection_admissions WHERE session_id=?", (session_id,)).fetchone()[0]
        uncertain = adapter.read_parent_child(task_id, session_id)
        assert uncertain.outcome == "DRAIN_UNCONFIRMED" and uncertain.raw_receipt_sha256
        assert cycle.stop() is True
        assert parked_cycle.stop() is False
        with pytest.raises(PermissionError, match="reserved"):
            service.prepare(other_operation, device, address, next_request_id())
        assert adapter.read_parent_child(task_id, session_id) == uncertain
        exit_confirmed = True
        assert parked_cycle.stop() is True
        recovered = adapter.read_parent_child(task_id, session_id)
        assert recovered.outcome == "FAILED" and recovered.receipt_refs == uncertain.receipt_refs
        assert parked_cycle.last_round_evidence == (recovered,)

        close_at = None
        block_session = True
        previous_current = coordinator.read_current(**current_options)
        connections_before_stop = len(connections)
        active_cycle = service.reserve_cycle(targets)
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending_round = executor.submit(active_cycle.run_round)
            try:
                assert entered.wait(10)
                assert active_cycle.stop() is False
                with pytest.raises(PermissionError, match="reserved"):
                    service.prepare(other_operation, device, address, next_request_id())
            finally:
                resume.set()
            stopped = pending_round.result(timeout=10)
        assert len(stopped) == 1 and stopped[0].outcome == "CANCELLED"
        assert stopped[0].raw_receipt_sha256 is None and stopped[0].fact_count is None
        assert adapter.read_parent_child(stopped[0].task_id, stopped[0].session_id) == stopped[0]
        assert active_cycle.stop() is True
        assert active_cycle.stop() is True
        assert connections[connections_before_stop:] == [stopped[0].session_id]
        assert coordinator.read_current(**current_options) == previous_current
        successor_cycle = service.reserve_cycle(targets)
        assert all(item.outcome == "OBSERVED" for item in successor_cycle.run_round())
        assert successor_cycle.stop() is True

        from netconsole.repositories import v2_persistent_collection_tasks as tasks

        commit_finish = tasks._commit_collection_finish

        def fail_second_history(db, site, item, **terminal):
            commit_finish(db, site, item, **terminal)
            if item.operation == other_operation and terminal["outcome"] == "RAW_ONLY":
                raise sqlite3.OperationalError("cycle second target History rollback")

        if other_operation == "SWITCH_LLDP":
            payload = rejected_output.encode()
        else:
            commands[switch_port_protocol._COMMANDS[1]] = rejected_output
        interrupted_cycle = service.reserve_cycle(targets)
        with monkeypatch.context() as fault:
            fault.setattr(tasks, "_commit_collection_finish", fail_second_history)
            with pytest.raises(sqlite3.OperationalError, match="cycle second target History rollback"):
                interrupted_cycle.run_round()
        assert len(interrupted_cycle.last_round_evidence) == 1
        first_result = interrupted_cycle.last_round_evidence[0]
        assert (first_result.operation, first_result.outcome) == (operation, "OBSERVED")
        assert first_result.session_id == connections[-2]
        original_session = connections[-1]
        with f.runtime.hold_site() as (site, _, __), closing(site._open("tasks")) as db:
            original_task = db.execute("SELECT task_id FROM collection_admissions WHERE session_id=?", (original_session,)).fetchone()[0]
            assert read_collection_history_task(site, original_task) is None
            assert read_collection_task(site, original_task).state == "RUNNING"
        assert interrupted_cycle.stop() is True
        completed = interrupted_cycle.last_round_evidence[1]
        assert (completed.task_id, completed.session_id, completed.outcome) == (original_task, original_session, "RAW_ONLY")
        assert completed.raw_receipt_sha256
        assert adapter.read_parent_child(original_task, original_session) == completed

    # The parent can still reference the original receipts under a fresh
    # Product launch without the original switch owners attached.
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(v2_persistent_catalog, "open_pinned_live_static_catalog_scope", live_scope)
    restarted = runtime_admission.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "8" * 32)
    query = {"site_id": str(f.site.site_id), "requested_launch_id": restarted.launch_id}
    headers = {"X-NetConsole-Session": "b" * 32}
    stopped = FastAPI()
    stopped.add_middleware(DesktopSessionMiddleware, token="b" * 32)
    stopped_site = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static", "tasks", "history"))
    v2_product_tasks_history.install_closed_task_summaries(stopped, stopped_site, restarted.launch_id)

    def history_rows(reader):
        page = reader.get("/api/v2/integer/tasks/history", params={
            **query, "operation": operation, "device_id": str(device), "address_id": str(address), "role": "PRIMARY",
        }, headers=headers)
        assert page.status_code == 200, page.text
        return {row["task_id"]: row for row in page.json()["items"]}

    with (
        v2_persistent_catalog.open_v2_persistent_catalog(
            restarted.enrollment, session_token="b" * 32, launch_id=restarted.launch_id,
            live_static_enrollment=restarted.live_static_enrollment, runtime_admission=restarted,
        ) as app,
        TestClient(app) as client,
        TestClient(stopped) as stopped_client,
    ):
        for reader in (client, stopped_client):
            listed = history_rows(reader)
            for expected, state in ((evidence, "COMPLETED"), (failed, "RAW_ONLY"),
                                    (failed_with_raw, "FAILED"), (failed_without_raw, "FAILED")):
                row = listed[expected.task_id]
                assert (row["session_id"], row["state"], row["fact_count"], row["raw_receipt_sha256"]) == (
                    expected.session_id, state, expected.fact_count, expected.raw_receipt_sha256,
                )

        for item, other in ((evidence, failed), (failed, evidence), (failed_with_raw, evidence)):
            launch_local = f"/api/v2/integer/collection-history/{item.task_id}/raw"
            assert client.get(launch_local, params=query, headers=headers).status_code == 403
            raw_path = f"/api/v2/integer/tasks/history/{item.task_id}/raw"
            exact = {**query, "session_id": str(item.session_id), "receipt_sha256": item.raw_receipt_sha256}
            replay = client.get(raw_path, params=exact, headers=headers)
            assert replay.status_code == 200, replay.text
            payload_digest = next(ref["sha256"] for ref in item.receipt_refs if ref["kind"] == "raw_payload")
            assert sha256(replay.content).hexdigest() == payload_digest
            assert (rejected_output.encode() in replay.content) == (item.outcome == "RAW_ONLY")
            assert client.get(raw_path, params={**exact, "session_id": str(other.session_id)}, headers=headers).status_code == 409
            assert client.get(raw_path, params={**exact, "receipt_sha256": other.raw_receipt_sha256}, headers=headers).status_code == 409

        raw_path = f"/api/v2/integer/tasks/history/{failed_with_raw.task_id}/raw"
        exact = {**query, "session_id": str(failed_with_raw.session_id), "receipt_sha256": failed_with_raw.raw_receipt_sha256}
        with restarted.hold_site() as (active_site, _, __):
            item = read_collection_history_task(active_site, failed_with_raw.task_id)
            before = read_collection_task(active_site, failed_with_raw.task_id)
            assert (before.state, before.outcome, before.fact_count) == ("FAILED", "FAILED", None)
            path = active_site.directory / "raw" / item.raw_locator
        original_raw = path.read_bytes()
        stopped_replay = stopped_client.get(raw_path, params=exact, headers=headers)
        assert stopped_replay.status_code == 200, stopped_replay.text
        assert stopped_replay.content == original_raw
        receipt_path = path.with_suffix(".receipt")
        original_receipt = receipt_path.read_bytes()
        for damaged, original in ((path, original_raw), (receipt_path, original_receipt)):
            damaged.write_bytes(original + b"tampered")
            try:
                assert client.get(raw_path, params=exact, headers=headers).status_code == 409
            finally:
                damaged.write_bytes(original)

        pin = v2_product_tasks_history._pin_raw_object

        def replaced_file(root, candidate, held, **options):
            handle, identity = pin(root, candidate, held, **options)
            return handle, "0" * 32 if candidate == path else identity

        with monkeypatch.context() as patched:
            patched.setattr(v2_product_tasks_history, "_pin_raw_object", replaced_file)
            assert client.get(raw_path, params=exact, headers=headers).status_code == 409

        metadata = json.loads(original_receipt)
        metadata["request" if operation == "SWITCH_LLDP" else "capture"]["address_id"] += 1
        changed_receipt = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("ascii")
        changed_digest = sha256(changed_receipt).hexdigest()

        def replace_indexed_receipt(body, digest):
            receipt_path.write_bytes(body)
            for domain, table in (("tasks", "collection_admissions"), ("history", "collection_history_index")):
                with closing(f.site._open(domain, writable=True)) as db, db:
                    db.execute(f"UPDATE {table} SET raw_receipt_sha256=? WHERE task_id=?", (digest, item.task_id))

        replace_indexed_receipt(changed_receipt, changed_digest)
        try:
            for reader in (client, stopped_client):
                assert reader.get(raw_path, params={**exact, "receipt_sha256": changed_digest}, headers=headers).status_code == 409
        finally:
            replace_indexed_receipt(original_receipt, item.raw_receipt_sha256)

        with closing(f.site._open("tasks", writable=True)) as db, db:
            original_error, = db.execute("SELECT error_code FROM collection_admissions WHERE task_id=?", (item.task_id,)).fetchone()
            db.execute("UPDATE collection_admissions SET error_code='HOST_CLOSE_UNCONFIRMED' WHERE task_id=?", (item.task_id,))
        try:
            for reader in (client, stopped_client):
                assert reader.get(raw_path, params=exact, headers=headers).status_code == 409
                assert history_rows(reader)[item.task_id]["raw_receipt_sha256"] is None
        finally:
            with closing(f.site._open("tasks", writable=True)) as db, db:
                db.execute("UPDATE collection_admissions SET error_code=? WHERE task_id=?", (original_error, item.task_id))
        with closing(f.site._open("history", writable=True)) as db, db:
            db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?", (changed_digest, item.task_id))
        try:
            for reader in (client, stopped_client):
                assert history_rows(reader)[item.task_id]["raw_receipt_sha256"] is None
                assert reader.get(raw_path, params=exact, headers=headers).status_code == 409
        finally:
            with closing(f.site._open("history", writable=True)) as db, db:
                db.execute("UPDATE collection_history_index SET raw_receipt_sha256=? WHERE task_id=?",
                           (item.raw_receipt_sha256, item.task_id))
        assert client.get(raw_path, params=exact, headers=headers).content == original_raw
        facts_route = "switch-lldp-neighbors" if operation == "SWITCH_LLDP" else "switch-port-facts"
        assert client.get(raw_path.removesuffix("raw") + facts_route, params=exact, headers=headers).status_code == 409
        assert client.get(f"/api/v2/integer/tasks/history/{failed_without_raw.task_id}/raw", params={
            **query, "session_id": str(failed_without_raw.session_id), "receipt_sha256": item.raw_receipt_sha256,
        }, headers=headers).status_code == 409
        with restarted.hold_site() as (active_site, _, __):
            assert read_collection_task(active_site, failed_without_raw.task_id).state == "FAILED"
            assert read_collection_task(active_site, item.task_id) == before
            assert read_collection_history_task(active_site, item.task_id) == item


@pytest.mark.parametrize(
    ("outcome", "task_state", "fact_count", "with_raw", "raw_required"),
    [
        ("OBSERVED", "COMPLETED", 0, True, False),
        ("RAW_ONLY", "RAW_ONLY", None, True, False),
        ("FAILED", "FAILED", None, False, False),
        ("CANCELLED", "CANCELLED", None, False, False),
        ("DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED", None, False, False),
        ("OBSERVED", "COMPLETED", 0, False, True),
    ],
)
def test_parent_switch_adapter_maps_exact_terminal_facts_and_raw_refs(
    monkeypatch, outcome, task_state, fact_count, with_raw, raw_required,
):
    from contextlib import contextmanager
    from hashlib import sha256

    from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks

    site = SimpleNamespace(site_id=7)

    @contextmanager
    def hold_site():
        yield site, None, None

    runtime = SimpleNamespace(hold_site=hold_site)
    admission = SimpleNamespace(
        task_id=101, session_id=102, operation="SWITCH_PORT_INVENTORY", source_id=3, generation_id=4,
        device_id=21, address_id=31, role="PRIMARY",
    )
    owner = SimpleNamespace(_drain_admission=lambda: admission)
    coordinator = SimpleNamespace(_admission=runtime)
    prepared = PreparedSwitchChild(9, "c" * 64, admission.operation, "a" * 32, 21, 31, coordinator, owner)
    adapter = CatalogSwitchParentChildAdapter(_Service())
    adapter._prepared[(admission.task_id, admission.session_id)] = prepared
    task = SimpleNamespace(
        task_id=101, session_id=102, operation=admission.operation, state=task_state,
        outcome=outcome, fact_count=fact_count,
    )
    payload, receipt = b"switch payload", b"switch receipt"
    history = SimpleNamespace(
        task_id=101, session_id=102, site_id=7, operation=admission.operation, source_id=3, generation_id=4,
        device_id=21, address_id=31, role="PRIMARY", outcome=outcome, fact_count=fact_count,
        raw_receipt_sha256=sha256(receipt).hexdigest() if with_raw else None,
        raw_file_id="b" * 32 if with_raw else None, receipt_file_id="d" * 32 if with_raw else None,
        raw_locator="switch/101.raw" if with_raw else None,
    )
    monkeypatch.setattr(collection_tasks, "read_collection_task", lambda _site, _task_id: task)
    monkeypatch.setattr(collection_tasks, "read_collection_history_task", lambda _site, _task_id: history)
    monkeypatch.setattr(
        collection_tasks, "read_collection_raw_evidence",
        lambda _site, _task_id: (history, payload, receipt),
    )

    if raw_required:
        with pytest.raises(PermissionError, match="lacks exact Raw receipt"):
            adapter.read_parent_child(admission.task_id, admission.session_id)
        return
    evidence = adapter.read_parent_child(admission.task_id, admission.session_id)

    assert (evidence.outcome, evidence.fact_count) == (outcome, fact_count)
    if with_raw:
        assert evidence.raw_receipt_sha256 == sha256(receipt).hexdigest()
        assert evidence.receipt_refs == (
            {"kind": "raw_payload", "id": "b" * 32, "sha256": sha256(payload).hexdigest()},
            {"kind": "raw_receipt", "id": "d" * 32, "sha256": sha256(receipt).hexdigest()},
        )
    else:
        assert evidence.receipt_refs == ()


@pytest.mark.parametrize(
    ("task_state", "task_outcome", "task_fact_count"),
    [("RUNNING", "OBSERVED", 1), ("COMPLETED", "RAW_ONLY", 1), ("COMPLETED", "OBSERVED", 2)],
)
def test_parent_switch_adapter_rejects_history_without_matching_terminal_tasks(
    monkeypatch, task_state, task_outcome, task_fact_count,
):
    from contextlib import contextmanager

    from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks

    site = SimpleNamespace(site_id=7)

    @contextmanager
    def hold_site():
        yield site, None, None

    runtime = SimpleNamespace(hold_site=hold_site)
    admission = SimpleNamespace(
        task_id=101, session_id=102, operation="SWITCH_LLDP", source_id=3, generation_id=4,
        device_id=21, address_id=31, role="PRIMARY",
    )
    owner = SimpleNamespace(_drain_admission=lambda: admission)
    coordinator = SimpleNamespace(_admission=runtime)
    prepared = PreparedSwitchChild(9, "c" * 64, admission.operation, "a" * 32, 21, 31, coordinator, owner)
    adapter = CatalogSwitchParentChildAdapter(_Service())
    adapter._prepared[(admission.task_id, admission.session_id)] = prepared
    task = SimpleNamespace(
        task_id=101, session_id=102, operation=admission.operation, state=task_state,
        outcome=task_outcome, fact_count=task_fact_count,
    )
    history = SimpleNamespace(
        task_id=101, session_id=102, site_id=7, operation=admission.operation, source_id=3, generation_id=4,
        device_id=21, address_id=31, role="PRIMARY", outcome="OBSERVED", fact_count=1,
        raw_receipt_sha256=None, raw_file_id=None, receipt_file_id=None, raw_locator=None,
    )
    monkeypatch.setattr(collection_tasks, "read_collection_task", lambda _site, _task_id: task)
    monkeypatch.setattr(collection_tasks, "read_collection_history_task", lambda _site, _task_id: history)

    with pytest.raises(PermissionError, match="terminal facts differ"):
        adapter.read_parent_child(admission.task_id, admission.session_id)
