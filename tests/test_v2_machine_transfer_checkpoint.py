"""Machine-transfer checkpoint boundaries not covered by full transfer fixtures."""
import json
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_machine_transfer as transfer


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _prior_revisions(manifest):
    return [
        {
            "package_id": str(revision) * 64, "source_id": manifest["source_id"],
            "generation_id": manifest["generation_id"], "revision": revision,
            "device_bindings": [], "task_bindings": [[600 + revision, 700 + revision]],
        }
        for revision in range(1, manifest["revision"])
    ]


def test_duplicate_transfer_clears_only_its_committed_pending_marker(tmp_path, monkeypatch):
    ledger_path = tmp_path / "raw" / "machine-transfer" / "import-ledger.json"
    ledger_path.parent.mkdir(parents=True)
    manifest = {"site_id": 503, "source_id": 17, "generation_id": 23, "revision": 4}
    package_id = "a" * 64
    ledger = [*_prior_revisions(manifest), {
        "package_id": package_id, "source_id": manifest["source_id"],
        "generation_id": manifest["generation_id"], "revision": manifest["revision"],
        "device_bindings": [[91, 11]], "task_bindings": [[701, 801]],
    }]
    ledger_path.write_bytes(_canonical({"schema": 1, "packages": ledger}))
    marker = ledger_path.with_name("import-pending.json")
    marker.write_bytes(_canonical({
        **manifest, "package_id": package_id, "schema": 2,
        "bindings": [[91, 11]], "tasks": [[701, 801, 901]], "inflight": None,
    }))

    monkeypatch.setattr(transfer, "_read_package", lambda _: (package_id, manifest, [], [], {}))
    monkeypatch.setattr(transfer, "_reconcile_completed_package", lambda *args, **kwargs: "reconciled")

    marker_before = marker.read_bytes()
    ledger_path.write_bytes(_canonical({"schema": 1, "packages": ledger[-1:]}))
    with pytest.raises(ValueError, match="revision sequence"):
        transfer.import_machine_return(
            SimpleNamespace(site_id=503, directory=tmp_path), tmp_path / "return.zip",
            source_id=17, generation_id=23,
        )
    assert marker.read_bytes() == marker_before
    ledger_path.write_bytes(_canonical({"schema": 1, "packages": ledger}))

    assert transfer.import_machine_return(
        SimpleNamespace(site_id=503, directory=tmp_path), tmp_path / "return.zip",
        source_id=17, generation_id=23,
    ) == "reconciled"

    assert not marker.exists()


def test_duplicate_transfer_does_not_hide_another_unconfirmed_import(tmp_path, monkeypatch):
    ledger_path = tmp_path / "raw" / "machine-transfer" / "import-ledger.json"
    ledger_path.parent.mkdir(parents=True)
    manifest = {"site_id": 503, "source_id": 17, "generation_id": 23, "revision": 4}
    ledger_path.write_bytes(_canonical({"schema": 1, "packages": [*_prior_revisions(manifest), {
        "package_id": "a" * 64, "source_id": manifest["source_id"],
        "generation_id": manifest["generation_id"], "revision": manifest["revision"],
        "device_bindings": [], "task_bindings": [],
    }]}))
    marker = ledger_path.with_name("import-pending.json")
    marker.write_bytes(_canonical({
        **manifest, "package_id": "b" * 64, "schema": 2,
        "bindings": None, "tasks": [], "inflight": None,
    }))

    monkeypatch.setattr(transfer, "_read_package", lambda _: ("a" * 64, manifest, [], [], {}))
    monkeypatch.setattr(transfer, "_reconcile_completed_package", lambda *args, **kwargs: "reconciled")

    with pytest.raises(ValueError, match="previous import is unconfirmed"):
        transfer.import_machine_return(
            SimpleNamespace(site_id=503, directory=tmp_path), tmp_path / "return.zip",
            source_id=17, generation_id=23,
        )

    assert marker.exists()

def test_machine_ledger_huge_revision_is_rejected_before_checkpoint_changes(tmp_path, monkeypatch):
    from netconsole.core.v2_integer_identity import SQLITE_MAX_ID

    ledger_path = tmp_path / "raw" / "machine-transfer" / "import-ledger.json"
    ledger_path.parent.mkdir(parents=True)
    package_id = "a" * 64
    manifest = {"site_id": 503, "source_id": 17, "generation_id": 23, "revision": SQLITE_MAX_ID}
    ledger_path.write_bytes(_canonical({"schema": 1, "packages": [{
        "package_id": package_id, "source_id": 17, "generation_id": 23,
        "revision": SQLITE_MAX_ID, "device_bindings": [], "task_bindings": [],
    }]}))
    marker = ledger_path.with_name("import-pending.json")
    marker.write_bytes(_canonical({
        **manifest, "package_id": package_id, "schema": 2,
        "bindings": [], "tasks": [], "inflight": None,
    }))
    monkeypatch.setattr(transfer, "_read_package", lambda _: (package_id, manifest, [], [], {}))

    ledger_before = ledger_path.read_bytes()
    marker_before = marker.read_bytes()
    with pytest.raises(ValueError, match="revision sequence"):
        transfer.import_machine_return(
            SimpleNamespace(site_id=503, directory=tmp_path), tmp_path / "return.zip",
            source_id=17, generation_id=23,
        )
    assert ledger_path.read_bytes() == ledger_before
    assert marker.read_bytes() == marker_before
