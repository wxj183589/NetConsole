"""Reconstructed D02 product overview behavior on private synthetic TEST sites."""

import gc
import hashlib
import json
import socket
import sqlite3
from datetime import datetime
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_basic_exchange import (
    FoundationEntity,
    FoundationManifest,
    HostChange,
)
from netconsole.core.v2_foundation_package import build_foundation_package
from netconsole.core.v2_identity_contract import DeviceKey, LocalDeviceBinding
from netconsole.models.device import Device
from netconsole.models.task_snapshot import TaskSnapshot
from netconsole.models.task_state import TaskState
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.task_repository import TaskRepository
from netconsole.repositories.v2_shadow import Shadow
from netconsole.repositories.v2_shadow_foundation import FoundationExchange
from netconsole.services.rail_transit import engineering_context_query_service
from netconsole.services.site_manager import SiteManager
from netconsole.services.site_storage import SiteRecord, SiteRegistryRepository


def uid(n):
    return str(UUID(int=n, version=4))


SITE, OWNER, EPOCH, OTHER, DEVICE, OTHER_DEVICE = map(uid, range(1, 7))
SITE_KEY, SITE_DIR = "alpha", "alpha-dir"
BASE_NAME = "Legacy device"
URL = f"/api/device-management/devices/{DEVICE}/overview"
PINS = {
    "NETCONSOLE_V2_STATIC_OVERVIEW_PRODUCT_SITE": SITE_KEY,
    "NETCONSOLE_V2_STATIC_OVERVIEW_DIRECTORY": SITE_DIR,
    "NETCONSOLE_V2_STATIC_OVERVIEW_AUTHORITY_UUID": OWNER,
    "NETCONSOLE_V2_STATIC_OVERVIEW_INCARNATION_UUID": EPOCH,
}


def deny(*_args, **_kwargs):
    pytest.fail("isolated overview must not access a network")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    for name in ("bind", "connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    for flag in (
        *PINS,
        "NETCONSOLE_V2_STATIC_OVERVIEW_LOCATION",
        "NETCONSOLE_V2_REPOSITORY_ROOT",
        "NETCONSOLE_V2_SITE_UUID",
        "NETCONSOLE_V2_REPOSITORY_PROFILE",
        "NETCONSOLE_DEV_REAL_DATA",
    ):
        monkeypatch.delenv(flag, raising=False)
    active = tmp_path / "active"
    for flag, val in {
        "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_DATA_ROOT": str(active),
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_COLLECTION_MODE": "disabled",
    }.items():
        monkeypatch.setenv(flag, val)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 1, 9, tzinfo=tz)

    monkeypatch.setattr(engineering_context_query_service, "datetime", FixedDatetime)
    paths = PathResolver(data_root=active)
    local_ids = []
    for directory, name, addr in [
        (SITE_DIR, BASE_NAME, "192.0.2.15"),
        ("beta-dir", "Other site", "192.0.2.16"),
    ]:
        db = Database(paths.site_db_path(directory))
        db.initialize()
        device = DeviceRepository(db).create(
            Device(
                device_uuid=DEVICE,
                name=name,
                location="旧库设备机柜",
                primary_address=addr,
                device_vendor="H3C",
                device_type="SW",
            )
        )
        local_ids.append(device.id)
        TaskRepository(paths.site_tasks_db_path(directory)).save(
            TaskSnapshot(
                "synthetic-task",
                "device_connection_test",
                "TEST",
                TaskState.COMPLETED,
                "2026-11-01T09:00:00+08:00",
                "2026-11-01T09:00:01+08:00",
                device=name,
                site_name=directory,
            )
        )
    assert local_ids[0] == local_ids[1]
    manager = SiteManager(paths)
    registry = SiteRegistryRepository(paths)
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    registry.path.write_text(
        json.dumps({"schema_version": 2, "sites": []}), encoding="utf-8"
    )
    registry.register(SiteRecord(SITE_KEY, "TEST Alpha", paths.site_dir(SITE_DIR)))
    registry.register(SiteRecord("beta", "TEST Beta", paths.site_dir("beta-dir")))
    manager.set_current_site_reference(SITE_DIR, site_id=SITE_KEY)
    shadow = Shadow(tmp_path / "v2-shadow", SITE, foundation=True)
    shadow.create()
    foundation = FoundationExchange(shadow)

    def client():
        return TestClient(create_app(RuntimeMode.TEST, paths=paths))

    def enroll():
        for k, v in dict(
            PINS,
            NETCONSOLE_V2_REPOSITORY_ROOT=str(shadow.root),
            NETCONSOLE_V2_SITE_UUID=SITE,
            NETCONSOLE_V2_REPOSITORY_PROFILE="foundation",
        ).items():
            monkeypatch.setenv(k, v)

    def bind(device=DEVICE, owner=OWNER, epoch=EPOCH, domain="static", offset=0):
        shadow.register_binding(
            LocalDeviceBinding(
                owner, local_ids[0] + offset, DeviceKey(SITE, device), epoch, domain
            )
        )

    def publish(fields, *, device=DEVICE, issuer=OWNER, previous=0, retired=False):
        key = DeviceKey(SITE, device)
        entity = (
            FoundationEntity(key, issuer, tuple(sorted(fields.items())))
            if fields is not None
            else None
        )
        change = HostChange(
            key, issuer, previous, previous + 1, entity, tombstone=retired
        )
        data = build_foundation_package(
            FoundationManifest(SITE, issuer, previous, previous + 1, (change,))
        )
        foundation.apply(
            data,
            expected_issuer=issuer,
            expected_wire_sha256=hashlib.sha256(data).hexdigest(),
        )

    def snapshot():
        gc.collect()
        files = [
            *shadow.root.iterdir(),
            paths.app_config_path,
            registry.path,
            *(
                p
                for d in (SITE_DIR, "beta-dir")
                for p in paths.site_db_path(d).parent.glob("*.db*")
            ),
        ]
        return {
            p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in files
            if p.is_file()
            and not p.name.endswith("-shm")
            and (not p.name.endswith("-wal") or p.stat().st_size)
        }

    return client, enroll, bind, publish, manager, foundation, snapshot, paths


def test_positive_exact_dto_and_rollback(setup, monkeypatch):
    client, enroll, bind, publish, _, foundation, snapshot, _ = setup
    baseline = client().get(URL)
    assert baseline.status_code == 200
    assert baseline.json()["task_facts"]["recent_task_count"] == 1
    bind()
    publish({"name": BASE_NAME, "primary_address": "203.0.113.21"})
    enroll()
    opted = client()
    before = snapshot()
    uris = []
    connect = sqlite3.connect

    def traced(path, *args, **kwargs):
        uris.append(str(path))
        return connect(path, *args, **kwargs)

    with monkeypatch.context() as guard:
        guard.setattr(sqlite3, "connect", traced)
        assert opted.get(URL).content == baseline.content
    assert snapshot() == before
    for file in ("devices.db", "tasks.db", "v2-static.sqlite"):
        observed = [path for path in uris if file in path]
        assert observed and all("mode=ro" in path for path in observed)

    publish({"name": "已发布名称", "primary_address": "203.0.113.22"}, previous=1)
    key = DeviceKey(SITE, DEVICE)
    foundation.patch_local(
        key,
        local_authority=OTHER,
        expected=foundation.current(key),
        fields=(("note", "unrelated"),),
    )
    assert opted.get(URL).json() == baseline.json() | {"name": "已发布名称"}
    foundation.patch_local(
        key,
        local_authority=OTHER,
        expected=foundation.current(key),
        fields=(("name", "unnamed local draft"),),
    )
    assert opted.get(URL).status_code == 409
    for flag in PINS:
        monkeypatch.delenv(flag)
    assert client().get(URL).content == baseline.content


@pytest.mark.parametrize(
    "case", ["epoch", "integer", "device", "owner", "local-only", "retired", "bad-name"]
)
def test_binding_conflicts_do_not_fall_back(setup, case):
    client, enroll, bind, publish, _, foundation, snapshot, _ = setup
    if case == "epoch":
        bind(epoch=OTHER)
    elif case == "integer":
        bind(offset=1)
    elif case == "device":
        bind(device=OTHER_DEVICE)
    else:
        bind()
    if case == "local-only":
        foundation.patch_local(
            DeviceKey(SITE, DEVICE),
            local_authority=OWNER,
            expected=None,
            fields=(("name", "local"),),
        )
    else:
        publish(
            {"name": True if case == "bad-name" else "Published"},
            issuer=OTHER if case == "owner" else OWNER,
        )
        if case == "retired":
            publish(None, previous=1, retired=True)
    enroll()
    opted = client()
    before = snapshot()
    answer = opted.get(URL, params={"authority": OTHER})
    assert answer.status_code == 409, answer.text
    assert answer.json()["detail"]["code"] == "DEVICE_OVERVIEW_STATIC_CONFLICT"
    assert snapshot() == before


def test_cross_site_and_no_invented_device(setup):
    client, enroll, bind, publish, manager, _, _, _ = setup
    publish({"name": "V2-only device"}, device=OTHER_DEVICE)
    bind(device=OTHER_DEVICE, offset=1)
    bind()
    publish({"name": "Bound device"}, previous=1)
    enroll()
    opted = client()
    assert opted.get(URL).status_code == 200
    assert opted.get(URL.replace(DEVICE, OTHER_DEVICE)).status_code == 404
    for directory, stable in (
        ("beta-dir", "beta"),
        ("beta-dir", SITE_KEY),
        (SITE_DIR, "beta"),
    ):
        manager.set_current_site_reference(directory, site_id=stable)
        assert opted.get(URL).status_code == 409


def test_startup_or_runtime_guard(setup, monkeypatch):
    client, enroll, bind, publish, _, _, _, paths = setup
    monkeypatch.setenv(next(iter(PINS)), SITE_KEY)
    with pytest.raises(ValueError, match="all Static enrollment pins"):
        client()
    bind()
    publish({"name": "Bound"})
    enroll()
    with pytest.raises(ValueError, match="isolated TEST"):
        create_app(RuntimeMode.SERVER, paths=paths)
    opted = client()
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    assert opted.get(URL).status_code == 503


def test_opt_in_published_location_null_vs_missing_and_rollback(setup, monkeypatch):
    client, enroll, bind, publish, manager, foundation, snapshot, _ = setup
    bind()
    publish({"name": BASE_NAME})
    enroll()
    baseline = client().get(URL)
    assert baseline.json()["location"] == "旧库设备机柜"
    monkeypatch.setenv("NETCONSOLE_V2_STATIC_OVERVIEW_LOCATION", "1")
    opted = client()
    before = snapshot()
    assert opted.get(URL).status_code == 409  # missing is not a published NULL
    assert snapshot() == before
    publish({"name": BASE_NAME, "location": "机房 B 架"}, previous=1)
    before = snapshot()
    queries = []
    connect = sqlite3.connect

    def traced(path, *args, **kwargs):
        conn = connect(path, *args, **kwargs)
        if "v2-static.sqlite" in str(path):
            assert "mode=ro" in str(path)
            conn.set_trace_callback(queries.append)
        return conn

    with monkeypatch.context() as guard:
        guard.setattr(sqlite3, "connect", traced)
        response = opted.get(URL)
    assert sum("JOIN foundation_current" in query for query in queries) == 1
    assert response.status_code == 200
    assert response.json() == baseline.json() | {"location": "机房 B 架"}
    assert snapshot() == before
    publish({"name": BASE_NAME, "location": None}, previous=2)
    assert opted.get(URL).json() == baseline.json() | {"location": None}
    key = DeviceKey(SITE, DEVICE)
    foundation.patch_local(
        key, local_authority=OTHER, expected=foundation.current(key),
        fields=(("location", "只在本地"),),
    )
    assert opted.get(URL).status_code == 409
    manager.set_current_site_reference("beta-dir", site_id="beta")
    assert opted.get(URL).status_code == 409
    manager.set_current_site_reference(SITE_DIR, site_id=SITE_KEY)
    monkeypatch.delenv("NETCONSOLE_V2_STATIC_OVERVIEW_LOCATION")
    assert client().get(URL).content == baseline.content


@pytest.mark.parametrize("bad", [False, 0, "", "zone\nA", " padded ", "x" * 513])
def test_location_bad_values_are_not_coerced(setup, monkeypatch, bad):
    client, enroll, bind, publish, *_ = setup
    enroll()
    bind()
    publish({"name": BASE_NAME, "location": bad})
    monkeypatch.setenv("NETCONSOLE_V2_STATIC_OVERVIEW_LOCATION", "1")
    assert client().get(URL).status_code == 409


def test_location_pin_requires_existing_enrollment_and_rejects_bad_value(setup, monkeypatch):
    client, enroll, *_ = setup
    monkeypatch.setenv("NETCONSOLE_V2_STATIC_OVERVIEW_LOCATION", "1")
    with pytest.raises(ValueError, match="all Static enrollment pins"):
        client()
    enroll()
    monkeypatch.setenv("NETCONSOLE_V2_STATIC_OVERVIEW_LOCATION", "yes")
    with pytest.raises(ValueError, match="invalid V2 Static"):
        client()
