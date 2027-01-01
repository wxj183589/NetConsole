"""Exercise existing ordinary-device HTTP reads on the isolated v4 Static schema.

This mounts the shared read helper in a test app, not in the Product child.
"""

import csv
from contextlib import closing
from io import BytesIO, StringIO
import sqlite3
from threading import Event

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from netconsole.backend.v2_persistent_catalog import _install_catalog_device_reads
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_config_snapshots import preview_config_batch_targets


@pytest.fixture
def split_device_view(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executemany("INSERT INTO devices(device_id,name,kind) VALUES (?,?,?)", [
            (1, "Ordinary AC", "ac"), (3, "Ordinary switch", "switch"),
        ])
        db.executemany("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES (?,1,?)", [
            (1, "Same-id AP"), (2, "AP-only id"),
        ])
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.10')")
    files = {path: path.read_bytes() for path in folder.glob("*.sqlite3")}
    site = _ReadOnlySite(folder, 1, Event(), site_schema=FIT_AP_SPLIT_SITE_VERSION)
    catalog = IntegerCatalog(site)
    app = FastAPI()
    binding = {"site_id": encode_id(1), "launch_id": "a" * 32}

    def scope(site_id, response):
        if site_id != str(binding["site_id"]) or not site.active():
            raise HTTPException(409)
        response.headers["Cache-Control"] = "no-store"
        return catalog

    _install_catalog_device_reads(app, scope, binding)
    with TestClient(app) as client:
        yield client, site, binding
    assert len(files) == 4
    assert all(path.read_bytes() == data for path, data in files.items())


def test_ordinary_inventory_pages_and_config_targets_never_resolve_an_ap(split_device_view):
    client, site, binding = split_device_view
    path = "/api/v2/integer/catalog/devices"
    query = {"site_id": binding["site_id"], "inventory": True, "limit": 1}
    first = client.get(path, params=query)
    assert first.status_code == 200, first.text
    first_page = first.json()
    assert first_page["has_more"] and first_page["next_cursor"] == encode_id(1)
    last = client.get(path, params=query | {"after_id": first_page["next_cursor"]})
    assert last.status_code == 200, last.text
    assert not last.json()["has_more"]
    rows = first_page["items"] + last.json()["items"]
    assert [(r["device_id"], r["name"], r["kind"]) for r in rows] == [
        (encode_id(1), "Ordinary AC", "ac"), (encode_id(3), "Ordinary switch", "switch"),
    ]
    assert client.get(path, params=query | {"kind": "fit_ap"}).json()["items"] == []
    targets = preview_config_batch_targets(site, (1, 2), "PRIMARY")
    assert [(row["name"], row["eligible"], row["reason"]) for row in targets] == [
        ("Ordinary AC", True, None), (None, False, "device_not_available"),
    ]


@pytest.mark.parametrize("format", ["csv", "xlsx"])
def test_full_ordinary_archive_files_exclude_same_id_and_ap_only_rows(split_device_view, format):
    client, _, binding = split_device_view
    path = "/api/v2/integer/catalog/device-archive/export"
    query = {"site_id": binding["site_id"], "requested_launch_id": binding["launch_id"], "format": format}
    response = client.get(path, params=query)
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"].endswith(f'.{format}"')
    if format == "csv":
        rows = list(csv.reader(StringIO(response.content.decode("utf-8-sig"))))
    else:
        with closing(load_workbook(BytesIO(response.content), read_only=True)) as workbook:
            rows = list(workbook["设备档案"].values)
    assert [(row[1], row[2]) for row in rows] == [
        ("设备名称", "设备类型"), ("Ordinary AC", "无线控制器 AC"), ("Ordinary switch", "交换机"),
    ]
    rejected = client.get(path, params=query | {"mode": "selected", "selected_ids": encode_id(2)})
    assert rejected.status_code == 409
    assert "content-disposition" not in rejected.headers


def test_split_product_child_mounts_only_authenticated_ordinary_reads(monkeypatch):
    from contextlib import nullcontext
    from pathlib import Path
    from types import SimpleNamespace

    from netconsole.repositories.v2_fit_ap_static_schema import (
        split_fit_ap_static_schema,
    )

    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend import v2_product_first_run
    from netconsole.repositories import v2_persistent_catalog as leases
    from netconsole.repositories.v2_integer_foundation import _STORES

    site = _ReadOnlySite(Path("unused"), 1, Event(), site_schema=FIT_AP_SPLIT_SITE_VERSION)
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(split_fit_ap_static_schema(_STORES["static"]))
        db.executescript("""
            CREATE TABLE site_meta(site_id,domain,version);
            INSERT INTO site_meta VALUES (1,'static',4);
            INSERT INTO organizations(org_id,name,kind) VALUES (1,'Test','line');
            INSERT INTO site_profile(site_id,display_name,line_org_id) VALUES (1,'Synthetic',1);
            INSERT INTO devices(device_id,name,kind) VALUES (1,'Ordinary AC','ac'),(3,'Ordinary switch','switch');
            INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES (1,1,'Same-id AP'),(2,1,'AP-only id');
        """)
        image = db.serialize()

    def opener(_site, domain):
        assert domain == "static"
        db = sqlite3.connect(":memory:")
        db.deserialize(image)
        return db

    monkeypatch.setattr(_ReadOnlySite, "_open", opener)
    monkeypatch.setattr(leases, "open_pinned_catalog_scope", lambda _: nullcontext(site))
    monkeypatch.setattr(v2_product_first_run, "verify_first_run_completion", lambda *_: None)
    monkeypatch.setattr(child, "_hold_split_publication_guard", lambda *_: nullcontext())
    listener = SimpleNamespace(bind=lambda *_: None, listen=lambda: None, getsockname=lambda: ("127.0.0.1", 1))
    monkeypatch.setattr(child, "socket", SimpleNamespace(AF_INET=2, SOCK_STREAM=1, socket=lambda *_: nullcontext(listener)))
    monkeypatch.setattr(child, "Thread", lambda **_: SimpleNamespace(start=lambda: None))
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda *_, **__: None)
    monkeypatch.setattr(child, "_event", lambda *_, **__: None)
    launch = "b" * 32

    def check_app(app, **_):
        with TestClient(app) as client:
            path = "/api/v2/integer/catalog/devices"
            archive = "/api/v2/integer/catalog/device-archive/export"
            ap_path = "/api/v2/integer/catalog/acs/1/fit-aps"
            headers = {"x-netconsole-session": "a" * 32}
            query = {"site_id": "1"}
            scoped = query | {"requested_launch_id": launch}
            for url in (path, archive):
                assert client.get(url, params=scoped).status_code == 401
                wrong_site = client.get(url, params=scoped | {"site_id": "2"}, headers=headers)
                assert wrong_site.status_code == 409, wrong_site.text
                wrong_launch = client.get(url, params=scoped | {"requested_launch_id": "c" * 32}, headers=headers)
                assert wrong_launch.status_code == 409, wrong_launch.text
                assert client.post(url, params=scoped, headers=headers).status_code == 405
            first = client.get(path, params=query | {"inventory": True, "limit": 1}, headers=headers).json()
            assert first["next_cursor"] == 1 and first["items"][0]["name"] == "Ordinary AC"
            second = client.get(path, params=query | {"inventory": True, "after_id": "1"}, headers=headers).json()
            assert [row["device_id"] for row in second["items"]] == [3]
            assert client.get(path, params=query | {"kind": "fit_ap"}, headers=headers).json()["items"] == []
            archived = client.get(archive, params=scoped, headers=headers)
            assert archived.status_code == 200, archived.text
            rows = list(csv.reader(StringIO(archived.content.decode("utf-8-sig"))))
            assert [row[1] for row in rows[1:]] == ["Ordinary AC", "Ordinary switch"]
            assert client.get(archive, params=scoped | {"mode": "selected", "selected_ids": "2"}, headers=headers).status_code == 409
            assert client.get(path + "/batch-create/template", params=scoped, headers=headers).status_code == 404
            assert client.get(ap_path + "/1", params=scoped, headers=headers).json()["name"] == "Same-id AP"
            ready = client.get("/api/v2/integer/ready", headers=headers).json()
            assert ready["site_schema"] == 4 and not ready["write_enabled"] and not ready["metadata_edit_enabled"]
            site.closed.set()
            assert client.get(path, params=query, headers=headers).status_code == 409

    monkeypatch.setattr(child, "uvicorn", SimpleNamespace(Config=lambda app, **_: app,
                                                         Server=lambda app: SimpleNamespace(started=True, run=lambda **kw: check_app(app, **kw))))
    receipt = SimpleNamespace(root=Path("/synthetic").absolute(), site_id=1, ready_marker_sha256="1" * 64,
                              root_volume_id="2" * 16, root_file_id="3" * 32, static_snapshot_sha256="4" * 64, site_schema=4)
    assert child._serve_split_catalog(None, None, operator=None, selection=None, receipt=receipt, token="a" * 32,
                                      launch_id=launch, bundled_renderer_root=None) == 0



def test_split_parent_blocks_pending_inside_lease_without_v3_fallback(monkeypatch):
    from contextlib import contextmanager
    import json
    from pathlib import Path
    from types import SimpleNamespace

    from netconsole.application.rail_transit import v2_persistent_raw_pair as native
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.backend import v2_product_first_run, v2_product_static_publication as publication
    from netconsole.repositories import v2_persistent_catalog as leases
    from netconsole.storage import v2_catalog_operator_receipt as approval

    operator = Path.cwd() / "NetConsole-V2-Operator"
    directory = operator / "catalog-control"
    selection = approval.ApprovedCatalogSelection(approval.TrustedCatalogReceiptLocation(directory, "2" * 16, "3" * 32), 1)
    receipt = approval.ApprovedCatalogReceipt(Path.cwd() / "unused-data", "4" * 16, "5" * 32, 1,
                                              FIT_AP_SPLIT_SITE_VERSION, "6" * 64, "7" * 64)
    pending = publication.pending_publication_path(directory, publication.DEVICE_REPLACEMENT)
    pins = set()
    state = {"lease": False, "observed": False}

    @contextmanager
    def lease(enrollment):
        assert enrollment.site_id == receipt.site_id
        state["lease"] = True
        try:
            yield object()
        finally:
            state["lease"] = False

    def pin(profile, path, held, *, directory=False, write=False):
        assert state["lease"] and not directory and not write
        assert path.parent == profile.canonical_root
        pins.add(path.name)
        held.callback(pins.remove, path.name)

    def lstat(path):
        assert state["lease"] and pins == {"catalog-selection.json", approval._RECEIPT}
        assert path.parent == directory
        if path != pending:
            raise FileNotFoundError(path)
        state["observed"] = True
        return object()

    def forbidden(*args, **kwargs):
        pytest.fail("blocked split startup must not write, recover, mount or create a listener")

    from contextlib import nullcontext

    monkeypatch.setattr(leases, "open_pinned_catalog_scope", lease)
    monkeypatch.setattr(v2_product_first_run, "verify_first_run_completion", lambda *_: None)
    monkeypatch.setattr(approval, "_protected_profile", lambda path: nullcontext(
        SimpleNamespace(canonical_root=path, volume_id="2" * 16, file_id="3" * 32)))
    monkeypatch.setattr(native, "_pin_raw_object", pin)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: selection)
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_, **kw: (
        receipt if kw["expected_site_schema"] == FIT_AP_SPLIT_SITE_VERSION else forbidden()))
    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(publication, "recover_pending_publication", forbidden)
    monkeypatch.setattr(publication, "retire_pending_publication", forbidden)
    monkeypatch.setattr(child, "_mount_fixed_renderer", forbidden)
    monkeypatch.setattr(child, "socket", SimpleNamespace(AF_INET=2, SOCK_STREAM=1, socket=forbidden))
    wire = StringIO(json.dumps(dict(schema=1, profile=child._PROFILE, operator_directory=str(operator),
                                   launch_id="b" * 32, session_token="a" * 32)) + "\n")
    output = StringIO()
    provider = object.__new__(child.ProductCollectorApprovalProvider)
    assert child.serve_from_parent(wire, output, product_approval_provider=provider) == 1
    assert json.loads(output.getvalue()) == {"event": "startup-blocked"}
    assert state == {"lease": False, "observed": True} and not pins
