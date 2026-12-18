from hashlib import sha256
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app, create_isolated_v2_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    StreamKey,
    TargetRole,
)
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.v2_product_repository import RepositoryUnavailable


def uid(n):
    return str(UUID(int=n))


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for key in ("ROOT", "PROFILE"):
        monkeypatch.delenv("NETCONSOLE_V2_REPOSITORY_" + key, raising=False)
    monkeypatch.delenv("NETCONSOLE_V2_SITE_UUID", raising=False)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    active = tmp_path / "product-active"
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
    paths = PathResolver(data_root=active)
    shadow = Shadow(tmp_path / "v2-shadow", uid(1))
    return paths, shadow


def enable(monkeypatch, shadow):
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)


def test_real_app_default_does_not_register_or_touch_v2(settings, tmp_path):
    paths, shadow = settings
    app = create_app(RuntimeMode.TEST, paths=paths, frontend_dist=tmp_path / "no-dist")
    assert not hasattr(app.state, "v2_repository_reader")
    assert (
        TestClient(app).get(f"/api/v2/sites/{shadow.site}/repository").status_code
        == 404
    )
    assert not shadow.root.exists()
    with pytest.raises(ValueError, match="pinned repository"):
        create_isolated_v2_app()


def test_product_reads_site_pinned_catalog_and_domains_without_mutating(
    settings, monkeypatch, tmp_path
):
    paths, shadow = settings
    shadow.create()
    key = ObservationKey(StreamKey(*(uid(n) for n in range(1, 5))), 1)
    payload = b'{"rtt":null}'
    envelope = ObservationEnvelope(
        key,
        RawObject.from_bytes(shadow.site, payload),
        CaptureFormat.HISTORICAL_JSON,
        "legacy.quickping",
        TargetRole.BACKUP,
        "a" * 64,
    )
    shadow.record(envelope)

    def digests():
        return {
            p.name: sha256(p.read_bytes()).hexdigest() for p in shadow.root.iterdir()
        }

    before = digests()
    enable(monkeypatch, shadow)
    app = create_isolated_v2_app()
    url = f"/api/v2/sites/{shadow.site}"
    with TestClient(app) as client:
        status = client.get(url + "/repository")
        assert status.status_code == 200
        assert status.json() == {
            "site_id": shadow.site,
            "access": "isolated_read_only",
            "domains": {"static": 1, "dynamic": 1, "tasks": 1, "history": 1},
        }
        path = "/observations/" + "/".join(uid(n) for n in (2, 3, 4))
        result = client.get(url + path + "/1")
        assert result.status_code == 200
        assert result.json() == {
            "site_id": uid(1),
            "source_id": uid(2),
            "session_id": uid(3),
            "generation_id": uid(4),
            "sequence": 1,
            "raw_sha256": sha256(payload).hexdigest(),
            "byte_length": len(payload),
            "capture_format": "historical_json",
            "source_profile": "legacy.quickping",
            "target_role": "BACKUP",
        }
        assert client.get(url + path + "/0").status_code == 422
        assert client.get(url + path + "/2").status_code == 404
        assert client.get(f"/api/v2/sites/{uid(7)}" + path + "/1").status_code == 404
        assert client.post(url + "/repository").status_code == 405
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
        assert client.get(url + "/repository").status_code == 503
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    assert digests() == before


def test_partial_binding_refused_before_startup(settings, monkeypatch):
    paths, shadow = settings
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(shadow.root))
    with pytest.raises(ValueError, match="isolated TEST configuration"):
        create_app(RuntimeMode.TEST, paths=paths)
    assert not paths.data_root.exists()


def test_wrong_site_profile_or_runtime_refused_before_startup(settings, monkeypatch):
    paths, shadow = settings
    shadow.create()
    enable(monkeypatch, shadow)
    with pytest.raises(ValueError, match="isolated TEST configuration"):
        create_app(RuntimeMode.SERVER, paths=paths)
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", uid(2))
    with pytest.raises(RepositoryUnavailable):
        create_app(RuntimeMode.TEST, paths=paths)
    monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", shadow.site)
    monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_PROFILE", "foundation")
    with pytest.raises(RepositoryUnavailable):
        create_app(RuntimeMode.TEST, paths=paths)
    assert not paths.data_root.exists()


def test_product_and_active_roots_must_agree_and_not_overlap(settings, monkeypatch):
    paths, shadow = settings
    enable(monkeypatch, shadow)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(shadow.root))
    with pytest.raises(ValueError, match="isolated active TEST DataRoot"):
        create_app(RuntimeMode.TEST, paths=paths)
    with pytest.raises(RepositoryUnavailable):
        create_app(RuntimeMode.TEST, paths=PathResolver(data_root=shadow.root))
    assert not paths.data_root.exists()
    assert not shadow.root.exists()


def test_real_app_typed_business_reads_are_exact_and_site_scoped(settings, monkeypatch):
    from netconsole.core.v2_identity_contract import (
        BatchKey,
        DeviceKey,
        LocalDeviceBinding,
    )
    from netconsole.repositories.v2_shadow import FactKind

    _, shadow = settings
    shadow.create()
    stream = StreamKey(*(uid(n) for n in range(1, 5)))
    key = ObservationKey(stream, 17)
    binding = LocalDeviceBinding(
        uid(7), 50, DeviceKey(uid(1), uid(9)), uid(8), "static"
    )
    shadow.register_binding(binding)
    envelope = ObservationEnvelope(
        key,
        RawObject.from_bytes(shadow.site, b"{}"),
        CaptureFormat.HISTORICAL_JSON,
        "legacy.quickping",
        TargetRole.PRIMARY,
        "a" * 64,
    )
    shadow.record(envelope)
    shadow.receipt(BatchKey(stream, 17, 19), "persisted", "b" * 64)
    shadow.fact(key, FactKind.STATE, uid(9), "state.v1", {"state": None, "value": 0})
    shadow.rebuild_current()
    enable(monkeypatch, shadow)
    with TestClient(create_isolated_v2_app()) as client:
        url = f"/api/v2/sites/{shadow.site}"
        streams = f"/streams/{uid(2)}/{uid(3)}/{uid(4)}"
        b = f"/bindings/{uid(7)}/{uid(8)}/static/50"
        assert client.get(url + b).json()["device_id"] == uid(9)
        assert client.get(url + b.replace(uid(8), uid(88))).status_code == 404
        assert (
            client.get(url + f"/bindings/{uid(7)}/{uid(8)}/static/0").status_code == 422
        )
        receipt = streams + "/batches/17/19/receipts"
        assert client.get(url + receipt).json()["receipts"] == {"persisted": "b" * 64}
        assert client.get(url + receipt.replace("17/19", "17/18")).status_code == 404
        assert client.get(url + receipt.replace("17/19", "19/17")).status_code == 422
        cur = streams + f"/current/state/{uid(9)}/state.v1"
        result = client.get(url + cur).json()
        assert result["observed_sequence"] == 17 and result["fields"] == {
            "state": None,
            "value": 0,
        }
        assert client.get(url + cur.replace("state.v1", "state.v2")).status_code == 404
        for path in (b, receipt, cur):
            assert client.get(f"/api/v2/sites/{uid(88)}" + path).status_code == 404
