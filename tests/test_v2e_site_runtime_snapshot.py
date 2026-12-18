"""E04: actual product site service, strict replay and ordinary registry snapshots."""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.services.site_storage import SiteApplicationService, SiteStorageError


def setup_sites(tmp_path):
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    service = SiteApplicationService(paths)
    paths.config_dir.mkdir(parents=True)
    entries = []
    for name in ("test-a", "test-b"):
        paths.ensure_site_dirs(name)
        entries.append(
            {"site_id": name, "display_name": name, "relative_path": f"sites/{name}"}
        )
    service.registry.path.write_text(json.dumps({"sites": entries}), encoding="utf-8")
    service.manager.set_current_site_reference("test-a", site_id="test-a")
    return service


def test_runtime_summary_round_trip_refresh_and_parallel_readers(tmp_path):
    svc = setup_sites(tmp_path)
    path = svc.registry.path
    for site in ("test-a", "test-b", "test-a"):
        receipt = svc.switch_site(site)
        with ThreadPoolExecutor(max_workers=3) as pool:
            bodies = list(pool.map(lambda _: svc.get_runtime_context(), range(6)))
        assert all(b == bodies[0] for b in bodies)
        assert receipt["site_id"] == bodies[0]["active_site_id"] == site
        assert (
            bodies[0]["registry_revision"]
            == hashlib.sha256(path.read_bytes()).hexdigest()
        )
        assert [r["site_id"] for r in bodies[0]["sites"] if r["active"]] == [site]


def test_runtime_snapshot_digest_and_rows_survive_concurrent_replace(
    tmp_path, monkeypatch
):
    svc = setup_sites(tmp_path)
    path = svc.registry.path
    previous = path.read_bytes()
    original = Path.read_bytes

    def interleave(p):
        content = original(p)
        if p == path:
            changed = json.loads(content)
            changed["sites"][0]["display_name"] = "Updated"
            swap = path.with_suffix(".stage")
            swap.write_text(json.dumps(changed), encoding="utf-8")
            swap.replace(path)
        return content

    with monkeypatch.context() as m:
        m.setattr(Path, "read_bytes", interleave)
        response = svc.get_runtime_context()
    assert response["sites"][0]["display_name"] == "test-a"
    assert response["registry_revision"] == hashlib.sha256(previous).hexdigest()
    later = svc.get_runtime_context()
    assert any(s["display_name"] == "Updated" for s in later["sites"])
    assert later["registry_revision"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_runtime_legacy_discovery_hashes_published_registry(tmp_path):
    svc = setup_sites(tmp_path)
    svc.registry.path.unlink()
    db = svc.paths.site_db_path("test-a")
    db.touch()  # discovery looks only for existence, never opens this synthetic file
    records, rev = svc.registry.refresh_with_revision()
    assert [r.site_id for r in records] == ["test-a"]
    assert rev == hashlib.sha256(svc.registry.path.read_bytes()).hexdigest()


@pytest.mark.parametrize("payload", [b"{bad", b"[]", b'{"sites":[]}\n'])
def test_runtime_invalid_or_empty_registry_retains_byte_revision(tmp_path, payload):
    svc = setup_sites(tmp_path)
    svc.registry.path.write_bytes(payload)
    records, rev = svc.registry.refresh_with_revision()
    assert not records
    assert rev == hashlib.sha256(payload).hexdigest()


def test_runtime_replay_stays_strict_and_does_not_rewrite(tmp_path, monkeypatch):
    svc = setup_sites(tmp_path)
    for name, value in {
        "NETCONSOLE_DEV_REAL_DATA": "1",
        "NETCONSOLE_SITE_DATA_MODE": "read_only",
        "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_SITE_SWITCH_MODE": "ephemeral_read_only",
        "NETCONSOLE_ACTIVE_SITE_ID": "test-b",
    }.items():
        monkeypatch.setenv(name, value)
    before = svc.registry.path.read_bytes()
    monkeypatch.setattr(
        svc.registry,
        "refresh_with_revision",
        lambda: pytest.fail(
            "strict read-only registry must not use compatibility discovery"
        ),
    )
    assert svc.get_runtime_context()["active_site_id"] == "test-b"
    assert svc.registry.path.read_bytes() == before
    svc.registry.path.write_bytes(b"{bad")
    with pytest.raises(SiteStorageError):
        svc.get_runtime_context()
    assert svc.registry.path.read_bytes() == b"{bad"
