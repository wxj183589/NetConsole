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
