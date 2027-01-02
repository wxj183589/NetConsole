"""Actual readonly receipt bytes; synthetic OS lease/identity on Linux."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.storage import v2_catalog_operator_receipt as reader

_VOLUME = "0000000000000007"
_SITE = 9007199254740993


@pytest.fixture
def profile(tmp_path, monkeypatch):
    # Physical data stays under pytest TEST. The logical owner profile and
    # operational root below are fabricated handles, never accessed by Path.
    loc = reader.TrustedCatalogReceiptLocation(
        Path(Path.cwd().anchor) / "synthetic-operator-control",
        _VOLUME, "1" * 32,
    )
    root = Path(Path.cwd().anchor) / "synthetic-persistent-data"
    file = tmp_path / "fixture-only"
    fields = {
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "state": "READY",
        "root": str(root), "root_volume_id": _VOLUME, "root_file_id": "2" * 32,
        "site_id": str(_SITE), "site_schema": 3,
        "static_snapshot_sha256": "a" * 64, "ready_marker_sha256": "b" * 64,
    }
    held = {"active": False, "profile_volume": _VOLUME, "profile_file": loc.file_id, "receipt_volume": 7}

    @contextmanager
    def lease(directory):
        assert directory == loc.directory
        held["active"] = True
        try:
            yield SimpleNamespace(volume_id=held["profile_volume"], file_id=held["profile_file"])
        finally:
            held["active"] = False

    class Native:
        def open_checked(self, path, stack, *, directory, read_control, snapshot_reader):
            assert held["active"] and path == loc.directory / "catalog-enrollment.json"
            assert not directory and read_control and snapshot_reader
            if file.is_symlink():
                raise ValueError("synthetic alias rejected")
            return stack.enter_context(file.open("rb")), SimpleNamespace(volume=held["receipt_volume"])

        def snapshot_length(self, handle, limit):
            assert handle.readable() and not handle.writable()
            length = file.stat().st_size
            if length > limit:
                raise ValueError("synthetic oversized receipt")
            return length

        def read_snapshot(self, handle, length):
            return handle.read(length)

    class Acl:
        def check(self, handle, *, protected):
            assert held["active"] and not protected and not handle.writable()

    monkeypatch.setattr(reader, "_protected_profile", lease)
    monkeypatch.setattr(reader, "_Win32", Native)
    monkeypatch.setattr(reader, "_PrivateCaptureAcl", Acl)
    return loc, file, fields, held


def _bytes(fields):
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _read(loc, site=_SITE):
    return reader.read_approved_catalog_receipt(loc, expected_site_id=site, expected_site_schema=3)


def test_read_exact_receipt_preserves_approved_independent_digest_and_source(profile):
    loc, file, fields, held = profile
    original = _bytes(fields)
    file.write_bytes(original)
    before = hashlib.sha256(file.read_bytes()).digest()
    loaded = _read(loc)
    assert loaded.root == Path(fields["root"]) and loaded.root_file_id == "2" * 32
    assert loaded.site_id == _SITE and loaded.site_schema == 3
    assert loaded.ready_marker_sha256 == "b" * 64 and loaded.static_snapshot_sha256 == "a" * 64
    assert not held["active"] and hashlib.sha256(file.read_bytes()).digest() == before


@pytest.mark.parametrize("change", [
    {"state": "INCOMPLETE"}, {"site_id": "7001"}, {"site_schema": 4}, {"schema": True},
    {"token": "not joined"}, {"endpoint": "not joined"}, {"ready_marker_sha256": "x"},
    {"root_file_id": "1" * 32},
])
def test_reject_scope_or_shape_mismatch(profile, change):
    loc, file, fields, _ = profile
    file.write_bytes(_bytes({**fields, **change}))
    with pytest.raises(ValueError):
        _read(loc)


def test_reject_missing_noncanonical_invalid_utf8_duplicate_and_oversize(profile):
    loc, file, fields, _ = profile
    with pytest.raises(FileNotFoundError):
        _read(loc)
    for raw in [
        _bytes(fields) + b"\n", b"\xff", b'{"schema":1,' + _bytes(fields)[1:], b"x" * 4097,
        _bytes({**fields, "root": str(loc.directory / "overlap")}),
    ]:
        file.write_bytes(raw)
        with pytest.raises(ValueError):
            _read(loc)


def test_profile_identity_precheck_and_child_volume_and_symlink(profile):
    loc, file, fields, held = profile
    file.write_bytes(_bytes(fields))
    held["profile_file"] = "3" * 32
    with pytest.raises(ValueError, match="different native identity"):
        _read(loc)
    held["profile_file"] = loc.file_id
    held["receipt_volume"] = 8
    with pytest.raises(ValueError, match="approved volume"):
        _read(loc)
    held["receipt_volume"] = 7
    target = file.with_name("fixture-target")
    file.rename(target)
    try:
        file.symlink_to(target)
    except OSError:
        pytest.skip("TEST filesystem does not grant symlink creation")
    with pytest.raises(ValueError, match="alias"):
        _read(loc)


def test_production_fails_closed_when_shared_profile_helper_missing(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "netconsole.storage.v2_persistent_bootstrap", None)
    root = Path(Path.cwd().anchor) / "synthetic-profile-unavailable"
    with pytest.raises(RuntimeError, match="not available"):
        _read(reader.TrustedCatalogReceiptLocation(root, _VOLUME, "1" * 32))


def test_fixed_selector_pins_a_distinct_control_child_without_accepting_a_path(tmp_path, monkeypatch):
    logical_parent = Path(Path.cwd().anchor) / "synthetic-appdata" / "NetConsole-V2-Operator"
    payload = {"kind": "netconsole-v2-catalog-selection", "schema": 1, "site_id": str(_SITE),
               "volume_id": _VOLUME, "file_id": "2" * 32}
    fixture = tmp_path / "selection-only"

    @contextmanager
    def lease(directory):
        assert directory == logical_parent
        yield SimpleNamespace(volume_id=_VOLUME, file_id="1" * 32)

    class Native:
        def open_checked(self, path, held, *, directory, read_control, snapshot_reader):
            assert path == logical_parent / "catalog-selection.json"
            assert not directory and read_control and snapshot_reader
            stream = held.enter_context(fixture.open("rb"))
            return stream, SimpleNamespace(volume=7)

        def snapshot_length(self, handle, limit):
            return min(fixture.stat().st_size, limit)

        def read_snapshot(self, handle, length):
            return handle.read(length)

    monkeypatch.setattr(reader, "_protected_profile", lease)
    monkeypatch.setattr(reader, "_Win32", Native)
    monkeypatch.setattr(reader, "_PrivateCaptureAcl", lambda: SimpleNamespace(check=lambda *a, **k: None))
    fixture.write_bytes(_bytes(payload))
    original = fixture.read_bytes()
    selection = reader.read_fixed_catalog_selection(logical_parent)
    assert selection.location.directory == logical_parent / "catalog-control"
    assert selection.location.file_id == "2" * 32 and selection.site_id == _SITE
    assert fixture.read_bytes() == original
    fixture.write_bytes(_bytes({**payload, "schema": 2}))
    second = reader.read_fixed_catalog_selection(logical_parent)
    assert second.additive and second.site_id == _SITE
    assert second.location.directory == logical_parent / f"catalog-control-{_SITE}"
    for change in [{"root": "elsewhere"}, {"file_id": "1" * 32}]:
        fixture.write_bytes(_bytes({**payload, **change}))
        with pytest.raises(ValueError):
            reader.read_fixed_catalog_selection(logical_parent)


def test_schema_two_selection_uses_opaque_site_only_and_requires_both_receipt_pins(profile):
    loc, file, fields, _ = profile
    approved = {
        **fields, "schema": 2, "primary_site_id": "9007199254740994",
        "primary_ready_marker_sha256": "c" * 64,
    }

    def read_additive():
        return reader.read_approved_catalog_receipt(loc, expected_site_id=_SITE, expected_site_schema=3, additive=True)

    file.write_bytes(_bytes(approved))
    with pytest.raises(ValueError):
        _read(loc)
    result = read_additive()
    assert result.primary_site_id == 9007199254740994
    assert result.primary_ready_marker_sha256 == "c" * 64
    for change in [
        {"primary_site_id": str(_SITE)}, {"primary_ready_marker_sha256": "b" * 64},
        {"primary_ready_marker_sha256": None}, {"schema": 1},
    ]:
        file.write_bytes(_bytes({**approved, **change}))
        with pytest.raises(ValueError):
            read_additive()


def test_fixed_roster_preserves_opaque_ids_and_rejects_paths_duplicates_or_foreign_primary(tmp_path, monkeypatch):
    operator = Path(Path.cwd().anchor) / "synthetic-appdata" / "NetConsole-V2-Operator"
    marker = tmp_path / "roster"
    first = {"site_id": str(_SITE + 1), "volume_id": _VOLUME, "file_id": "2" * 32}
    second = {"site_id": str(_SITE + 2), "volume_id": _VOLUME, "file_id": "3" * 32}
    expected = {
        "kind": "netconsole-v2-catalog-site-roster", "schema": 1, "primary_site_id": str(_SITE),
        "sites": [first, second],
    }

    @contextmanager
    def lease(path):
        assert path == operator
        yield SimpleNamespace(volume_id=_VOLUME, file_id="1" * 32)

    class Native:
        def open_checked(self, path, held, *, directory, read_control, snapshot_reader):
            assert path == operator / "catalog-site-roster.json"
            assert not directory and read_control and snapshot_reader
            return held.enter_context(marker.open("rb")), SimpleNamespace(volume=7)

        def snapshot_length(self, handle, limit):
            length = marker.stat().st_size
            if length > limit:
                raise ValueError
            return length

        def read_snapshot(self, handle, length):
            return handle.read(length)

    monkeypatch.setattr(reader, "_protected_profile", lease)
    monkeypatch.setattr(reader, "_Win32", Native)
    monkeypatch.setattr(reader, "_PrivateCaptureAcl", lambda: SimpleNamespace(check=lambda *a, **k: None))
    marker.write_bytes(_bytes(expected))
    options = reader.read_fixed_catalog_roster(operator, _SITE)
    assert list(options) == [_SITE + 1, _SITE + 2]
    assert options[_SITE + 1].directory == operator / f"catalog-control-{_SITE + 1}"
    for change in [
        {"sites": [first, first]},
        {"sites": [first, {**second, "file_id": first["file_id"]}]},
        {"sites": [{**first, "root": "nope"}]},
        {"sites": [{**first, "site_id": str(_SITE)}]},
        {"sites": [first] * 9},
        {"primary_site_id": str(_SITE + 1)},
    ]:
        marker.write_bytes(_bytes({**expected, **change}))
        with pytest.raises(ValueError):
            reader.read_fixed_catalog_roster(operator, _SITE)
