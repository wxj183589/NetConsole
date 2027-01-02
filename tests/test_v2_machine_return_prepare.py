"""Isolated operator workflow; no actual Windows grant or business data touched."""
from contextlib import contextmanager
from io import StringIO
import json
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_product_machine_return_prepare as prepare


@pytest.fixture
def authority(tmp_path, monkeypatch):
    operator = tmp_path / "NetConsole-V2-Operator"
    operator.mkdir()
    directory = operator / "catalog-control"
    directory.mkdir()
    selection = SimpleNamespace(
        site_id=503, additive=False,
        location=SimpleNamespace(directory=directory, volume_id="1"*16, file_id="2"*32),
    )
    receipt = SimpleNamespace(
        root=tmp_path / "business", site_id=503, ready_marker_sha256="a"*64,
        root_volume_id="3"*16, root_file_id="4"*32, static_snapshot_sha256="b"*64,
        primary_site_id=None, primary_ready_marker_sha256=None,
    )
    target = SimpleNamespace(
        canonical_root=tmp_path / "approved-exports", volume_id="5"*16, file_id="6"*32,
    )
    writes = []
    current = {"selection": selection, "receipt": receipt, "sources": [(1, 2)]}
    class Native:
        def snapshot_length(self, handle, cap):
            assert cap == 4096
            return len(handle.read_bytes())
        def read_snapshot(self, handle, length):
            return handle.read_bytes()
    @contextmanager
    def profile(path):
        assert path in (operator, directory)
        yield SimpleNamespace(
            canonical_root=path, volume_id="1"*16, file_id="2"*32 if path == directory else "7"*32,
            api=Native(),
        )
    class Query:
        def execute(self, sql):
            assert "source_generations" in sql
            return SimpleNamespace(fetchall=lambda: list(current["sources"]))
        def close(self):
            pass
    @contextmanager
    def site_scope(enrollment):
        assert enrollment.site_id == 503 and enrollment.root == receipt.root
        yield SimpleNamespace(_open=lambda name: Query())
    @contextmanager
    def destination_scope(path, root):
        assert path == operator and root == receipt.root
        yield target
    ticket = operator / "catalog-machine-return-approval.json"
    lldp_ticket = operator / "catalog-machine-return-lldp-approval.json"
    optical_ticket = operator / "catalog-machine-return-optical-approval.json"
    def pin(scope, path, _held):
        assert path in (ticket, lldp_ticket, optical_ticket, operator / "catalog-selection.json", directory / "catalog-enrollment.json")
        return path, {ticket: "8"*32, lldp_ticket: "a"*32, optical_ticket: "b"*32, operator / "catalog-selection.json": "9"*32,
                      directory / "catalog-enrollment.json": "0"*32}[path]
    def require_absent(scope, path):
        assert path in (ticket, lldp_ticket, optical_ticket)
        if path.exists():
            raise FileExistsError("existing protected collection grant")
    def create(scope, path, held, forbidden):
        assert path in (ticket, lldp_ticket, optical_ticket)
        identity = "b"*32 if path == optical_ticket else "a"*32 if path == lldp_ticket else "8"*32
        assert identity not in forbidden
        with path.open("xb"):
            pass
        writes.append("CREATE_NEW")
        return path, identity
    monkeypatch.setattr(prepare, "_protected_profile", profile)
    monkeypatch.setattr(prepare, "read_fixed_catalog_selection", lambda _: current["selection"])
    monkeypatch.setattr(prepare, "read_approved_catalog_receipt", lambda *a, **kw: current["receipt"])
    monkeypatch.setattr(prepare, "open_pinned_catalog_scope", site_scope)
    monkeypatch.setattr(prepare, "open_static_export_destination", destination_scope)
    monkeypatch.setattr(prepare, "_pin_raw_object", pin)
    monkeypatch.setattr(prepare, "_require_absent", require_absent)
    monkeypatch.setattr(prepare, "_create_file", create)
    monkeypatch.setattr(prepare, "_write_marker_handle", lambda path, raw: path.write_bytes(raw))
    return operator, ticket, current, writes


def test_explicit_fixed_operator_grant_no_automatic_creation_or_overwrite(authority):
    operator, ticket, current, writes = authority
    previews = []
    with pytest.raises(PermissionError, match="explicit"):
        prepare.prepare_fixed_machine_return_approval(operator, review=previews.append, confirm=lambda: False)
    assert not ticket.exists() and not writes
    assert previews[0]["operations"] == [
        "AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY", "MR_MESH_LINK", "AC_MESH_LINK",
    ]
    assert "UNKNOWN_OPERATION" not in previews[0]["operations"]
    result = prepare.prepare_fixed_machine_return_approval(operator, review=previews.append, confirm=lambda: True)
    assert json.loads(ticket.read_bytes()) == result
    assert result["site_id"] == 503 and result["source_id"] == 1 and result["generation_id"] == 2
    exact = ticket.read_bytes()
    with pytest.raises(FileExistsError):
        prepare.prepare_fixed_machine_return_approval(operator, review=previews.append, confirm=lambda: True)
    assert ticket.read_bytes() == exact and writes == ["CREATE_NEW"]


def test_changed_scope_or_multiple_sources_never_writes_grant(authority):
    operator, ticket, current, writes = authority
    current["sources"] = [(1, 2), (2, 3)]
    with pytest.raises(PermissionError, match="exactly one"):
        prepare.prepare_fixed_machine_return_approval(operator, review=lambda _: pytest.fail("ambiguous source reviewed"), confirm=lambda: True)
    current["sources"] = [(1, 2)]
    def confirm_changed():
        current["sources"] = [(1, 3)]
        return True
    with pytest.raises(PermissionError, match="changed during review"):
        prepare.prepare_fixed_machine_return_approval(operator, review=lambda _: None, confirm=confirm_changed)
    assert not ticket.exists() and not writes


def test_cli_requires_local_operator_and_exact_mode(monkeypatch):
    monkeypatch.setattr(prepare, "_local_console", lambda **_: False)
    monkeypatch.setattr(prepare, "prepare_fixed_machine_return_approval", lambda *a, **kw: pytest.fail("not local"))
    assert prepare.main(["--confirm-return-approval"]) == 1
    monkeypatch.setattr(prepare, "_local_console", lambda **_: True)
    assert prepare.main(["--confirm-return-approval", "--source-id", "1"]) == 1


def test_lldp_grant_is_new_and_does_not_expand_previously_issued_approval(authority):
    operator, ticket, current, writes = authority
    prepare.prepare_fixed_machine_return_approval(operator, review=lambda _: None, confirm=lambda: True)
    original = ticket.read_bytes()
    lldp_ticket = operator / "catalog-machine-return-lldp-approval.json"
    with pytest.raises(PermissionError, match="explicit"):
        prepare.prepare_fixed_machine_return_approval(operator, review=lambda _: None, confirm=lambda: False, lldp=True)
    assert not lldp_ticket.exists()
    result = prepare.prepare_fixed_machine_return_approval(
        operator, review=lambda _: None, confirm=lambda: True, lldp=True,
    )
    assert result["kind"] == "netconsole-v2-machine-return-lldp-approval"
    assert result["operations"] == ["SWITCH_LLDP"]
    assert ticket.read_bytes() == original and json.loads(lldp_ticket.read_bytes()) == result
    assert writes == ["CREATE_NEW","CREATE_NEW"]

def test_optical_grant_requires_separate_exact_operator_confirmation(authority):
    operator, ticket, _, writes = authority
    original = prepare.prepare_fixed_machine_return_approval(operator, review=lambda _: None, confirm=lambda: True, lldp=True)
    path=operator/"catalog-machine-return-optical-approval.json"
    with pytest.raises(PermissionError,match="explicit"):
        prepare.prepare_fixed_machine_return_approval(operator, review=lambda _: None, confirm=lambda: False,optical=True)
    assert not path.exists()
    record=prepare.prepare_fixed_machine_return_approval(operator,review=lambda _: None,confirm=lambda: True,optical=True)
    assert record["operations"]==["FIT_AP_OPTICAL"] and json.loads(path.read_bytes())==record
    assert original["operations"]==["SWITCH_LLDP"] and not ticket.exists()
    assert writes==["CREATE_NEW","CREATE_NEW"]


def test_catalog_child_machine_import_adds_only_registered_mesh_operations_with_grant(monkeypatch, tmp_path):
    from netconsole.backend import v2_persistent_catalog_child as child

    destination = SimpleNamespace(canonical_root=tmp_path)
    captured = {}

    class Session:
        def mutate(self, operation):
            operation(SimpleNamespace())

    @contextmanager
    def writer():
        yield Session()

    @contextmanager
    def mesh_grant():
        yield

    monkeypatch.setattr(child, "_machine_filename", lambda value: value)
    monkeypatch.setattr(child, "_read_package", lambda _path: (
        "a" * 64,
        {"site_id": 503, "source_id": 7, "generation_id": 8, "revision": 1},
        [], [{"operation": "MR_MESH_LINK"}], {},
    ))

    def imported(_site, _path, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(child, "import_machine_return", imported)
    message = {"command": "import-machine-transfer", "request_id": "b" * 32,
               "site_id": 503, "launch_id": "c" * 32, "filename": "mesh.zip"}
    assert child._machine_import_command(
        message, destination=destination, write_owner=SimpleNamespace(open=writer),
        site_id=503, launch_id="c" * 32, source_id=7, generation_id=8,
        output=StringIO(), hold_return=mesh_grant,
    )
    assert captured["allowed_operations"] == frozenset({
        "AC_FIT_AP_RESOURCES", "SWITCH_PORT_INVENTORY", "MR_MESH_LINK", "AC_MESH_LINK",
    })
    assert captured["expected_package_id"] == "a" * 64
    assert "UNKNOWN_OPERATION" not in captured["allowed_operations"]
