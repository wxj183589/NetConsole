from contextlib import contextmanager
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_static_catalog_import_approval as imports
from netconsole.backend.v2_persistent_catalog_child import _import_command
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt


def _bytes(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


def test_protected_static_import_receipt_and_owned_command(tmp_path, monkeypatch):
    operator, inbox, data = (tmp_path / name for name in ("operator", "inbox", "data"))
    primary_id = 9007199254740995
    primary = ApprovedCatalogReceipt(data, "00" * 8, "ab" * 16, primary_id, 3, "12" * 32, "34" * 32)
    record = {
        "kind": "netconsole-v2-static-import-approval", "schema": 1, "primary_site_id": str(primary_id),
        "primary_ready_marker_sha256": primary.ready_marker_sha256, "candidate_site_id": "9007199254740993",
        "static_snapshot_sha256": sha256(b"independently approved synthetic bytes").hexdigest(),
        "inbox": str(inbox), "inbox_volume_id": "45" * 8, "inbox_file_id": "56" * 16,
    }
    raw = _bytes(record)

    class Control:
        @staticmethod
        def open_checked(path, held, **permissions):
            assert path == operator / "catalog-static-import.json"
            assert permissions == {"directory": False, "read_control": True, "snapshot_reader": True}
            return path, SimpleNamespace(volume=7)

        @staticmethod
        def snapshot_length(path, limit):
            assert isinstance(path, Path) and limit == 4096
            return len(raw)

        @staticmethod
        def read_snapshot(path, length):
            assert length == len(raw)
            return raw

    @contextmanager
    def protected(path):
        assert path == operator
        yield SimpleNamespace(
            canonical_root=operator, api=Control(), volume_id=f"{7:016x}",
            acl=SimpleNamespace(check=lambda _handle, *, protected: None),
        )

    monkeypatch.setattr(imports, "pin_operator_private_windows_profile", protected)
    plan = imports.read_static_catalog_import_approval(operator, primary)
    assert plan.plan.primary.site_id == str(primary_id) and plan.plan.primary.site_id_int == primary_id
    assert plan.target_site_id == 9007199254740993 and plan.inbox == inbox
    applied = []
    monkeypatch.setattr(imports, "import_approved_static_snapshot", lambda *a, **kw: applied.append((a, kw)))
    message = {"command": "import-static", "request_id": "98" * 16, "site_id": str(primary_id), "launch_id": "ab" * 16}

    def send(request, approval=plan):
        stream = StringIO()
        assert _import_command(
            request, approval=approval, site_id=primary_id, launch_id=message["launch_id"],
            apply=lambda: approval.apply(data), output=stream,
        )
        return json.loads(stream.getvalue())

    assert send(message, approval=None)["status"] == "failed"
    assert send(message | {"filename": "Other.json"})["status"] == "failed"
    assert send(message | {"site_id": 2})["status"] == "failed"
    assert send(message | {"launch_id": "other"})["status"] == "failed"
    assert applied == []
    assert send(message) == {"event": "static-import", "status": "imported", "request_id": message["request_id"]}
    assert applied == [((data, plan.plan), {
        "inbox": inbox, "filename": "Static.json", "inbox_volume_id": plan.volume_id, "inbox_file_id": plan.file_id,
    })]
    named = record | {"schema": 2, "filename": "NetConsole-V2-Static-9007199254740993.json"}
    raw = _bytes(named)
    plan = imports.read_static_catalog_import_approval(operator, primary)
    assert plan.filename == named["filename"]
    plan.apply(data)
    assert applied[-1] == ((data, plan.plan), {
        "inbox": inbox, "filename": named["filename"],
        "inbox_volume_id": plan.volume_id, "inbox_file_id": plan.file_id,
    })
    for changes in ({"inbox": str(data / "inbox")}, {"primary_ready_marker_sha256": "00" * 32},
                    {"candidate_site_id": str(primary_id)}, {"candidate_site_id": 9007199254740993},
                    {"filename": "../Static.json"}, {"filename": "Static.txt"}):
        raw = _bytes(named | changes)
        with pytest.raises(ValueError):
            imports.read_static_catalog_import_approval(operator, primary)
