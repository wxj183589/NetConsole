from pathlib import Path
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.api.device_operations_router import router
from netconsole.core.database import Database
from netconsole.core.feature_flags import FeatureGate
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import device_task_service
from netconsole.services.h3c_command_template import (
    CommandTemplatePreviewRequest,
    TemplatePreviewError,
    preview_command_template,
)
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.job_center.job_registry import get_handler
from netconsole.services.job_center.task_application_service import TaskApplicationService
from tests.support.job_process_test_support import FakeLocalProcessAdapter


def test_template_handles_comments_variables_loops_conditions_and_filters():
    request = CommandTemplatePreviewRequest(
        source="""{# 一条注释 #}
{# 多行
注释 #}
sysname {{ device_name | upper }} {# 行内注释 #}
{% for intf in interfaces %}
interface {{ intf.name }}
{% if intf.type == 'access' %}
 port access vlan {{ intf.vlan }}
{% else %}
 port trunk permit vlan {{ intf.vlans | join(',') }}
{% endif %}
 speed {{ intf.speed | default('auto') }}
quit
{% endfor %}
save force
""",
        schema_fields={"device_name": {"type": "string"}, "interfaces": {"type": "list"}},
        values={
            "device_name": "sw-1",
            "interfaces": [
                {"name": "GE1/0/1", "type": "access", "vlan": 10},
                {"name": "GE1/0/2", "type": "trunk", "vlans": [10, 20]},
            ],
        },
    )
    result = preview_command_template(request)
    assert result.risk == "configuration_change"
    assert result.commands == [
        "sysname SW-1", "interface GE1/0/1", "port access vlan 10", "speed auto", "quit",
        "interface GE1/0/2", "port trunk permit vlan 10,20", "speed auto", "quit", "save force",
    ]


@pytest.mark.parametrize("source", [
    "{{ missing }}",
    "{{ value.upper() }}",
    "{{ value.__class__ }}",
    "{% include 'other' %}",
    "{{ 'x' * 50000000 }}",
    "{{ value | replace('a', 'b') }}",
])
def test_template_fails_closed(source):
    with pytest.raises(TemplatePreviewError):
        preview_command_template(CommandTemplatePreviewRequest(
            source=source, schema_fields={"value": {"type": "string"}}, values={"value": "a"},
        ))


@pytest.fixture
def runtime(tmp_path: Path):
    paths = PathResolver(app_root=Path(__file__).resolve().parents[1], data_root=tmp_path)
    database = Database(paths.site_db_path("demo"))
    database.initialize()
    devices = DeviceRepository(database)
    sw_a = devices.create(Device(name="SW A", primary_address="192.0.2.1", device_type="SW", device_vendor="H3C"))
    sw_b = devices.create(Device(name="SW B", primary_address="192.0.2.2", device_type="SW", device_vendor="H3C"))
    tasks = TaskApplicationService(paths)
    adapter = FakeLocalProcessAdapter(tasks)
    app = FastAPI()
    app.state.feature_gate = FeatureGate(paths.app_root)
    app.state.task_service = tasks
    app.state.site_process_adapter = adapter
    app.state.paths = paths
    app.state.device_task_application_service = device_task_service.DeviceTaskApplicationService(tasks, adapter)
    app.state.device_management_service = SimpleNamespace(current_site_id=lambda: "demo")
    app.include_router(router)
    return TestClient(app), adapter, sw_a, sw_b


def test_task_endpoints_reject_stale_site_before_dispatch(runtime):
    client, adapter, sw_a, _ = runtime
    root = "/device-operations/tasks"
    assert client.post(root + "?expected_site=other", json={
        "kind": "diagnostic", "device_uuids": [str(sw_a.device_uuid)],
    }).status_code == 409
    assert client.post(root + "/unknown/retry?expected_site=other").status_code == 409
    assert client.get(root + "/unknown/result?expected_site=other").status_code == 409
    assert client.post(root + "/unknown/exports?format=csv&expected_site=other").status_code == 409
    assert not adapter.jobs


def test_result_groups_follow_current_inventory_within_task_site(runtime):
    client, adapter, sw_a, sw_b = runtime
    paths = client.app.state.device_task_application_service.paths
    group_repo = DeviceGroupRepository(Database(paths.site_db_path("demo")), "demo")
    group = group_repo.create("车站 / 一区")
    other_database = Database(paths.site_db_path("other"))
    other_database.initialize()
    other_group = DeviceGroupRepository(other_database, "other").create("异局点分组")
    DeviceRepository(other_database).create(Device(
        device_uuid=sw_a.device_uuid, name=sw_a.name,
        primary_address=sw_a.primary_address, group_id=other_group.id,
    ))
    task = client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_a.device_uuid, sw_b.device_uuid],
    }).json()["task_id"]
    adapter.complete(task, {"items": [
        {"device_uuid": sw_a.device_uuid, "status": "success"},
        {"device_uuid": sw_b.device_uuid, "status": "success"},
        {"device_uuid": "removed", "status": "failed", "current_device_group": {"id": 20, "name": "旧记录"}},
    ]})
    url = f"/device-operations/tasks/{task}/result?expected_site=demo"
    rows = client.get(url).json()["items"]
    assert rows[0]["current_device_group"] == {"id": None, "name": ""}
    assert rows[1]["current_device_group"] == {"id": None, "name": ""}
    assert rows[2]["current_device_group"] is None
    assert rows[0]["management_address"] == sw_a.primary_address

    devices = DeviceRepository(group_repo.database)
    sw_a.group_id = group.id
    devices.update(sw_a)
    assert client.get(url).json()["items"][0]["current_device_group"] == {
        "id": group.id, "name": "车站 / 一区",
    }
    group_repo.rename(group.id, "车站 / 二区")
    assert client.get(url).json()["items"][0]["current_device_group"]["name"] == "车站 / 二区"
    client.app.state.device_management_service.current_site_id = lambda: "other"
    assert client.get(url).status_code == 409
    assert client.get(f"/device-operations/tasks/{task}/result?expected_site=other").status_code == 404


def test_local_snapshot_tasks_resolve_current_site_device_and_latest_snapshot(runtime):
    from netconsole.repositories.config_snapshot_repository import ConfigSnapshot, ConfigSnapshotRepository

    client, adapter, sw_a, sw_b = runtime
    paths = adapter.tasks.paths
    repository = ConfigSnapshotRepository(Database(paths.site_db_path("demo")))
    def add(device, kind, stamp):
        path = paths.config_center_root("demo") / f"{device.device_uuid}-{kind}-{stamp}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#\nreturn\n", encoding="utf-8")
        return repository.create(ConfigSnapshot(None, device.id, device.device_uuid, stamp, kind, str(path), "fixture"))

    add(sw_a, "saved", "2026-01-01")
    saved = add(sw_a, "saved", "2026-01-02")
    running = add(sw_a, "running", "2026-01-03")
    add(sw_b, "running", "2026-01-04")
    for kind, expected in [
        ("config_diff", {"left_snapshot_id": saved.id, "right_snapshot_id": running.id}),
        ("config_preview", {"snapshot_ids": [saved.id]}),
    ]:
        response = client.post("/device-operations/tasks", json={"kind": kind, "device_uuids": [sw_a.device_uuid]})
        assert response.status_code == 202, response.text
        job = adapter.jobs[response.json()["task_id"]]
        assert job.params["site_name"] == "demo"
        assert {key: job.params[key] for key in expected} == expected
    unknown = client.post("/device-operations/tasks", json={"kind": "config_diff", "device_uuids": ["other-site-uuid"]})
    assert unknown.status_code == 422
    missing = client.post("/device-operations/tasks", json={"kind": "config_diff", "device_uuids": [sw_b.device_uuid]})
    assert missing.status_code == 422


def test_upgrade_lab_uses_device_job_path_and_retries_failed_result(runtime, monkeypatch):
    client, adapter, device, _ = runtime
    request = {"kind": "upgrade_lab", "device_uuids": [device.device_uuid]}
    assert client.post("/device-operations/tasks", json=request).status_code == 422
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_DEVICE_UPGRADE_LAB", "1")
    monkeypatch.setenv("NETCONSOLE_DEVICE_UPGRADE_LAB_SHA256", "0" * 64)
    response = client.post("/device-operations/tasks", json=request)
    assert response.status_code == 202, response.text
    task_id = response.json()["task_id"]
    job = adapter.jobs[task_id]
    result = get_handler(job.task_type)(JobContext.from_job(job))
    assert result["items"][0]["status"] == "failed"
    adapter.complete(task_id, result)
    monkeypatch.delenv("NETCONSOLE_DEVICE_UPGRADE_LAB_SHA256")
    monkeypatch.setenv("NETCONSOLE_DEVICE_UPGRADE_LAB_ROLLBACK", "1")
    retry = client.post(f"/device-operations/tasks/{task_id}/retry")
    assert retry.status_code == 202, retry.text
    rollback_id = retry.json()["task_id"]
    job = adapter.jobs[rollback_id]
    rollback = get_handler(job.task_type)(JobContext.from_job(job))
    assert rollback["items"][0]["upgrade_status"] == "rolled_back"
    assert rollback["items"][0]["software_version"] == "1.0"
    adapter.complete(rollback_id, rollback)
    monkeypatch.delenv("NETCONSOLE_DEVICE_UPGRADE_LAB_ROLLBACK")
    retry = client.post(f"/device-operations/tasks/{task_id}/retry")
    assert retry.status_code == 202, retry.text
    job = adapter.jobs[retry.json()["task_id"]]
    result = get_handler(job.task_type)(JobContext.from_job(job))
    assert result["items"][0]["upgrade_status"] == "verified"


def test_upgrade_lab_persists_result_from_real_worker(runtime, monkeypatch):
    from zipfile import ZipFile

    from netconsole.services.device_task_export_service import DeviceTaskExportService
    from netconsole.services.job_center.local_process_adapter import LocalProcessAdapter
    from netconsole.services.web_artifacts import WebArtifactStore
    from netconsole.services.web_export_process_adapter import WebExportProcessAdapter

    client, _, device, _ = runtime
    tasks = client.app.state.task_service
    adapter = LocalProcessAdapter(tasks)
    exporter = WebExportProcessAdapter(tasks)
    artifacts = WebArtifactStore(tasks.paths, tasks)
    client.app.state.device_task_application_service = device_task_service.DeviceTaskApplicationService(tasks, adapter)
    client.app.state.device_task_export_service = DeviceTaskExportService(
        client.app.state.device_task_application_service, exporter, artifacts,
    )
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_DEVICE_UPGRADE_LAB", "1")
    try:
        response = client.post("/device-operations/tasks", json={
            "kind": "upgrade_lab", "device_uuids": [device.device_uuid],
        })
        assert response.status_code == 202, response.text
        task_id = response.json()["task_id"]
        assert adapter.wait(task_id, timeout=20)
        result = client.get(f"/device-operations/tasks/{task_id}/result").json()
        assert result["items"][0]["upgrade_status"] == "verified"
        response = client.post(f"/device-operations/tasks/{task_id}/exports")
        assert response.status_code == 202, response.text
        export_id = response.json()["task_id"]
        assert exporter.wait(export_id, timeout=20)
        snapshot = tasks.repository("demo").get(export_id)
        path, _, _ = artifacts.open_public(site_id="demo", artifact_id=snapshot.result["artifact_id"])
        with ZipFile(path) as workbook:
            assert any(b"upgrade_lab" in workbook.read(name) for name in workbook.namelist() if name.endswith(".xml"))
    finally:
        exporter.shutdown()
        adapter.shutdown()


def test_upgrade_lab_observes_worker_cancellation_before_transition(runtime, monkeypatch):
    from netconsole.services.job_center.job_context import BackgroundTaskCancelled

    client, adapter, device, _ = runtime
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_DEVICE_UPGRADE_LAB", "1")
    response = client.post("/device-operations/tasks", json={
        "kind": "upgrade_lab", "device_uuids": [device.device_uuid],
    })
    assert response.status_code == 202, response.text
    job = adapter.jobs[response.json()["task_id"]]
    with pytest.raises(BackgroundTaskCancelled):
        get_handler(job.task_type)(JobContext.from_job(job, should_cancel=lambda: True))


def test_task_executes_registered_worker_and_retries_failed_device(runtime, monkeypatch):
    client, adapter, sw_a, sw_b = runtime
    collected = []

    def fake_collect(context, site, kind, device, facts, commands):
        collected.append((site, kind, device.device_uuid, commands))
        return {"status": "failed" if device.device_uuid == sw_b.device_uuid else "success"}

    monkeypatch.setattr(device_task_service, "_collect_device", fake_collect)
    request = {"kind": "version", "device_uuids": [sw_a.device_uuid, sw_b.device_uuid]}
    response = client.post("/device-operations/tasks", json=request)
    assert response.status_code == 202, response.text
    task_id = response.json()["task_id"]
    assert response.json()["run_id"] == task_id
    assert response.json()["lifecycle"] == "QUEUED"
    assert client.get(f"/device-operations/tasks/{task_id}/result").json()["lifecycle"] == "RUNNING"
    job = adapter.jobs[task_id]
    progress = []
    result = get_handler(job.task_type)(JobContext.from_job(
        job, progress_callback=lambda stage, current, total, payload: progress.append((current, total, payload)),
    ))
    assert {item[2] for item in collected} == {sw_a.device_uuid, sw_b.device_uuid}
    assert result["business_status"] == "PARTIAL_SUCCESS"
    assert [(current, total) for current, total, _ in progress] == [(0, 2), (1, 2), (2, 2)]
    assert progress[-1][2]["success_count"] == 1
    assert progress[-1][2]["failed_count"] == 1
    adapter.complete(task_id, result)
    shown_items = client.get(f"/device-operations/tasks/{task_id}/result").json()["items"]
    assert shown_items == [
        {**item, "current_device_group": {"id": None, "name": ""}}
        for item in result["items"]
    ]
    response = client.post(f"/device-operations/tasks/{task_id}/retry")
    assert response.status_code == 202, response.text
    retry = adapter.jobs[response.json()["task_id"]]
    assert response.json()["lifecycle"] == "RETRYING"
    assert client.get(f"/device-operations/tasks/{retry.job_id}/result").json()["lifecycle"] == "RETRYING"
    assert retry.retry_of_task_id == task_id
    assert retry.params["device_uuids"] == [sw_b.device_uuid]

    retry_path = f"/device-operations/tasks/{task_id}/retry"
    assert client.post(retry_path, params={"device_uuid": sw_a.device_uuid}).status_code == 422
    assert client.post(retry_path, params={"device_uuid": sw_b.device_uuid}).status_code == 409
    adapter.complete(retry.job_id, {"kind": "version", "items": [result["items"][1]]})
    assert client.get(f"/device-operations/tasks/{retry.job_id}/result").json()["lifecycle"] is None
    response = client.post(retry_path, params={"device_uuid": sw_b.device_uuid})
    assert response.status_code == 202
    selected_retry = adapter.jobs[response.json()["task_id"]]
    assert selected_retry.retry_of_task_id == task_id
    assert selected_retry.params["device_uuids"] == [sw_b.device_uuid]


def test_cancelled_device_task_cannot_be_retried_as_failed(runtime):
    client, adapter, sw_a, _ = runtime
    response = client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_a.device_uuid],
    })
    assert response.status_code == 202
    task_id = response.json()["task_id"]
    assert adapter.cancel_job(task_id) is True

    retry = client.post(f"/device-operations/tasks/{task_id}/retry")
    assert retry.status_code == 422
    assert "已取消任务不能重试" in retry.json()["detail"]
    assert not adapter.jobs


@pytest.mark.parametrize(("kind", "rejected", "expected"), [
    ("version", {"display version": "Permission denied"}, "failed"),
    ("lldp", {"display lldp neighbor-information list": "% Unrecognized command",
              "display lldp neighbor-information verbose": "% Permission denied"}, "failed"),
    ("diagnostic", {"display memory": "% Unrecognized command"}, "partial"),
])
def test_device_task_records_cli_rejection_in_device_result(runtime, monkeypatch, kind, rejected, expected):
    client, adapter, switch, _ = runtime
    monkeypatch.setattr(device_task_service, "run_netmiko_with_retry",
                        lambda device, execute, **kw: execute(None, SimpleNamespace(encoding="utf-8")))
    monkeypatch.setattr(device_task_service, "safe_send_command_with_paging",
                        lambda conn, command, **kw: SimpleNamespace(output=rejected.get(command, "valid response")))
    response = client.post("/device-operations/tasks", json={"kind": kind, "device_uuids": [switch.device_uuid]})
    assert response.status_code == 202
    job = adapter.jobs[response.json()["task_id"]]
    result = get_handler(job.task_type)(JobContext.from_job(job))
    adapter.complete(job.job_id, result)
    stored = client.get(f"/device-operations/tasks/{job.job_id}/result").json()
    item = stored["items"][0]
    assert item["status"] == expected
    assert stored["business_status"] == ("FAILED" if expected == "failed" else "PARTIAL_SUCCESS")
    assert stored["lifecycle"] == stored["business_status"]
    assert {row["command"]: row["output"] for row in item["command_results"] if row["status"] == "failed"} == rejected
    assert all(command in item["message"] for command in rejected)


def test_fit_ap_uses_telnet_and_role_specific_commands(runtime, monkeypatch):
    client, adapter, _, _ = runtime
    paths = client.app.state.device_task_application_service.paths
    device = DeviceRepository(Database(paths.site_db_path("demo"))).create(Device(
        name="FIT AP", primary_address="192.0.2.4", device_type="FIT-AP",
        ssh_enabled=1, telnet_enabled=1,
    ))
    attempted = []

    def connect(target_device, execute, **_kwargs):
        assert target_device.device_type == "FIT-AP"
        assert target_device.ssh_enabled == 0
        assert target_device.telnet_enabled == 1
        return execute(None, SimpleNamespace(encoding="utf-8"))

    def send(_connection, command, **_kwargs):
        attempted.append(command)
        return SimpleNamespace(output="H3C Comware Software, Version 7.1.064, Release 7165")

    monkeypatch.setattr(device_task_service, "run_netmiko_with_retry", connect)
    monkeypatch.setattr(device_task_service, "safe_send_command_with_paging", send)

    for kind, status in (("diagnostic", "success"), ("wireless", "skipped")):
        response = client.post("/device-operations/tasks", json={
            "kind": kind, "device_uuids": [device.device_uuid],
        })
        assert response.status_code == 202
        job = adapter.jobs[response.json()["task_id"]]
        item = get_handler(job.task_type)(JobContext.from_job(job))["items"][0]
        assert (item["device_uuid"], item["device_role"], item["status"]) == (
            device.device_uuid, "fit_ap", status,
        )
        adapter.complete(job.job_id, {"items": [item]})

    assert attempted == ["display version", "display interface brief"]


def test_collection_preserves_ordered_attempts_when_session_breaks(runtime, monkeypatch):
    client, _, device, _ = runtime
    service = client.app.state.device_task_application_service
    context = JobContext("device-collection", device_task_service.DEVICE_TASK_TYPE,
                         {"command_timeout": 5}, None, lambda: False, service.paths)
    outputs = iter(("first sample", "second sample"))
    attempted = []

    def execute(_, command, **kwargs):
        attempted.append(command)
        if command == "display memory":
            raise TimeoutError("设备命令执行超时")
        return SimpleNamespace(output=next(outputs))

    monkeypatch.setattr(device_task_service, "safe_send_command_with_paging", execute)
    monkeypatch.setattr(device_task_service, "run_netmiko_with_retry",
                        lambda device, operation, **kwargs: operation(None, SimpleNamespace(encoding="utf-8")))
    commands = ("display cpu-usage", "display cpu-usage", "display memory", "display version")
    result = device_task_service._collect_device(context, "demo", "custom", device, None, commands)

    assert attempted == list(commands[:3])
    assert result["status"] == "partial"
    assert [(item["command"], item["status"], item["output"]) for item in result["command_results"]] == [
        (commands[0], "success", "first sample"),
        (commands[1], "success", "second sample"),
        (commands[2], "failed", ""),
        (commands[3], "unavailable", ""),
    ]


def test_read_only_device_collection_disables_address_fallback_after_command_failure(
    runtime, monkeypatch
):
    from netconsole.services.netmiko_connection import ConnectionTarget

    client, _adapter, device, _ = runtime
    service = client.app.state.device_task_application_service
    facts = device_task_service.DeviceFactRepository(
        Database(service.paths.site_db_path("demo"))
    )
    context = JobContext(
        "device-collection-command-timeout",
        device_task_service.DEVICE_TASK_TYPE,
        {"site_name": "demo", "kind": "version", "command_timeout": 5},
        None,
        lambda: False,
        service.paths,
    )
    captured: dict[str, object] = {}

    def run_with_retry(_device, _operation, **kwargs):
        captured.update(kwargs)
        return _operation(
            object(),
            ConnectionTarget(
                protocol="SSH",
                device_type="hp_comware",
                host="192.0.2.1",
                port=22,
                username="admin",
                password="",
            ),
        )

    def fail_before_command(*_args, **_kwargs):
        raise RuntimeError("simulated command timeout")

    monkeypatch.setattr(
        device_task_service,
        "safe_send_command_with_paging",
        fail_before_command,
    )

    monkeypatch.setattr(device_task_service, "run_netmiko_with_retry", run_with_retry)

    with pytest.raises(RuntimeError, match="simulated command timeout"):
        device_task_service._collect_device(
            context, "demo", "version", device, facts, ("display version",)
        )

    assert captured["check_cancelled"] == context.check_cancelled


@pytest.mark.parametrize(("target_count", "fail", "business_status"), [
    (1, False, "SUCCESS"),
    (2, False, "SUCCESS"),
    (2, True, "FAILED"),
])
def test_device_task_terminal_outcome_matrix(runtime, monkeypatch, target_count, fail, business_status):
    client, adapter, first, second = runtime

    def collect(_context, _site, _kind, device, _facts, _commands):
        if fail:
            raise TimeoutError(f"fixture timeout for {device.name}")
        return {"status": "success"}

    monkeypatch.setattr(device_task_service, "_collect_device", collect)
    response = client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [first.device_uuid, second.device_uuid][:target_count],
    })
    assert response.status_code == 202, response.text
    job = adapter.jobs[response.json()["task_id"]]
    result = get_handler(job.task_type)(JobContext.from_job(job))
    assert result["business_status"] == business_status
    adapter.complete(job.job_id, result)
    assert client.get(f"/device-operations/tasks/{job.job_id}/result").json()["lifecycle"] == (
        "SUCCEEDED" if business_status == "SUCCESS" else "FAILED"
    )
    assert result["failed" if fail else "success"] == target_count
    if fail:
        assert result["primary_failure_reason"] == f"fixture timeout for {first.name}"


def test_task_rejects_unknown_target_and_configuration_commands(runtime):
    client, adapter, sw_a, _ = runtime
    request = {"kind": "custom", "device_uuids": [sw_a.device_uuid]}
    assert client.post("/device-operations/tasks", json={**request, "template": {"source": "save force"}}).status_code == 422
    response = client.post("/device-operations/tasks", json={
        **request, "device_uuids": ["different-site"], "template": {"source": "display version"},
    })
    assert response.status_code == 422


def test_device_workers_share_site_and_uuid_resource_guard(runtime):
    from netconsole.services.background_job import BackgroundJob
    from netconsole.services.job_center.task_application_service import TaskResourceConflictError

    client, adapter, sw_a, sw_b = runtime
    service = client.app.state.task_service
    adapter.start_job(BackgroundJob(
        job_id="config-owner", task_type="config_web_snapshot_fetch",
        params={"site_name": "demo", "owner": "web_config_collection", "device_uuid": sw_a.device_uuid},
    ))
    with pytest.raises(TaskResourceConflictError):
        service.prepare(BackgroundJob(
            job_id="diagnostic-owner", task_type="device_diagnostic_download",
            params={"site_name": "demo", "owner": "web_device_management", "device_uuids": [sw_a.device_uuid]},
        ))
    assert client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_a.device_uuid],
    }).status_code == 409
    assert client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_b.device_uuid],
    }).status_code == 202
    adapter.complete("config-owner", {})
    assert client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_a.device_uuid],
    }).status_code == 202


def test_persisted_one_time_schedule_recovers_and_dispatches_once(runtime):
    client, adapter, sw_a, _ = runtime
    tasks = client.app.state.task_service
    scheduled_at = datetime.now(UTC) + timedelta(minutes=1)
    request = {"kind": "version", "device_uuids": [sw_a.device_uuid], "scheduled_at": scheduled_at.isoformat()}
    response = client.post("/device-operations/tasks", json=request)
    assert response.status_code == 202, response.text
    task_id = response.json()["task_id"]
    assert task_id not in adapter.jobs
    restarted = device_task_service.DeviceTaskApplicationService(tasks, adapter)
    pending = restarted.list_schedules("demo")[0]
    assert pending.status == "WAITING"
    assert pending.next_execution_at == scheduled_at
    assert pending.execution_round == 0
    assert pending.execution_task_id is None
    pending_api = client.get("/device-operations/schedules").json()[0]
    assert pending_api["next_execution_at"] == scheduled_at.isoformat().replace("+00:00", "Z")
    assert pending_api["execution_round"] == 0
    assert response.json()["lifecycle"] == "CREATED"
    assert restarted.list_schedules("another") == []
    restarted.dispatch_schedules("demo", now=scheduled_at - timedelta(seconds=1))
    assert task_id not in adapter.jobs
    manual = client.post("/device-operations/tasks", json={"kind": "version", "device_uuids": [sw_a.device_uuid]})
    assert manual.status_code == 202
    restarted.dispatch_schedules("demo", now=scheduled_at)
    assert restarted.list_schedules("demo")[0].status == "WAITING"
    adapter.complete(manual.json()["task_id"], {})
    restarted.dispatch_schedules("demo", now=scheduled_at)
    submitted = restarted.list_schedules("demo")[0]
    assert submitted.status == "SUBMITTED"
    assert submitted.next_execution_at is None
    assert submitted.execution_round == 1
    assert submitted.execution_task_id == task_id
    assert submitted.execution_run_id == task_id
    assert submitted.execution_status == "RUNNING"
    assert adapter.jobs[task_id].trigger_source == "scheduler"
    assert adapter.jobs[task_id].params["device_uuids"] == [sw_a.device_uuid]
    started = adapter.jobs[task_id]
    restarted.dispatch_schedules("demo", now=scheduled_at)
    assert adapter.jobs[task_id] is started


def test_running_submitted_schedule_cannot_be_deleted_until_task_is_terminal(runtime):
    client, adapter, sw_a, _ = runtime
    scheduled_at = datetime.now(UTC) + timedelta(minutes=1)
    response = client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_a.device_uuid], "scheduled_at": scheduled_at.isoformat(),
    })
    task_id = response.json()["task_id"]
    service = client.app.state.device_task_application_service
    service.dispatch_schedules("demo", now=scheduled_at)

    blocked = client.delete(f"/device-operations/schedules/{task_id}")
    assert blocked.status_code == 409
    assert "先停止并排空" in blocked.json()["detail"]
    assert service.list_schedules("demo")[0].status == "SUBMITTED"

    adapter.complete(task_id, {"kind": "version", "business_status": "SUCCESS", "items": []})
    finished = service.list_schedules("demo")[0]
    assert finished.execution_status == "COMPLETED"
    assert finished.last_execution_at
    assert finished.execution_result == "SUCCESS"

    assert client.delete(f"/device-operations/schedules/{task_id}").status_code == 204
    assert service.list_schedules("demo") == []
    # Deleting the schedule only removes future admission; task evidence stays.
    assert client.get(f"/device-operations/tasks/{task_id}/result").status_code == 200


def test_cancel_pending_schedule_keeps_it_from_dispatch(runtime):
    client, adapter, sw_a, _ = runtime
    scheduled_at = datetime.now(UTC) + timedelta(minutes=1)
    response = client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_a.device_uuid], "scheduled_at": scheduled_at.isoformat(),
    })
    task_id = response.json()["task_id"]
    assert client.delete(f"/device-operations/schedules/{task_id}").status_code == 204
    service = client.app.state.device_task_application_service
    service.dispatch_schedules("demo", now=scheduled_at)
    assert service.list_schedules("demo")[0].status == "CANCELLED"
    assert task_id not in adapter.jobs


def test_schedule_recovers_when_task_exists_before_plan_write(runtime, monkeypatch):
    client, adapter, sw_a, _ = runtime
    service = client.app.state.device_task_application_service
    scheduled_at = datetime.now(UTC) + timedelta(minutes=1)
    response = client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_a.device_uuid], "scheduled_at": scheduled_at.isoformat(),
    })
    task_id = response.json()["task_id"]
    with monkeypatch.context() as patch:
        def fail_write(*_args):
            raise OSError("simulated loss before plan update")

        patch.setattr(service, "_write_schedules", fail_write)
        with pytest.raises(OSError):
            service.dispatch_schedules("demo", now=scheduled_at)
    first_job = adapter.jobs[task_id]
    assert service.list_schedules("demo")[0].status == "WAITING"
    recovered = device_task_service.DeviceTaskApplicationService(client.app.state.task_service, adapter)
    recovered.dispatch_schedules("demo", now=scheduled_at)
    assert recovered.list_schedules("demo")[0].status == "SUBMITTED"
    assert adapter.jobs[task_id] is first_job


def test_task_scope_limits_and_settings(runtime, monkeypatch):
    client, adapter, sw_a, sw_b = runtime
    service = client.app.state.device_task_application_service
    monkeypatch.setattr(device_task_service, "RailInfrastructureRepository", lambda database: SimpleNamespace(
        read=lambda: SimpleNamespace(organization_initialized=True, nodes=[
            {"uid": "root", "name": "Root", "kind": "line"},
            {"uid": "child", "name": "Child", "kind": "station", "parent_uid": "root"},
        ]),
        organization_catalog=lambda site: SimpleNamespace(devices=[
            SimpleNamespace(device_uuid=sw_a.device_uuid, node_uids=["child"]),
            SimpleNamespace(device_uuid=sw_b.device_uuid, node_uids=["elsewhere"]),
        ]),
    ))
    reference = service.start("demo", device_task_service.DeviceTaskRequest(
        kind="version", organization_uid="root", concurrency=1, command_timeout=15,
    ))
    job = adapter.jobs[reference.task_id]
    assert job.params["device_uuids"] == [sw_a.device_uuid]
    assert job.params["concurrency"] == 1
    assert job.params["command_timeout"] == 15
    with pytest.raises(ValueError, match="其中一项"):
        service.start("demo", device_task_service.DeviceTaskRequest(
            kind="version", device_uuids=[sw_a.device_uuid], group_id="all",
        ))
    with pytest.raises(ValueError, match="结束后"):
        service.retry("demo", reference.task_id)
    assert client.post("/device-operations/tasks", json={
        "kind": "version", "device_uuids": [sw_a.device_uuid], "concurrency": 9,
    }).status_code == 422


def test_task_result_export_uses_worker_and_preserves_long_output(runtime):
    import json
    from openpyxl import load_workbook
    from netconsole.services.device_task_export_service import DeviceTaskExportService
    from netconsole.services.export.export_handlers import run_generic_export_handler
    from netconsole.services.web_artifacts import WebArtifactStore

    client, adapter, sw_a, _ = runtime
    devices = client.app.state.device_task_application_service
    reference = devices.start("demo", device_task_service.DeviceTaskRequest(
        kind="version", device_uuids=[sw_a.device_uuid],
    ))
    exports = []
    service = DeviceTaskExportService(
        devices, SimpleNamespace(start_export=lambda job, **kwargs: exports.append(job)),
        WebArtifactStore(devices.paths, devices.task_service),
    )
    with pytest.raises(ValueError, match="结束后"):
        service.start("demo", reference.task_id)
    item = {"device_uuid": sw_a.device_uuid, "status": "success", "output": "数据" * 20000}
    adapter.complete(reference.task_id, {"kind": "version", "items": [item]})
    service.start("demo", reference.task_id)
    job = exports[0]
    assert job.site_name == "demo"
    from dataclasses import replace
    job = replace(job, tmp_path=job.output_path + ".tmp")
    run_generic_export_handler(job)
    sheet = load_workbook(job.output_path)["设备任务结果"]
    header_row = next(row for row in range(1, 6) if sheet.cell(row, 1).value == "任务 ID")
    assert sheet.cell(header_row + 1, 1).value == reference.task_id
    reconstructed = "".join(sheet.cell(row, 12).value for row in range(header_row + 1, sheet.max_row + 1))
    assert json.loads(reconstructed) == item


def test_cancelled_task_does_not_contact_devices(runtime, monkeypatch):
    from netconsole.services.job_center.job_context import BackgroundTaskCancelled

    client, adapter, sw_a, _ = runtime
    service = client.app.state.device_task_application_service
    reference = service.start("demo", device_task_service.DeviceTaskRequest(
        kind="version", device_uuids=[sw_a.device_uuid], concurrency=1,
    ))
    contacted = []
    monkeypatch.setattr(device_task_service, "_collect_device", lambda *args: contacted.append(args))
    with pytest.raises(BackgroundTaskCancelled):
        get_handler(device_task_service.DEVICE_TASK_TYPE)(
            JobContext.from_job(adapter.jobs[reference.task_id], should_cancel=lambda: True),
        )
    assert contacted == []


def test_cancelled_batch_does_not_enqueue_next_device(runtime, monkeypatch):
    from netconsole.services.job_center.job_context import BackgroundTaskCancelled

    client, adapter, first, second = runtime
    service = client.app.state.device_task_application_service
    reference = service.start("demo", device_task_service.DeviceTaskRequest(
        kind="version", device_uuids=[first.device_uuid, second.device_uuid], concurrency=1,
    ))
    submitted = []
    cancelled = False

    class RecordingExecutor(device_task_service.ThreadPoolExecutor):
        def submit(self, fn, device_uuid):
            submitted.append(device_uuid)
            return super().submit(fn, device_uuid)

    def collect(*_args):
        nonlocal cancelled
        cancelled = True
        return {"status": "success"}

    monkeypatch.setattr(device_task_service, "ThreadPoolExecutor", RecordingExecutor)
    monkeypatch.setattr(device_task_service, "_collect_device", collect)
    with pytest.raises(BackgroundTaskCancelled):
        get_handler(device_task_service.DEVICE_TASK_TYPE)(
            JobContext.from_job(adapter.jobs[reference.task_id], should_cancel=lambda: cancelled),
        )
    assert submitted == [first.device_uuid]


@pytest.mark.parametrize("format", [None, "csv", "json"])
def test_task_result_export_completes_public_artifact(runtime, format):
    import csv
    import json
    from time import monotonic, sleep
    from netconsole.services.device_task_export_service import DeviceTaskExportService
    from netconsole.services.web_artifacts import WebArtifactStore
    from netconsole.services.web_export_process_adapter import WebExportProcessAdapter

    client, adapter, sw_a, _ = runtime
    devices = client.app.state.device_task_application_service
    reference = devices.start("demo", device_task_service.DeviceTaskRequest(
        kind="version", device_uuids=[sw_a.device_uuid],
    ))
    adapter.complete(reference.task_id, {"kind": "version", "items": [
        {"device_uuid": sw_a.device_uuid, "status": "success"},
    ]})
    artifacts = WebArtifactStore(devices.paths, devices.task_service)
    export_adapter = WebExportProcessAdapter(devices.task_service)
    client.app.state.device_task_export_service = DeviceTaskExportService(devices, export_adapter, artifacts)
    response = client.post(
        f"/device-operations/tasks/{reference.task_id}/exports",
        params={"format": format} if format else {},
    )
    assert response.status_code == 202, response.text
    export = response.json()
    deadline = monotonic() + 20
    snapshot = None
    while monotonic() < deadline:
        snapshot = devices.task_service.repository("demo").get(export["task_id"])
        if snapshot and snapshot.result.get("sha256"):
            break
        sleep(0.1)
    assert snapshot.status.value == "COMPLETED", snapshot
    path, name, _ = artifacts.open_public(site_id="demo", artifact_id=snapshot.result["artifact_id"])
    assert path.is_file()
    assert name.endswith(f".{format or 'xlsx'}")
    if format == "csv":
        with path.open(encoding="utf-8-sig", newline="") as file:
            marker, metadata = next(csv.reader(file))
            assert marker == "#NETCONSOLE_META"
            assert json.loads(metadata)["file_type"] == "csv"
            rows = list(csv.DictReader(file))
        assert len(rows) == 1
        assert rows[0]["设备 UUID"] == sw_a.device_uuid
        assert json.loads(rows[0]["完整结果 JSON"])["status"] == "success"
    elif format == "json":
        result = json.loads(path.read_text(encoding="utf-8"))
        assert result["kind"] == "version"
        assert result["items"][0]["device_uuid"] == sw_a.device_uuid


def test_saved_template_versions_preview_and_parameter_binding(runtime):
    client, adapter, sw_a, _ = runtime
    definition = {
        "name": "交换机接口查询",
        "category": "光模块",
        "source": "display transceiver diagnosis interface {{ interface }}",
        "schema_fields": {"interface": {"type": "interface"}},
        "device_roles": ["switch"],
    }
    saved = client.post("/device-operations/templates", json=definition)
    assert saved.status_code == 201, saved.text
    template_id = saved.json()["template_id"]
    parameters = {
        "template_id": template_id, "version": 1,
        "values": {"interface": "GigabitEthernet1/0/1"},
    }
    assert client.get("/device-operations/templates").json() == [saved.json()]
    preview = client.post("/device-operations/templates/saved-preview", json=parameters)
    assert preview.status_code == 200, preview.text
    assert preview.json()["commands"] == ["display transceiver diagnosis interface GigabitEthernet1/0/1"]
    task = {"kind": "custom", "device_uuids": [sw_a.device_uuid]}
    digest = preview.json()["preview_digest"]
    changed = {**parameters, "values": {"interface": "GigabitEthernet1/0/2"}, "preview_digest": digest}
    assert client.post("/device-operations/tasks", json={**task, "saved_template": changed}).status_code == 422
    good = {**parameters, "preview_digest": digest}
    response = client.post("/device-operations/tasks", json={**task, "saved_template": good})
    assert response.status_code == 202, response.text
    frozen = adapter.jobs[response.json()["task_id"]].params
    assert frozen["template"] == {"template_id": template_id, "version": 1, "device_roles": ["switch"]}
    assert frozen["commands"] == preview.json()["commands"]
    task_id = response.json()["task_id"]
    adapter.complete(task_id, {
        "kind": "custom", "commands": frozen["commands"], "template": frozen["template"],
        "items": [{"device_uuid": sw_a.device_uuid, "status": "failed"}],
    })
    retry = client.post(f"/device-operations/tasks/{task_id}/retry")
    assert retry.status_code == 202, retry.text
    retry_job = adapter.jobs[retry.json()["task_id"]]
    assert retry_job.params["commands"] == frozen["commands"]
    assert retry_job.params["template"] == frozen["template"]
    assert retry_job.retry_of_task_id == task_id

    template_path = f"/device-operations/templates/{template_id}"
    disabled = client.put(f"{template_path}?expected_version=1", json={**definition, "enabled": False})
    assert disabled.status_code == 200, disabled.text
    assert [item["version"] for item in client.get(f"{template_path}/versions").json()] == [2, 1]
    assert client.put(f"{template_path}?expected_version=1", json=definition).status_code == 409
    assert client.post("/device-operations/templates/saved-preview", json=parameters).status_code == 409
    assert client.post("/device-operations/tasks", json={**task, "saved_template": good}).status_code == 409
    assert client.post(f"/device-operations/tasks/{task_id}/retry").status_code == 422

    client.app.state.device_management_service = SimpleNamespace(current_site_id=lambda: "another")
    assert client.get("/device-operations/templates").json() == []
    assert client.get(f"{template_path}/versions").status_code == 404


def test_configuration_generation_freezes_preview_without_connecting(runtime, monkeypatch):
    from time import monotonic, sleep

    from netconsole.services.device_task_export_service import DeviceTaskExportService
    from netconsole.services.web_artifacts import WebArtifactStore
    from netconsole.services.web_export_process_adapter import WebExportProcessAdapter

    client, adapter, sw_a, _ = runtime
    definition = {"name": "配置草稿", "source": "sysname {{ name }}",
                  "command_type": "configuration_change", "schema_fields": {"name": {"type": "string"}}}
    saved = client.post("/device-operations/templates?offline_configuration=true", json=definition)
    assert saved.status_code == 201, saved.text
    selection = {"template_id": saved.json()["template_id"], "version": 1, "values": {"name": "review-switch"}}
    preview = client.post("/device-operations/templates/saved-preview", json=selection)
    assert preview.status_code == 200, preview.text
    payload = {"kind": "config_generate", "device_uuids": [sw_a.device_uuid],
               "saved_template": {**selection, "preview_digest": "0" * 64}}
    assert client.post("/device-operations/tasks", json=payload).status_code == 422
    payload["saved_template"]["preview_digest"] = preview.json()["preview_digest"]
    response = client.post("/device-operations/tasks", json=payload)
    assert response.status_code == 202, response.text
    def unexpected(*args, **kwargs):
        pytest.fail("Configuration generation must not enter collection")

    monkeypatch.setattr(device_task_service, "_collect_device", unexpected)
    job = adapter.jobs[response.json()["task_id"]]
    result = get_handler(job.task_type)(JobContext.from_job(job))
    assert result["commands"] == ["sysname review-switch"]
    assert result["business_status"] == "SUCCESS"
    adapter.complete(job.job_id, result)
    devices = client.app.state.device_task_application_service
    artifacts = WebArtifactStore(devices.paths, devices.task_service)
    exporter = DeviceTaskExportService(devices, WebExportProcessAdapter(devices.task_service), artifacts)
    exported = exporter.start("demo", job.job_id)
    deadline = monotonic() + 20
    while monotonic() < deadline:
        snapshot = devices.task_service.repository("demo").get(exported["task_id"])
        if snapshot and snapshot.result.get("sha256"):
            break
        sleep(0.1)
    assert snapshot.status.value == "COMPLETED", snapshot
    path, name, _ = artifacts.open_public(site_id="demo", artifact_id=snapshot.result["artifact_id"])
    assert name.endswith(".txt")
    assert path.read_text(encoding="utf-8") == "sysname review-switch\n"


@pytest.mark.parametrize(("include_compatible", "outcome"), [
    (True, "PARTIAL_SUCCESS"),
    (False, "NO_EFFECTIVE_TARGET"),
])
def test_configuration_generation_respects_template_platform_and_roles(
    runtime, monkeypatch, include_compatible, outcome,
):
    client, adapter, switch, _ = runtime
    service = client.app.state.device_task_application_service
    repository = DeviceRepository(Database(service.paths.site_db_path("demo")))
    wrong_vendor = repository.create(Device(
        name="Huawei switch", primary_address="192.0.2.3", device_type="SW", device_vendor="Huawei",
    ))
    wrong_role = repository.create(Device(
        name="H3C AC", primary_address="192.0.2.4", device_type="AC", device_vendor="H3C",
    ))
    saved = client.post("/device-operations/templates?offline_configuration=true", json={
        "name": "交换机配置草稿", "source": "sysname review-switch",
        "command_type": "configuration_change", "device_roles": ["switch"],
    })
    assert saved.status_code == 201, saved.text
    selection = {"template_id": saved.json()["template_id"], "version": 1, "values": {}}
    preview = client.post("/device-operations/templates/saved-preview", json=selection)
    assert preview.status_code == 200, preview.text
    targets = [switch.device_uuid] if include_compatible else []
    response = client.post("/device-operations/tasks", json={
        "kind": "config_generate",
        "device_uuids": [*targets, wrong_vendor.device_uuid, wrong_role.device_uuid],
        "saved_template": {**selection, "preview_digest": preview.json()["preview_digest"]},
    })
    assert response.status_code == 202, response.text

    def unexpected(*args, **kwargs):
        pytest.fail("Offline configuration generation must not connect to devices")

    monkeypatch.setattr(device_task_service, "_collect_device", unexpected)
    job = adapter.jobs[response.json()["task_id"]]
    result = get_handler(job.task_type)(JobContext.from_job(job))
    assert result["business_status"] == outcome
    assert result["success"] == int(include_compatible)
    assert result["skipped"] == 2
    wrong_vendor_result, wrong_role_result = result["items"][-2:]
    assert wrong_vendor_result["device_uuid"] == wrong_vendor.device_uuid
    assert wrong_vendor_result["message"] == "配置模板仅适用于 H3C Comware 设备"
    assert wrong_role_result["device_uuid"] == wrong_role.device_uuid
    assert wrong_role_result["message"] == "设备类型不在模板适用范围内"


def test_saved_template_allows_configuration_preview_only(runtime):
    from netconsole.services.command_template_library import CommandTemplateDefinition

    client, adapter, sw_a, _ = runtime
    definition = {
        "name": "写配置预览", "source": "save force", "command_type": "configuration_change",
    }
    assert client.post("/device-operations/templates", json=definition).status_code == 422
    # Historical records remain readable without going through the current save policy.
    repository = client.app.state.device_task_application_service.template_library("demo").repository
    saved = repository.save(CommandTemplateDefinition(**definition).model_dump(mode="json"),
                            template_id=None, expected_version=None)
    selection = {"template_id": saved["template_id"], "version": saved["version"], "values": {}}
    preview = client.post("/device-operations/templates/saved-preview", json=selection)
    assert preview.status_code == 200
    assert preview.json()["risk"] == "configuration_change"
    response = client.post("/device-operations/tasks", json={
        "kind": "custom", "device_uuids": [sw_a.device_uuid],
        "saved_template": {**selection, "preview_digest": preview.json()["preview_digest"]},
    })
    assert response.status_code == 422
    assert not adapter.jobs

    read_only = repository.save(CommandTemplateDefinition(**{
        "name": "只读预览", "source": "display version", "command_type": "configuration_change",
    }).model_dump(mode="json"), template_id=None, expected_version=None)
    mismatch = client.post("/device-operations/templates/saved-preview", json={
        "template_id": read_only["template_id"], "version": 1, "values": {},
    })
    assert mismatch.status_code == 422
    assert client.put(f"/device-operations/templates/{saved['template_id']}?expected_version=1",
                      json=definition).status_code == 422


@pytest.mark.parametrize("source", [
    "save force", "{% if enabled %}display version{% else %}save force{% endif %}",
    "{% for port in interfaces %}system-view\n{% endfor %}",
    "{{ command }}", "display {{ query }}", "{# empty #}",
])
def test_saved_template_rejects_unsafe_content_despite_readonly_declaration(runtime, source):
    client, _, _, _ = runtime
    response = client.post("/device-operations/templates", json={
        "name": "静态只读检查", "source": source, "command_type": "read_only",
    })
    assert response.status_code == 422


def test_saved_template_checks_safe_conditions_and_loops(runtime):
    client, _, _, _ = runtime
    response = client.post("/device-operations/templates", json={
        "name": "只读分支", "source": "{% if enabled %}display version\n{% else %}display cpu-usage\n{% endif %}"
        "{% for interface in interfaces %}display transceiver diagnosis interface {{ interface }}\n{% endfor %}",
        "schema_fields": {"enabled": {"type": "boolean"}, "interfaces": {"type": "list"}},
    })
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("kind", ["wireless", "mesh"])
def test_ac_task_parses_existing_formats_without_current_writes(runtime, monkeypatch, kind):
    from netconsole.services import device_task_ac_collection

    client, adapter, sw_a, _ = runtime
    service = client.app.state.device_task_application_service
    database = Database(service.paths.site_db_path("demo"))
    ac = DeviceRepository(database).create(Device(
        name="AC", primary_address="192.0.2.10", device_type="AC", device_vendor="H3C",
    ))
    fixture_root = Path(__file__).parent / "fixtures" / "h3c"
    outputs = {
        "display version": "H3C Comware Software, Version 7.1.070, Alpha 1234",
        "display clock": "12:00:00 Beijing Tue 07/14/2026",
        "display wlan mesh-link ap": "AP name: AP-Online\n"
        "MR-CT 1000-0000-0012 0000-0001-0001 Forwarding 52 120/100\n",
    }
    for command, name in (("display wlan ap all", "display_wlan_ap_all.txt"),
                          ("display wlan ap all address", "display_wlan_ap_all_address.txt"),
                          ("display wlan ap all radio", "display_wlan_ap_all_radio.txt")):
        outputs[command] = (fixture_root / name).read_text(encoding="utf-8")
    executed = []

    def send(connection, command, **kwargs):
        executed.append(command)
        assert command.startswith("display ")
        return SimpleNamespace(output=outputs[command])

    monkeypatch.setattr(device_task_ac_collection, "safe_send_command_with_paging", send)
    monkeypatch.setattr(device_task_ac_collection, "run_netmiko_with_retry",
                        lambda device, execute, **kwargs: execute(None, SimpleNamespace(encoding="utf-8")))
    with database.connect_readonly() as conn:
        before = conn.execute("SELECT COUNT(*) FROM ac_fit_ap_resources").fetchone()[0]
    response = client.post("/device-operations/tasks", json={
        "kind": kind, "device_uuids": [ac.device_uuid, sw_a.device_uuid],
    })
    assert response.status_code == 202, response.text
    job = adapter.jobs[response.json()["task_id"]]
    result = get_handler(job.task_type)(JobContext.from_job(job))
    assert result["items"][0]["status"] == "success", result
    assert result["items"][0]["record_count"] > 0
    assert result["items"][1]["status"] == "skipped"
    assert len(executed) == (4 if kind == "wireless" else 2)
    with database.connect_readonly() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ac_fit_ap_resources").fetchone()[0] == before


@pytest.mark.parametrize("output,expected", [
    ("Total records: 0", "success"), ("unrecognized output", "failed"),
    ("% Unrecognized command", "skipped"),
    ("WMESH is not configured.", "skipped"),
])
def test_mesh_task_empty_and_unparseable_results(runtime, monkeypatch, output, expected):
    from netconsole.services import device_task_ac_collection

    client, _, _, _ = runtime
    service = client.app.state.device_task_application_service
    context = JobContext("mesh", "device_maintenance_collection", {}, None, None, service.paths)
    device = Device(name="AC", device_type="AC", device_vendor="H3C")
    commands = []

    def send(connection, command, **kwargs):
        commands.append(command)
        if command == "display clock":
            return SimpleNamespace(output="12:00:00 Beijing Tue 07/14/2026")
        if command == "display wlan mesh-link ap":
            return SimpleNamespace(output="% Unrecognized command")
        return SimpleNamespace(output=output)

    monkeypatch.setattr(device_task_ac_collection, "safe_send_command_with_paging", send)
    monkeypatch.setattr(device_task_ac_collection, "run_netmiko_with_retry",
                        lambda device, execute, **kwargs: execute(None, SimpleNamespace(encoding="utf-8")))
    result = device_task_ac_collection.collect_ac_task(context, "demo", "mesh", device)
    assert result["status"] == expected
    assert commands == ["display clock", "display wlan mesh-link ap", "display wlan mesh-link ap all"]


@pytest.mark.parametrize("denied_command", ["display wlan ap all address", "display wlan ap all radio"])
def test_wireless_zero_ap_does_not_hide_permission_failure(runtime, monkeypatch, denied_command):
    from netconsole.services import device_task_ac_collection

    client, adapter, _, _ = runtime
    service = client.app.state.device_task_application_service
    ac = DeviceRepository(Database(service.paths.site_db_path("demo"))).create(Device(
        name="AC", device_type="AC", device_vendor="H3C", primary_address="192.0.2.10",
    ))
    executed = []

    def send(connection, command, **kwargs):
        executed.append(command)
        if command == "display version":
            output = "H3C Comware Software, Version 7.1.070, Release 1234"
        elif command == denied_command:
            output = "Permission denied"
        else:
            output = "Total number of APs: 0"
        return SimpleNamespace(output=output)

    monkeypatch.setattr(device_task_ac_collection, "safe_send_command_with_paging", send)
    monkeypatch.setattr(device_task_ac_collection, "run_netmiko_with_retry",
                        lambda device, execute, **kwargs: execute(None, SimpleNamespace(encoding="utf-8")))
    response = client.post("/device-operations/tasks", json={"kind": "wireless", "device_uuids": [ac.device_uuid]})
    assert response.status_code == 202
    job = adapter.jobs[response.json()["task_id"]]
    result = get_handler(job.task_type)(JobContext.from_job(job))
    assert result["business_status"] == "FAILED"
    assert result["items"][0]["status"] == "failed"
    assert denied_command in result["items"][0]["message"]
    assert executed[-1] == denied_command


@pytest.mark.parametrize("known_version", [True, False])
def test_wireless_address_fallback_and_unknown_version_skip(runtime, monkeypatch, known_version):
    from netconsole.services import device_task_ac_collection

    client, _, _, _ = runtime
    service = client.app.state.device_task_application_service
    context = JobContext("wireless", "device_maintenance_collection", {}, None, None, service.paths)
    device = Device(name="AC", device_type="AC", device_vendor="H3C")
    executed = []
    fixture_root = Path(__file__).parent / "fixtures" / "h3c"

    def send(connection, command, **kwargs):
        executed.append(command)
        if command == "display version":
            output = "H3C Comware Software, Version 7.1.070, Alpha 1234" if known_version else "Unknown OS"
        elif command == "display wlan ap all address":
            output = "% Unrecognized command"
        else:
            name = "display_wlan_ap_all_address.txt" if command == "display wlan ap address" else command.replace(" ", "_") + ".txt"
            output = (fixture_root / name).read_text(encoding="utf-8")
        return SimpleNamespace(output=output)

    monkeypatch.setattr(device_task_ac_collection, "safe_send_command_with_paging", send)
    monkeypatch.setattr(device_task_ac_collection, "run_netmiko_with_retry",
                        lambda device, execute, **kwargs: execute(None, SimpleNamespace(encoding="utf-8")))
    result = device_task_ac_collection.collect_ac_task(context, "demo", "wireless", device)
    if known_version:
        assert result["status"] == "success"
        assert executed == ["display version", "display wlan ap all", "display wlan ap all address",
                            "display wlan ap address", "display wlan ap all radio"]
    else:
        assert result["status"] == "skipped"
        assert executed == ["display version"]


def test_saved_template_accepts_standard_h3c_ten_gigabit_interface(runtime):
    client, adapter, _sw_a, _sw_b = runtime
    response = client.post("/device-operations/templates/preview", json={
        "source": "display transceiver diagnosis interface {{ interface }}",
        "schema_fields": {"interface": {"type": "interface"}},
        "values": {"interface": "Ten-GigabitEthernet1/0/1"},
    })
    assert response.status_code == 200
    assert response.json()["risk"] == "read_only"
    assert not adapter.jobs
    assert not adapter.jobs
    response = client.post("/device-operations/templates/preview", json={
        "source": "display transceiver diagnosis interface {{ interface }}",
        "schema_fields": {"interface": {"type": "interface"}},
        "values": {"interface": "GigabitEthernet1/0/1\nsave force"},
    })
    assert response.status_code == 422


def test_preflight_group_membership_and_site_are_rechecked(runtime):
    client, adapter, sw_a, _ = runtime
    service = client.app.state.device_task_application_service
    repo = DeviceRepository(Database(service.paths.site_db_path("demo")))
    sw_a.ssh_username = "fixture"
    sw_a.ssh_password = "fixture"
    repo.update(sw_a)
    payload = {"kind": "diagnostic", "group_id": "all"}
    endpoint = "/device-operations/tasks"
    assert client.post(endpoint + "/preflight?expected_site=elsewhere", json=payload).status_code == 409
    plan = client.post(endpoint + "/preflight?expected_site=demo", json=payload)
    assert plan.status_code == 200, plan.text
    rows = {row["device_uuid"]: row for row in plan.json()["targets"]}
    assert rows[sw_a.device_uuid]["eligible"] is True
    assert sum(row["eligible"] for row in rows.values()) == 1
    assert "password" not in plan.text
    repo.create(Device(name="new device", primary_address="192.0.2.90"))
    response = client.post(endpoint + "?expected_site=demo", json={**payload, "target_digest": plan.json()["digest"]})
    assert response.status_code == 409
    assert not adapter.jobs


def test_deployment_refuses_destructive_or_multi_command_templates(runtime, tmp_path, monkeypatch):
    from netconsole.services.device_config_deployment import deployment_command

    _, _, device, _ = runtime
    device.ssh_username = "fixture"
    device.ssh_password = "fixture"
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_LAB_CONFIG_TARGETS", device.primary_address)
    assert deployment_command(device, ("sysname NC-FIXTURE",), tmp_path) == "NC-FIXTURE"
    for commands in (("save force",), ("reload",), ("sysname safe", "undo vlan 1"), ("sysname a\nreload",)):
        with pytest.raises(ValueError, match="sysname"):
            deployment_command(device, commands, tmp_path)
    monkeypatch.delenv("NETCONSOLE_LAB_CONFIG_TARGETS")
    with pytest.raises(ValueError, match="隔离"):
        deployment_command(device, ("sysname NC-FIXTURE",), tmp_path)
