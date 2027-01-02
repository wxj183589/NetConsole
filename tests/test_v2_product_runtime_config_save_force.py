import json
from contextlib import contextmanager
from shutil import copyfile
from sqlite3 import OperationalError
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_config_save_force as capture
from netconsole.backend import v2_product_runtime_config_save_force as save
from netconsole.backend import v2_product_runtime_config_snapshot as diagnostic
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_persistent_catalog_child import _install_config_save_force_owner
from netconsole.backend.v2_persistent_config_save_force import install_persistent_config_save_force
from netconsole.backend.v2_product_config_save_force_private import config_save_force_private_command
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_closed_collection_raw, read_closed_collection_task, read_collection_history_task, read_collection_task,
    transition_collection_task,
)
from netconsole.repositories.v2_persistent_device_software_version import read_device_software_version_current
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


@pytest.fixture
def product_save(ordinary, monkeypatch, tmp_path):  # noqa: F811
    runtime, site = ordinary.runtime, ordinary.site
    budget = ResourceBudget()
    backup = tmp_path / "schema-backup"
    backup.mkdir()
    for name in ("dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"):
        copyfile(site.directory / name, backup / name)
    upgrade_stopped_config_schema(_ReadOnlySite(site.directory, site.site_id, Event()), backup_root=backup,
                                  recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1")

    def sample():
        return ResourceSample(budget.disk_soft_bytes + 1)

    for module in (capture, diagnostic):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
        publish = module._publish_approved_empty_pair
        monkeypatch.setattr(module, "_publish_approved_empty_pair", lambda *a, _publish=publish, **kw: _publish(
            *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
        ))

    def diagnose(kind="ac", major=7, *, existing=None, address="192.0.2.81", vendor="H3C"):
        if existing is None:
            device = site.register_device(f"Fixture {kind}", kind=kind)
            address_id = site.register_management_address(device, "BACKUP", address)
        else:
            device, address_id = existing

        def send(command, **_):
            if command == "display version":
                return f"{vendor} Comware Platform Software, Version {major}.1.070, Release 6607P20"
            return f"{command} completed"

        monkeypatch.setattr(diagnostic, "_open_direct", lambda *_a, **_kw: (
            SimpleNamespace(host=address, send_command_timing=send), object(),
        ))
        monkeypatch.setattr(diagnostic, "_close_owned", lambda *_: None)
        owner = diagnostic.ProductRuntimeConfigSnapshotCoordinator(runtime, "DEVICE_DIAGNOSTIC", budget=budget, sample=sample)
        request = "d" * 32
        scope = owner.prepare(device, address_id, request)
        owner.provide(request, scope, 22, "fixture", "synthetic")
        with open_catalog_collection_scheduler() as scheduler:
            result = owner.run_scheduled(scheduler, device, address_id, request, lambda: True)
        assert result["outcome"] == "OBSERVED"
        with runtime.hold_site() as (view, _, __):
            software = read_device_software_version_current(view, device_id=device, address_id=address_id)
        assert software["software_version"] == f"Version {major}.1.070 Release 6607P20"
        return device, address_id

    def coordinator():
        return save.ProductRuntimeConfigSaveForceCoordinator(runtime, budget=budget, sample=sample)

    def connect(reply="Save the current configuration successfully."):
        sent = []

        def open_session(address, credential, *_a, **_kw):
            assert credential.username == "fixture" and credential.target.address == address

            session = SimpleNamespace(host=address, read_timeout_override=12)

            def send(command, **_):
                assert session.read_timeout_override is None
                sent.append(command)
                if isinstance(reply, BaseException):
                    raise reply
                return reply

            session.send_command_timing = send
            return session, object()

        monkeypatch.setattr(save, "_open_direct", open_session)
        monkeypatch.setattr(save, "_close_owned", lambda *_: None)
        return sent

    return SimpleNamespace(runtime=runtime, site=site, diagnose=diagnose, coordinator=coordinator, connect=connect)


def _prepare(owner, device, address, request="b" * 32):
    plan = owner.preview(device, address)
    scope = owner.prepare_confirmed(device, address, request, plan["confirmation_token"])
    owner.provide(request, scope, 22, "fixture", "synthetic")
    return owner.exact_dispatch_owner(device, address, request), plan


@pytest.mark.parametrize("kind,role", [("ac", "wireless_controller"), ("switch", "switch"), ("mr", "mobile_router")])
@pytest.mark.parametrize("major", [7, 9])
def test_declared_h3c_profiles_use_exact_closed_version_raw_and_save_once(product_save, kind, role, major):
    device, address = product_save.diagnose(kind, major)
    owner = product_save.coordinator()
    sent = product_save.connect()
    exact, plan = _prepare(owner, device, address)
    assert plan["profile_id"] == f"h3c.comware.v{major}.{role}.config-save-force.v1"
    assert plan["target"]["role"] == "BACKUP"
    with pytest.raises(PermissionError, match="confirmation differs"):
        owner.prepare_confirmed(device, address, "c" * 32, plan["confirmation_token"])
    with open_catalog_collection_scheduler() as scheduler:
        result = owner.run_scheduled(scheduler, device, address, "b" * 32, lambda: True)
        with pytest.raises(PermissionError):
            owner.run_scheduled(scheduler, device, address, "b" * 32, lambda: True)
    assert sent == ["save force"]
    assert (result["outcome"], result["fact_count"], result["drain"]) == ("OBSERVED", 0, "DRAINED")
    raw = exact.read_collection_evidence(exact.last_task_id)
    assert raw.item.raw_receipt_sha256 == result["raw_receipt_sha256"]
    assert json.loads(raw.payload)["phase"] == "RESPONSE_RECEIVED"


def test_write_plan_rejects_vendor_mismatch_and_changed_evidence(product_save):
    alternate, alternate_address = product_save.diagnose("switch", vendor="Other")
    owner = product_save.coordinator()
    with pytest.raises(PermissionError, match="H3C Comware"):
        owner.preview(alternate, alternate_address)
    device, address = product_save.diagnose()
    exact, _ = _prepare(owner, device, address)
    product_save.diagnose(major=9, existing=(device, address))
    sent = product_save.connect()
    with open_catalog_collection_scheduler() as scheduler:
        result = owner.run_scheduled(scheduler, device, address, "b" * 32, lambda: True)
    assert result["outcome"] == "FAILED" and not sent
    with product_save.runtime.hold_site() as (site, _, __):
        task = read_closed_collection_task(site, exact.last_task_id)
    assert task.state == "FAILED" and result["error_code"] == "TARGET_OR_PROFILE_CHANGED_COMMAND_NOT_SENT"


def test_terminal_commit_retry_keeps_attempt_and_does_not_send_again(product_save, monkeypatch):
    device, address = product_save.diagnose()
    owner = product_save.coordinator()
    exact, _ = _prepare(owner, device, address)
    sent = product_save.connect(TimeoutError("fixture channel lost"))
    finish = save.finish_collection_task

    def fail_once(*args, **kwargs):
        monkeypatch.setattr(save, "finish_collection_task", finish)
        raise OperationalError("simulated Tasks lock")

    monkeypatch.setattr(save, "finish_collection_task", fail_once)
    with open_catalog_collection_scheduler() as scheduler:
        with pytest.raises(OperationalError, match="simulated Tasks lock"):
            owner.run_scheduled(scheduler, device, address, "b" * 32, lambda: True)
        assert exact.unattended_state == "DRAIN_UNCONFIRMED"
        assert owner.recover_exact(device, address, "b" * 32)
        assert not scheduler.owns_parked_device(f"{product_save.site.site_id}:{device}", exact)
    proof = exact.read_collection_evidence(exact.last_task_id)
    assert proof.task.outcome == "UNCONFIRMED"
    assert json.loads(proof.payload)["phase"] == "DISPATCH_PREPARED"
    assert sent == ["save force"]
    with pytest.raises(PermissionError, match="earlier configuration save"):
        owner.preview(device, address)


def test_confirmed_reply_survives_separate_transport_drain(product_save, monkeypatch):
    device, address = product_save.diagnose()
    owner = product_save.coordinator()
    exact, _ = _prepare(owner, device, address)
    sent = product_save.connect()
    drained = False

    def close(*_):
        raise save.HostFitApSshCloseUnconfirmed("synthetic drain", lambda: drained)

    monkeypatch.setattr(save, "_close_owned", close)
    with open_catalog_collection_scheduler() as scheduler:
        result = owner.run_scheduled(scheduler, device, address, "b" * 32, lambda: True)
        assert (result["outcome"], result["drain"]) == ("OBSERVED", "DRAIN_PENDING")
        stop = owner.cancel_exact_task(scheduler, exact.last_task_id, int(result["session_id"]))
        assert (stop["state"], stop["drain"], stop["raw_receipt_sha256"]) == ("COMPLETED", "DRAIN_PENDING", None)
        drained = True
        stop = owner.cancel_exact_task(scheduler, exact.last_task_id, int(result["session_id"]))
        assert (stop["state"], stop["drain"]) == ("COMPLETED", "DRAINED")
        assert stop["raw_receipt_sha256"] == result["raw_receipt_sha256"]
    assert sent == ["save force"]


def test_stop_before_dispatch_or_failed_connection_never_issues_write(product_save, monkeypatch):
    device, address = product_save.diagnose()
    owner = product_save.coordinator()
    exact, _ = _prepare(owner, device, address)
    admission = exact._drain_admission()
    raw = product_save.site.directory / "raw" / "config_save_force" / f"session-{admission.session_id}"
    with open_catalog_collection_scheduler() as scheduler:
        monkeypatch.setattr(save, "_open_direct", lambda *_a, **_kw: pytest.fail("undispatched stop opened a transport"))
        stopped = owner.cancel_exact_task(scheduler, admission.task_id, admission.session_id)
        assert (stopped["state"], stopped["drain"]) == ("CANCELLED", "DRAINED")
        assert owner.cancel_exact_task(scheduler, admission.task_id, admission.session_id) == stopped
        with product_save.runtime.hold_site() as (site, _, __):
            task = read_closed_collection_task(site, admission.task_id)
            history = read_collection_history_task(site, admission.task_id)
        assert task.session_id == history.session_id == admission.session_id
        assert task.outcome == history.outcome == "CANCELLED"
        assert task.completed_at_ns == history.observed_at_ns and history.raw_locator is None
        assert {path.name: path.read_bytes() for path in raw.iterdir()} == {
            "1.raw": b"", "1.receipt": b"", "2.raw": b"", "2.receipt": b"",
        }
        with pytest.raises(PermissionError):
            owner.run_scheduled(scheduler, device, address, "b" * 32, lambda: True)
        _prepare(owner, device, address, request="c" * 32)

        def fail(*_a, **_kw):
            raise ConnectionError("synthetic setup failure")

        monkeypatch.setattr(save, "_open_direct", fail)
        result = owner.run_scheduled(scheduler, device, address, "c" * 32, lambda: True)
    assert (result["outcome"], result["drain"]) == ("FAILED", "DRAINED")
    assert result["raw_receipt_sha256"] is None


@pytest.mark.parametrize("filename", ["1.raw", "2.receipt"])
@pytest.mark.parametrize("replacement", ["nonempty", "changed_id"])
def test_stop_before_dispatch_preserves_changed_raw(product_save, monkeypatch, filename, replacement):
    device, address = product_save.diagnose()
    owner = product_save.coordinator()
    exact, _ = _prepare(owner, device, address)
    admission = exact._drain_admission()
    raw = product_save.site.directory / "raw" / "config_save_force" / f"session-{admission.session_id}"
    changed = raw / filename
    if replacement == "nonempty":
        changed.write_bytes(b"x")
    else:
        real_pin = diagnostic._pin_raw_object

        def changed_identity(root, path, held, **options):
            handle, file_id = real_pin(root, path, held, **options)
            return handle, "0" * 32 if path == changed else file_id

        monkeypatch.setattr(diagnostic, "_pin_raw_object", changed_identity)
    original = changed.read_bytes()
    monkeypatch.setattr(save, "_open_direct", lambda *_a, **_kw: pytest.fail("undispatched stop opened a transport"))

    with open_catalog_collection_scheduler() as scheduler:
        with pytest.raises(PermissionError, match="undispatched configuration Raw slots changed"):
            owner.cancel_exact_task(scheduler, admission.task_id, admission.session_id)
        assert exact.unattended_state == "DRAIN_UNCONFIRMED"
        with pytest.raises(PermissionError):
            owner.run_scheduled(scheduler, device, address, "b" * 32, lambda: True)
    with product_save.runtime.hold_site() as (site, _, __):
        assert read_collection_task(site, admission.task_id).state == "ADMITTED"
        assert read_collection_history_task(site, admission.task_id) is None
    assert changed.read_bytes() == original
    with pytest.raises(PermissionError, match="earlier configuration save"):
        owner.preview(device, address)


@pytest.mark.parametrize("interrupted_state", ["ADMITTED", "DISPATCH_CLAIMED", "RUNNING", "AFTER_SEND"])
def test_startup_recovery_terminalizes_or_retains_attempt_without_replay(product_save, interrupted_state):
    device, address = product_save.diagnose()
    owner = product_save.coordinator()
    exact, _ = _prepare(owner, device, address)
    sent = product_save.connect(TimeoutError("fixture channel lost"))
    with product_save.runtime.hold_site(exclusive=True) as (site, root, held):
        admission = exact._drain_admission()
        if interrupted_state == "AFTER_SEND":
            credential = exact.pending(exact._runtime_binding.target)
            exact._capture(site, root, held, credential)
        elif interrupted_state != "ADMITTED":
            transition_collection_task(site, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
            if interrupted_state == "RUNNING":
                transition_collection_task(site, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    recovered = product_save.coordinator()
    assert recovered.recover_unfinished_on_startup() == 1
    assert recovered.recover_unfinished_on_startup() == 0
    with product_save.runtime.hold_site() as (site, _, __):
        task = read_closed_collection_task(site, exact.last_task_id)
    if interrupted_state == "AFTER_SEND":
        assert sent == ["save force"]
        assert task.outcome == "UNCONFIRMED" and task.raw_receipt_sha256
        with pytest.raises(PermissionError, match="earlier configuration save"):
            recovered.preview(device, address)
    else:
        assert not sent
        assert task.outcome == "FAILED" and task.raw_receipt_sha256 is None


@pytest.mark.parametrize("corrupt_response_receipt", [False, True])
def test_startup_recovery_reads_persisted_response_without_replaying_write(product_save, corrupt_response_receipt, monkeypatch):
    device, address = product_save.diagnose()
    owner = product_save.coordinator()
    exact, _ = _prepare(owner, device, address)
    sent = product_save.connect()
    with product_save.runtime.hold_site(exclusive=True) as (site, root, held):
        credential = exact.pending(exact._runtime_binding.target)
        exact._capture(site, root, held, credential)

    response_receipt = (product_save.site.directory / "raw" / "config_save_force"
                       / f"session-{exact._runtime_binding.admission.session_id}" / "2.receipt")
    if corrupt_response_receipt:
        response_receipt.write_bytes(b"tampered receipt")

    monkeypatch.setattr(save, "_open_direct", lambda *_a, **_kw: pytest.fail("recovery opened a transport"))
    recovered = product_save.coordinator()
    assert recovered.recover_unfinished_on_startup() == 1
    with product_save.runtime.hold_site() as (site, _, __):
        task = read_closed_collection_task(site, exact.last_task_id)
        item, payload = read_closed_collection_raw(site, exact.last_task_id)
    if corrupt_response_receipt:
        assert task.outcome == "UNCONFIRMED"
        assert item.raw_locator.endswith("/1.raw")
    else:
        assert task.outcome == "OBSERVED"
        assert task.fact_count == 0 and item.raw_locator.endswith("/2.raw")
        assert json.loads(payload)["phase"] == "RESPONSE_RECEIVED"
    assert sent == ["save force"]


def test_partial_intent_keeps_exact_device_locked_and_does_not_block_other_admission(product_save, monkeypatch):
    device, address = product_save.diagnose()
    first_owner = product_save.coordinator()
    first, _ = _prepare(first_owner, device, address, request="b" * 32)
    sent = product_save.connect()

    def partial_publication(_root, folder, *, sequence, payload, **_fields):
        (folder / f"{sequence}.raw").write_bytes(payload)
        raise RuntimeError("simulated loss before publishing receipt")

    monkeypatch.setattr(save, "publish_config_save_force_raw", partial_publication)
    with product_save.runtime.hold_site(exclusive=True) as (site, root, held):
        credential = first.pending(first._runtime_binding.target)
        first._capture(site, root, held, credential)

    second_device, second_address = product_save.diagnose("switch", address="192.0.2.82")
    second_owner = product_save.coordinator()
    second, _ = _prepare(second_owner, second_device, second_address, request="c" * 32)
    first_raw = (product_save.site.directory / "raw" / "config_save_force"
                 / f"session-{first._runtime_binding.admission.session_id}" / "1.raw")
    original = first_raw.read_bytes()
    assert original and first_raw.with_suffix(".receipt").read_bytes() == b""

    monkeypatch.setattr(save, "_open_direct", lambda *_a, **_kw: pytest.fail("recovery opened a transport"))
    recovered = product_save.coordinator()
    assert recovered.recover_unfinished_on_startup() == 1
    with product_save.runtime.hold_site() as (site, _, __):
        unresolved = read_closed_collection_task(site, first.last_task_id)
        rejected = read_closed_collection_task(site, second.last_task_id)
    assert unresolved.state == "RUNNING"
    assert rejected.state == "FAILED" and rejected.raw_receipt_sha256 is None
    with pytest.raises(PermissionError, match="earlier configuration save"):
        recovered.preview(device, address)
    assert recovered.preview(second_device, second_address)["target"]["device_id"] == second_device
    assert first_raw.read_bytes() == original and not sent


def test_child_recovers_before_mounting_and_withholds_the_write_capability_on_failure(product_save, monkeypatch):
    app = FastAPI()
    runtime = product_save.runtime
    calls = []
    monkeypatch.setattr(save.ProductRuntimeConfigSaveForceCoordinator, "recover_unfinished_on_startup",
                        lambda _: calls.append("recovered"))
    assert _install_config_save_force_owner(app, runtime) is None
    assert calls == []

    app.state.install_config_save_force = lambda owner: calls.append(owner)
    owner = _install_config_save_force_owner(app, runtime)
    assert calls == ["recovered", owner]

    def fail(_):
        raise OperationalError("fixture unavailable")

    monkeypatch.setattr(save.ProductRuntimeConfigSaveForceCoordinator, "recover_unfinished_on_startup", fail)
    assert _install_config_save_force_owner(app, runtime) is None
    assert calls == ["recovered", owner]


def test_private_child_confirmation_and_authenticated_dispatch_reach_exact_native_owner(product_save):
    device, address = product_save.diagnose("switch", 9)
    runtime, app = product_save.runtime, FastAPI()
    sent = product_save.connect()
    stopping = Event()
    site = SimpleNamespace(site_id=product_save.site.site_id, directory=product_save.site.directory, active=lambda: True)
    launch = runtime.launch_id
    common = {"site_id": str(site.site_id), "launch_id": launch,
              "device_id": str(device), "address_id": str(address)}
    dispatch = "b" * 32
    endpoint = "/api/v2/integer/catalog/config-save-force/execute"

    @app.middleware("http")
    async def test_desktop_session(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get("x-fixture-auth") == "authorized"
        return await call_next(request)

    with open_catalog_collection_scheduler() as scheduler:
        app.state.install_config_save_force = lambda owner: install_persistent_config_save_force(
            app, site, launch, owner=owner, scheduler=scheduler, launch_stopping=stopping.is_set,
        )
        owner = _install_config_save_force_owner(app, runtime)

        def private(command, **fields):
            emitted = []
            message = {"command": command, "request_id": dispatch} | common | fields
            assert config_save_force_private_command(
                message, owner=owner, store=None, site_id=site.site_id, launch_id=launch, running=lambda: True,
                emit=lambda event, **result: emitted.append({"event": event, **result}),
            )
            assert message == {} and "synthetic" not in json.dumps(emitted)
            return emitted[0]

        assert runtime_finite_private_command(
            {"command": "prepare-runtime-collection", "operation": "config-save-force"},
            coordinators={"CONFIG_SAVE_FORCE": owner}, site_id=site.site_id, launch_id=launch,
            running=lambda: True, output=None,
        ) is False
        plan = private("preview-config-save-force")["plan"]
        assert plan["target"]["device_id"] == str(device) and plan["target"]["role"] == "BACKUP"
        assert plan["profile_id"] == "h3c.comware.v9.switch.config-save-force.v1"
        assert private("preview-config-save-force", device_id=device)["status"] == "failed"
        assert private("confirm-config-save-force", confirmation_token="1" * 32)["status"] == "failed"
        prepared = private("confirm-config-save-force", confirmation_token=plan["confirmation_token"])
        assert prepared["status"] == "prepared"
        assert private("confirm-config-save-force", confirmation_token=plan["confirmation_token"])["status"] == "failed"
        credentials = {"scope": prepared["scope"], "port": 22, "username": "fixture", "password": "synthetic"}
        assert private("provide-config-save-force-credential", **(credentials | {
            "scope": prepared["scope"] | {"role": "PRIMARY"},
        }))["status"] == "failed"
        assert private("provide-config-save-force-credential", **credentials)["status"] == "accepted"
        assert sent == []

        selectors = {key: value for key, value in common.items() if key != "launch_id"}
        selectors["requested_launch_id"] = launch
        headers = {"x-fixture-auth": "authorized", "x-netconsole-config-save-force-request": dispatch}
        with TestClient(app) as client:
            assert client.post(endpoint, params=selectors).status_code == 401
            assert client.post(endpoint, params=selectors, headers={"x-fixture-auth": "authorized"}).status_code == 403
            assert client.post(endpoint, params=selectors | {"address_id": str(address + 1)}, headers=headers).status_code == 403
            assert sent == []
            verified = client.post(endpoint, params=selectors, headers=headers)
            assert verified.status_code == 200
            assert (verified.json()["status"], verified.json()["drain"]) == ("observed", "DRAINED")
            assert (verified.json()["task_id"], verified.json()["session_id"]) == (prepared["task_id"], prepared["session_id"])
            assert client.post(endpoint, params=selectors, headers=headers).status_code == 403
            stopping.set()
            assert client.post(endpoint, params=selectors, headers=headers).status_code == 503
        assert private("recover-config-save-force")["status"] == "drained"
    assert sent == ["save force"]


def test_product_catalog_owns_save_history_raw_and_shutdown(product_save, monkeypatch):
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER

    device, address = product_save.diagnose("switch", 9)
    sent = product_save.connect(TimeoutError("fixture response lost"))
    runtime, fixture_site = product_save.runtime, product_save.site
    launch, token, dispatch = runtime.launch_id, "c" * 32, "b" * 32

    @contextmanager
    def live_static_scope(enrollment, **_):
        assert enrollment == runtime.live_static_enrollment
        site = _ReadOnlySite(fixture_site.directory, fixture_site.site_id, Event(), domains=("static",))
        try:
            yield site
        finally:
            site.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_static_scope)
    scope = {"site_id": str(fixture_site.site_id), "requested_launch_id": launch}
    target = {"device_id": str(device), "address_id": str(address)}
    endpoint = "/api/v2/integer/catalog/config-save-force/execute"
    session = {DESKTOP_SESSION_HEADER: token}
    with product.open_v2_persistent_catalog(
        runtime.enrollment, session_token=token, launch_id=launch,
        live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
    ) as app, TestClient(app) as client:
        assert client.post(endpoint, params=scope | target, headers=session).status_code == 404
        owner = _install_config_save_force_owner(app, runtime)
        assert owner is not None
        with pytest.raises(PermissionError):
            app.state.install_config_save_force(product_save.coordinator())
        _prepare(owner, device, address, dispatch)
        result = client.post(endpoint, params=scope | target,
                             headers=session | {"X-NetConsole-Config-Save-Force-Request": dispatch})
        assert result.status_code == 200, result.text
        assert (result.json()["status"], result.json()["drain"]) == ("unconfirmed", "DRAINED")
        task, collection = result.json()["task_id"], result.json()["session_id"]
        task_response = client.get(f"/api/v2/integer/collection-tasks/{task}", params=scope, headers=session)
        assert task_response.status_code == 200, task_response.text
        assert task_response.json()["state"] == "UNCONFIRMED"
        history = client.get("/api/v2/integer/collection-history", headers=session, params=scope | target | {
            "operation": "CONFIG_SAVE_FORCE", "task_id": task, "collection_id": collection, "role": "BACKUP",
        })
        assert history.status_code == 200, history.text
        assert [str(record["task_id"]) for record in history.json()["items"]] == [task]
        raw = client.get(f"/api/v2/integer/collection-history/{task}/raw", params=scope, headers=session)
        assert raw.status_code == 200, raw.text
        assert raw.headers["X-NetConsole-Raw-Receipt-SHA256"] == result.json()["raw_receipt_sha256"]
        assert raw.json()["command"] == "save force"
        drained = type(owner).shutdown_drained
        monkeypatch.setattr(type(owner), "shutdown_drained", property(lambda _: False))
        assert app.state.probe_owned_shutdown() == "pending"
        monkeypatch.setattr(type(owner), "shutdown_drained", drained)
        assert app.state.probe_owned_shutdown() == "closed"
        assert client.post(endpoint, params=scope | target, headers=session).status_code == 503
    assert sent == ["save force"]
