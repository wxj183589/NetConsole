from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as service
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_integer_foundation import initialize_integer_site, initialize_integer_site_from_snapshot


_SITE = 7001
_TOKEN = "a-synthetic-desktop-session-value-for-v2"
_LAUNCH = "a" * 32
_HEADERS = {"x-netconsole-session": _TOKEN}


@pytest.fixture
def synthetic_catalog_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    root = tmp_path / "_runs" / "catalog" / "one"
    root.mkdir(parents=True)
    monkeypatch.setattr("netconsole.repositories.v2_integer_foundation.test_data_root_base", lambda: tmp_path)
    site = initialize_integer_site(root, _SITE)
    line = site.register_organization("Synthetic line", "line")
    depot = site.register_organization("Synthetic depot", "depot", parent_id=line)
    site.register_site_profile("Synthetic site", line)
    ac = site.register_device("Synthetic AC", kind="ac", org_id=depot)
    fit_ap = site.register_device("Synthetic FIT-AP", kind="fit_ap", org_id=depot)
    site.enroll_fit_ap(fit_ap, ac)
    site.register_management_address(ac, "PRIMARY", "192.0.2.10")
    site.register_management_address(ac, "BACKUP", "192.0.2.11")
    site.register_port(ac, "synthetic-uplink")
    scope = SimpleNamespace(
        site_id=site.site_id,
        active=lambda: True,
        _open=site._open,
    )

    @contextmanager
    def authorized_scope(_enrollment, *, hold_files: bool = True):
        # The read-only service must preserve its held-file lease contract.
        assert hold_files is True
        yield scope

    monkeypatch.setattr(service, "open_pinned_catalog_scope", authorized_scope)
    return site


def test_persistent_service_static_export_is_read_only_and_no_clobber(synthetic_catalog_scope):
    site = synthetic_catalog_scope
    before = {
        path.relative_to(site.root): path.read_bytes()
        for path in site.root.rglob("*")
        if path.is_file()
    }
    enrollment = TrustedV2CatalogEnrollment(site.root.parent, _SITE, "a" * 64)

    with service.open_v2_persistent_catalog(
        enrollment, session_token=_TOKEN, launch_id=_LAUNCH,
    ) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/static-snapshot").status_code == 401
        assert client.get(
            "/api/v2/integer/static-snapshot",
            params={"site_id": "7002"}, headers=_HEADERS,
        ).status_code == 409
        response = client.get(
            "/api/v2/integer/static-snapshot",
            params={"site_id": str(_SITE)}, headers=_HEADERS,
        )
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.content == site.export_static_snapshot(include_site_profile=True)
        assert client.post(
            "/api/v2/integer/static-snapshot",
            params={"site_id": str(_SITE)}, headers=_HEADERS,
        ).status_code == 405

    assert {
        path.relative_to(site.root): path.read_bytes()
        for path in site.root.rglob("*")
        if path.is_file()
    } == before


def test_static_http_bytes_import_into_a_separate_fresh_v2_site(synthetic_catalog_scope):
    source = synthetic_catalog_scope
    destination = source.root.with_name("round-trip")
    destination.mkdir()
    with service.open_v2_persistent_catalog(TrustedV2CatalogEnrollment(source.root.parent, _SITE, "a" * 64), session_token=_TOKEN, launch_id=_LAUNCH) as app:
        with TestClient(app) as client:
            response = client.get(
                "/api/v2/integer/static-snapshot", params={"site_id": str(_SITE)}, headers=_HEADERS,
            )
            assert response.status_code == 200
    copy = initialize_integer_site_from_snapshot(destination, _SITE, response.content)
    assert copy.root != source.root
    assert copy.export_static_snapshot(include_site_profile=True) == response.content
    with pytest.raises(FileExistsError):
        initialize_integer_site_from_snapshot(destination, _SITE, response.content)
    assert copy.export_static_snapshot(include_site_profile=True) == response.content


def test_static_http_export_roundtrips_collection_config_into_a_fresh_v2_site(synthetic_catalog_scope):
    source = synthetic_catalog_scope
    source.set_syslog_settings(bind_address="127.0.0.1", port=6514, udp_enabled=False)

    with service.open_v2_persistent_catalog(
        TrustedV2CatalogEnrollment(source.root.parent, _SITE, "a" * 64), session_token=_TOKEN, launch_id=_LAUNCH,
    ) as app, TestClient(app) as client:
        response = client.get(
            "/api/v2/integer/static-snapshot", params={"site_id": str(_SITE)}, headers=_HEADERS,
        )
        assert response.status_code == 200
        assert response.json()["schema"] == 4

    destination = source.root.with_name("round-trip-collection-config")
    destination.mkdir()
    copy = initialize_integer_site_from_snapshot(destination, _SITE, response.content)
    assert copy.read_syslog_settings() == source.read_syslog_settings()
    assert copy.export_static_snapshot(include_collection_config=True) == response.content
