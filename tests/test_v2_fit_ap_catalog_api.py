"""AC-scoped v4 catalog contract; every SQLite connection is in memory."""

import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from netconsole.backend.v2_persistent_fit_ap_catalog import (
    install_persistent_fit_ap_catalog_routes,
)
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_DEVICES_DDL

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite


class SplitFitApCatalogTests(TestCase):
    def test_scoped_reads_and_no_ordinary_or_write_routes(self):
        view = _ReadOnlySite(Path("unused"), 1, Event(), site_schema=4)
        with closing(sqlite3.connect(":memory:")) as seed:
            seed.executescript("""
                PRAGMA foreign_keys=ON;
                CREATE TABLE site_meta(site_id,domain,version);
                INSERT INTO site_meta VALUES(1,'static',4);
                CREATE TABLE devices(device_id INTEGER PRIMARY KEY,kind TEXT,retired INTEGER);
                INSERT INTO devices VALUES(1,'ac',0),(2,'ac',0),(3,'switch',0);
            """ + FIT_AP_DEVICES_DDL + """
                INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name,retired) VALUES
                    (1,1,'same',0),(2,2,'same',0),(3,1,'old',1),(9007199254740993,1,'big',0);
            """)
            image = seed.serialize()

        def opened(site, domain):
            self.assertIs(site, view)
            self.assertEqual(domain, "static")
            db = sqlite3.connect(":memory:")
            db.deserialize(image)
            return db

        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="a" * 32)
        install_persistent_fit_ap_catalog_routes(app, view, "b" * 32)
        with patch.object(_ReadOnlySite, "_open", opened), TestClient(app) as client:
            path = "/api/v2/integer/catalog/acs/1/fit-aps"
            params = {"site_id": "1", "requested_launch_id": "b" * 32}
            headers = {"x-netconsole-session": "a" * 32}
            self.assertEqual(client.get(path, params=params).status_code, 401)
            page = client.get(path, params=params | {"limit": "1"}, headers=headers)
            row = {"entity_kind": "FIT_AP", "fit_ap_id": 1, "ac_id": 1, "name": "same", "retired": False}
            self.assertEqual(page.headers["cache-control"], "no-store")
            self.assertEqual(page.json(), {"site_id": 1, "launch_id": "b" * 32, "items": [row], "next_after_fit_ap_id": 1})
            self.assertEqual(client.get(path + "/1", params=params, headers=headers).json(), {
                "site_id": 1, "launch_id": "b" * 32, **row,
            })
            for invalid in (path + "/2", path.replace("/acs/1", "/acs/3")):
                self.assertEqual(client.get(invalid, params=params, headers=headers).status_code, 404)
            more = client.get(path, params=params | {"after_fit_ap_id": "1"}, headers=headers).json()
            self.assertTrue(more["items"][0]["retired"])
            self.assertEqual(more["items"][1]["fit_ap_id"], "9007199254740993")
            self.assertIsNone(more["next_after_fit_ap_id"])
            for change in ({"site_id": "2"}, {"requested_launch_id": "c" * 32}):
                self.assertEqual(client.get(path, params=params | change, headers=headers).status_code, 409)
            for extra in ({"device_id": "1"}, {"after_fit_ap_id": "01"}):
                self.assertEqual(client.get(path, params=params | extra, headers=headers).status_code, 400)
            self.assertEqual(client.get(path, params=[*params.items(), ("site_id", "1")], headers=headers).status_code, 400)
            self.assertEqual(client.post(path, params=params, headers=headers).status_code, 405)
            self.assertEqual(client.get("/api/v2/integer/catalog/devices", params=params, headers=headers).status_code, 404)
            view.closed.set()
            self.assertEqual(client.get(path, params=params, headers=headers).status_code, 409)

    def test_does_not_mount_on_v3_or_closed_lease(self):
        closed = Event()
        closed.set()
        for view in (_ReadOnlySite(Path("unused"), 1, Event()), _ReadOnlySite(Path("unused"), 1, closed, site_schema=4)):
            with self.subTest(view=view):
                app = FastAPI()
                with self.assertRaises(PermissionError):
                    install_persistent_fit_ap_catalog_routes(app, view, "b" * 32)
                self.assertFalse(any("fit-aps" in route.path for route in app.routes))
