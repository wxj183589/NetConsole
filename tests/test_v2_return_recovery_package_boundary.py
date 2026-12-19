"""Only known, bounded, asset-free returns may gain recovery evidence."""
import hashlib
import json
from pathlib import Path
import stat
import zipfile

import pytest

from netconsole.services.site_sync import _eligible_for_asset_free_recovery

_PAYLOAD = (
    "return/databases/base/devices.db",
    "return/databases/current/devices.db",
    "return/databases/current/tasks.db",
)


@pytest.mark.parametrize(
    "case", ["valid", "undeclared", "duplicate", "link", "missing", "wrong-control", "wrong-payload", "oversized"],
)
def test_recovery_adopts_only_current_asset_free_package_shape(tmp_path: Path, monkeypatch, case: str):
    payloads = {name: f"synthetic: {name}".encode() for name in _PAYLOAD}
    checksums = {name: hashlib.sha256(data).hexdigest() for name, data in payloads.items()}
    manifest = {"package_type": "collection_return", "file_entries": [], "checksums": checksums}
    filename = tmp_path / "return.ncresult"
    with zipfile.ZipFile(filename, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("checksums.json", json.dumps({} if case == "wrong-control" else checksums))
        note = zipfile.ZipInfo("README.txt")
        if case == "link":
            note.create_system = 3
            note.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(note, "synthetic")
        for name, data in payloads.items():
            if case == "missing" and name == _PAYLOAD[-1]:
                continue
            archive.writestr(name, b"changed" if case == "wrong-payload" else data)
        if case == "undeclared":
            archive.writestr("unexpected-synthetic.txt", "not part of the trusted structure")
        if case == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate"):
                archive.writestr("README.txt", "duplicate synthetic note")
    if case == "oversized":
        monkeypatch.setattr("netconsole.services.site_sync._AUTO_RECOVERY_UNPACKED_LIMIT", 2)
    assert _eligible_for_asset_free_recovery(filename, manifest) is (case == "valid")
