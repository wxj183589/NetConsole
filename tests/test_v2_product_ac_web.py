from contextlib import closing, nullcontext
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog
from netconsole.backend import v2_product_ac_web
from netconsole.repositories.v2_integer_foundation import initialize_integer_site


pytest_plugins = ["test_v2_runtime_metadata_write"]

_PROFILES = Path(__file__).resolve().parents[1] / "config" / "profiles" / "features"
_LAUNCH = "a" * 32
_TOKEN = "b" * 32
_PATH = "/api/v2/integer/catalog/ac-web-target"


@pytest.mark.parametrize("packaged, profile", [(False, "full"), (True, "full"), (True, "customer")])
def test_native_ac_web_requires_explicit_product_feature(tmp_path, monkeypatch, packaged, profile):
    flags = tmp_path / "config" / "profiles" / "features" / "full.json"
    flags.parent.mkdir(parents=True)
    monkeypatch.setattr(v2_product_ac_web, "is_packaged_runtime", lambda: packaged)
    monkeypatch.setattr(v2_product_ac_web, "app_root", lambda: tmp_path)
    monkeypatch.setattr(v2_product_ac_web, "package_resource_path", lambda *_: flags)
    original = json.loads((_PROFILES / f"{profile}.json").read_text(encoding="utf-8"))
    assert not v2_product_ac_web._ac_web_enabled()
    flags.write_text(json.dumps(original), encoding="utf-8")
    assert v2_product_ac_web._ac_web_enabled()
    original["features"]["capability.ac.open_management"]["visible"] = False
    flags.write_text(json.dumps(original), encoding="utf-8")
    assert not v2_product_ac_web._ac_web_enabled()
    original["features"]["capability.ac.open_management"].update(visible=True, enabled=False)
    flags.write_text(json.dumps(original), encoding="utf-8")
    assert not v2_product_ac_web._ac_web_enabled()
    original["features"].pop("capability.ac.open_management")
    flags.write_text(json.dumps(original), encoding="utf-8")
    assert not v2_product_ac_web._ac_web_enabled()
    flags.write_bytes(b"not JSON")
    assert not v2_product_ac_web._ac_web_enabled()


def test_exact_native_ac_web_scope_and_url(tmp_path, monkeypatch):
    stored = initialize_integer_site(tmp_path, 41)
    ac = stored.register_device("Example AC", kind="ac")
    primary = stored.register_management_address(ac, "PRIMARY", "192.0.2.11")
    backup = stored.register_management_address(ac, "BACKUP", "2001:db8::11")
    other = stored.register_device("Example switch", kind="switch")
    other_address = stored.register_management_address(other, "PRIMARY", "192.0.2.12")
    retired = stored.register_device("Retired AC", kind="ac")
    retired_address = stored.register_management_address(retired, "PRIMARY", "192.0.2.13")
    with closing(stored._open("static", writable=True)) as db, db:
        db.execute("UPDATE devices SET retired=1 WHERE device_id=?", (retired,))
    site = SimpleNamespace(site_id=41, transaction_guard=nullcontext, active=lambda: True, _open=stored._open)
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    v2_product_ac_web.install_ac_web_target(app, site, _LAUNCH)
    monkeypatch.setattr(v2_product_ac_web, "_ac_web_enabled", lambda: True)
    params = {"site_id": "41", "requested_launch_id": _LAUNCH, "ac_id": str(ac), "address_id": str(primary)}
    session = {"X-NetConsole-Session": _TOKEN}
    with TestClient(app) as client:
        assert client.get(_PATH, params=params).status_code == 401
        for selected, role, address, url in (
            (primary, "PRIMARY", "192.0.2.11", "https://192.0.2.11:443"),
            (backup, "BACKUP", "2001:db8::11", "https://[2001:db8::11]:443"),
        ):
            response = client.get(_PATH, params=params | {"address_id": str(selected)}, headers=session)
            assert response.headers["cache-control"] == "no-store"
            assert response.json() == {"site_id": 41, "launch_id": _LAUNCH, "ac_id": ac,
                                       "address_id": selected, "role": role, "address": address, "url": url}
        for changes, status in (
            ({"site_id": "42"}, 409), ({"requested_launch_id": "d" * 32}, 409), ({"address_id": "01"}, 400),
            ({"address_id": str(other_address)}, 404), ({"ac_id": str(other), "address_id": str(other_address)}, 404),
            ({"ac_id": str(retired), "address_id": str(retired_address)}, 404), ({"url": "https://example.test/"}, 400),
        ):
            response = client.get(_PATH, params=params | changes, headers=session)
            assert response.status_code == status and "url" not in response.json()
        monkeypatch.setattr(v2_product_ac_web, "_ac_web_enabled", lambda: False)
        assert client.get(_PATH, params=params, headers=session).status_code == 403


def test_enrolled_native_product_exposes_read_only_ac_web_route(admitted, monkeypatch):
    owner = admitted.owner
    bind = {"site_id": "8", "requested_launch_id": owner.launch_id}
    session = {"X-NetConsole-Session": _TOKEN}
    raw_flags = _PROFILES / "full.json"
    monkeypatch.setattr(v2_product_ac_web, "is_packaged_runtime", lambda: True)
    monkeypatch.setattr(v2_product_ac_web, "package_resource_path", lambda *_: raw_flags)
    with open_v2_persistent_catalog(owner.enrollment, session_token=_TOKEN, launch_id=owner.launch_id,
                                    runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        devices = "/api/v2/integer/catalog/devices"
        payload = {"name": "Example AC", "kind": "ac", "org_id": admitted.line,
                   "primary_address": "192.0.2.31", "backup_address": "192.0.2.32"}
        created = client.post(devices, params={"site_id": "8"}, headers=session, json=payload)
        assert created.status_code == 200, created.text
        ac = created.json()["device_id"]
        details = client.get(f"{devices}/{ac}", params={"site_id": "8"}, headers=session).json()
        address = next(item["address_id"] for item in details["addresses"]["items"] if item["role"] == "BACKUP")
        before = (admitted.site.directory / "static.sqlite3").read_bytes()
        action = client.get(_PATH, params=bind | {"ac_id": ac, "address_id": address}, headers=session)
        assert action.status_code == 200, action.text
        assert action.json()["url"] == "https://192.0.2.32:443"
        assert (admitted.site.directory / "static.sqlite3").read_bytes() == before
        assert client.get("/api/features", headers=session).status_code == 404
