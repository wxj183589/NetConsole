"""Product Quick Ping operator preparation, using fake native handles only."""

from contextlib import contextmanager
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import TrustedQuickPingRawSlot
from netconsole.backend import v2_product_quick_ping_prepare as host
from netconsole.backend.v2_product_quick_ping_approval import read_product_quick_ping_approval
from netconsole.repositories.v2_persistent_quick_ping_admission import AdmittedQuickPing
from netconsole.storage import v2_host_operator_approval as storage
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)

_CLOCK = 1234567890
_SITE = 9007199254740993
_VOLUME = f"{1:016x}"
_VERIFY_PREPARATION_DATA = host._verify_preparation_data


@pytest.fixture()
def scenario(monkeypatch):
    operator = Path.cwd() / "NetConsole-V2-Operator"
    location = TrustedCatalogReceiptLocation(operator / "catalog-control", _VOLUME, "c" * 32)
    selection = ApprovedCatalogSelection(location, _SITE)
    receipt = ApprovedCatalogReceipt(
        Path.cwd() / "synthetic-data", _VOLUME, "d" * 32, _SITE, 3, "e" * 64, "f" * 64,
    )
    intent = dict(
        kind="netconsole-v2-product-quick-ping-preparation", schema=1, site_id=str(_SITE),
        root_volume_id=_VOLUME, root_file_id=receipt.root_file_id, ready_marker_sha256=receipt.ready_marker_sha256,
        static_file_id="1" * 32, guard_file_id="2" * 32, tasks_file_id="3" * 32, history_file_id="4" * 32,
        raw_layer_id="5" * 32, grant_file_id="6" * 32, slot_count=4,
        admission_id=10, source_id=11, generation_id=12, device_id=13,
        address_id=14, role="PRIMARY", approved_address="192.0.2.1",
        issued_at_unix=_CLOCK - 10, expires_at_unix=_CLOCK + 100,
    )
    fake = SimpleNamespace(
        grant=b"", calls=[], grant_id="6" * 32, missing=False, open_writers=0, open_intents=0,
        provisioning_fails=False, writing_fails=False, writing_fails_empty=False,
        prepublish_nonempty=False, prepublish_unreadable=False, abandon_fails=False, clock=_CLOCK,
        grants_opened=[], grant_position=0, rewind_fails=False, preflight=[], preflight_failure=False,
        tools_verified=[], tools_failure=None,
    )
    admitted = AdmittedQuickPing(_SITE, 10, 15, 16)

    def raw(handle):
        if handle == "intent":
            return json.dumps(intent, sort_keys=True, separators=(",", ":")).encode()
        return fake.grant

    def length(handle, limit):
        if handle == "grant" and fake.prepublish_unreadable and "provision" in fake.calls:
            raise OSError("synthetic grant readback unavailable")
        size = len(raw(handle))
        if size > limit:
            raise ValueError("native size exceeds limit")
        return size

    def open_checked(path, held, **flags):
        assert path.parent == location.directory
        assert flags["directory"] is False and flags["read_control"] is True
        if path.name == host._INTENT:
            if fake.missing:
                raise FileNotFoundError
            fake.open_intents += 1
            held.callback(lambda: setattr(fake, "open_intents", fake.open_intents - 1))
            return "intent", SimpleNamespace(volume=1)
        assert path.name == host._GRANT
        fake.grants_opened.append(bool(flags.get("raw_writer")))
        if flags.get("raw_writer"):
            assert not fake.open_writers
            fake.open_writers += 1
            held.callback(lambda: setattr(fake, "open_writers", fake.open_writers - 1))
        else:
            assert not fake.open_writers
        return "grant", SimpleNamespace(volume=1, file_id=bytes.fromhex(fake.grant_id))

    def rewind(handle):
        assert fake.open_writers == 1 and handle == "grant"
        assert fake.grant_position == len(fake.grant) > 0
        if fake.rewind_fails:
            raise OSError("confirmed write, rewind unavailable")
        fake.grant_position = 0

    def read(handle, count):
        if handle == "intent":
            return raw(handle)[:count]
        position = fake.grant_position if fake.open_writers else 0
        return raw(handle)[position:position + count]

    @contextmanager
    def protected(path):
        assert path == location.directory
        yield SimpleNamespace(
            volume_id=_VOLUME, file_id=location.file_id,
            api=SimpleNamespace(
                open_checked=open_checked, snapshot_length=length,
                read_snapshot=read, rewind=rewind,
            ),
            acl=SimpleNamespace(check=lambda handle, protected: None),
        )

    def preflight(approval, raw_layer_id):
        assert fake.open_intents == 1
        fake.preflight.append((approval.scope.approved_request, raw_layer_id))
        if fake.preflight_failure:
            raise PermissionError("native DATA does not match the independently approved scope")

    def verify_tools():
        assert fake.open_intents == 1 and not fake.open_writers
        assert fake.preflight and fake.grants_opened == [False]
        fake.tools_verified.append(True)
        if fake.tools_failure is not None:
            raise fake.tools_failure

    def prepare(approval):
        assert fake.open_writers == fake.open_intents == 1
        assert approval.scope.approved_request.admission_id == admitted.admission_id
        assert approval.scope.reservation.enrollment.site_id == _SITE
        assert approval.approved_address == "192.0.2.1"
        fake.calls.append("admit")
        return admitted

    def provision(start, *, approved_raw_layer_id, slot_count):
        assert fake.open_writers == fake.open_intents == 1
        assert approved_raw_layer_id == intent["raw_layer_id"] and start.approved_admission is admitted
        fake.calls.append("provision")
        if fake.provisioning_fails:
            if fake.prepublish_nonempty:
                fake.grant = b"uncertain"
            raise OSError("synthetic allocation interrupted")
        return tuple(
            TrustedQuickPingRawSlot(start, i, "7" * 32, f"{i * 2:032x}", f"{i * 2 + 1:032x}") for i in range(1, slot_count + 1)
        )

    def abandon(approval, result):
        assert fake.open_writers == fake.open_intents == 1 and result is admitted
        assert approval.scope.approved_request.admission_id == admitted.admission_id
        fake.calls.append("abandon")
        if fake.abandon_fails:
            raise OSError("abandonment unconfirmed")
        return True

    def write(handle, data):
        assert fake.open_writers == fake.open_intents == 1 and handle == "grant" and fake.grant == b""
        fake.calls.append("publish")
        if fake.writing_fails_empty:
            raise OSError("synthetic write attempted without confirmed bytes")
        fake.grant = data
        fake.grant_position = len(data)
        if fake.writing_fails:
            raise OSError("synthetic flush status unknown")

    monkeypatch.setattr(host, "time", lambda: fake.clock)
    monkeypatch.setattr(storage, "_protected_profile", protected)
    monkeypatch.setattr(host, "read_fixed_catalog_selection", lambda path: selection)
    monkeypatch.setattr(host, "read_approved_catalog_receipt", lambda *_a, **_kw: receipt)
    monkeypatch.setattr(host, "_verify_preparation_data", preflight)
    monkeypatch.setattr(host, "verify_bundled_quick_ping_tools", verify_tools)
    monkeypatch.setattr(host, "prepare_persistent_quick_ping", prepare)
    monkeypatch.setattr(host, "provision_persistent_quick_ping_raw", provision)
    monkeypatch.setattr(host, "_write_marker_handle", write)
    monkeypatch.setattr(host, "abandon_persistent_quick_ping_preparation", abandon)
    return SimpleNamespace(operator=operator, selection=selection, receipt=receipt, intent=intent,
                           fake=fake, admitted=admitted)


def test_exact_independent_preparation_publishes_only_after_confirmed_native_allocation(scenario):
    f = scenario

    def confirm(approval):
        assert approval.approved_address == "192.0.2.1"
        assert f.fake.calls == []
        return True

    assert host.prepare_fixed_product_quick_ping(f.operator, confirm=confirm) is f.admitted
    assert f.fake.calls == ["admit", "provision", "publish"]
    grant, live_catalog = read_product_quick_ping_approval(f.selection, f.receipt, "b" * 32)
    assert grant.start.approved_admission == f.admitted
    assert live_catalog.approved_static_file_id == f.intent["static_file_id"]
    assert grant.start.approved_address == f.intent["approved_address"]
    assert all(key not in json.loads(f.fake.grant) for key in ("grant_file_id", "slot_count", "expires_at_unix"))
    previous = f.fake.grant
    with pytest.raises(ValueError):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: pytest.fail("occupied grant reused"))
    assert f.fake.grant == previous and f.fake.calls == ["admit", "provision", "publish"]


@pytest.mark.parametrize("field,value", [
    ("site_id", "4"), ("root_file_id", "0" * 32), ("ready_marker_sha256", "0" * 64),
    ("grant_file_id", "b" * 32), ("issued_at_unix", _CLOCK + 1), ("expires_at_unix", _CLOCK),
    ("approved_address", "239.1.0.1"), ("slot_count", 9), ("target_path", "caller"),
])
def test_bad_intent_cannot_reach_confirmation_or_data_writer(scenario, field, value):
    f = scenario
    f.intent[field] = value
    with pytest.raises((ValueError, PermissionError)):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: pytest.fail("untrusted intent"))
    assert not f.fake.calls and f.fake.grant == b""


def test_missing_or_denied_intent_never_creates_tasks_or_raw(scenario):
    f = scenario
    f.fake.missing = True
    with pytest.raises(FileNotFoundError):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: pytest.fail("absent intent"))
    f.fake.missing = False
    with pytest.raises(PermissionError):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: False)
    assert not f.fake.calls and f.fake.grant == b""


def test_intent_that_expires_during_local_confirmation_does_not_write(scenario):
    f = scenario

    def confirm(_):
        f.fake.clock = f.intent["expires_at_unix"]
        return True

    with pytest.raises(PermissionError):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=confirm)
    assert not f.fake.calls and f.fake.grant == b""


def test_failed_provision_leaves_grant_empty_and_uncertain_publication_is_never_retried(scenario):
    f = scenario
    f.fake.provisioning_fails = True
    with pytest.raises(OSError, match="allocation interrupted"):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: True)
    assert f.fake.calls == ["admit", "provision", "abandon"] and f.fake.grant == b""

    f.fake.provisioning_fails = False
    f.fake.writing_fails = True
    with pytest.raises(OSError, match="flush status unknown"):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: True)
    saved = f.fake.grant
    with pytest.raises(ValueError):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: pytest.fail("retried occupied grant"))
    assert f.fake.grant == saved


@pytest.mark.parametrize("attribute", ["prepublish_nonempty", "prepublish_unreadable"])
def test_uncertain_grant_before_publish_preserves_preparation(scenario, attribute):
    f = scenario
    f.fake.provisioning_fails = True
    setattr(f.fake, attribute, True)
    with pytest.raises(OSError, match="allocation interrupted"):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: True)
    assert f.fake.calls == ["admit", "provision"]


def test_attempted_publish_does_not_abandon_even_if_zero_bytes_remain(scenario):
    f = scenario
    f.fake.writing_fails_empty = True
    with pytest.raises(OSError, match="write attempted"):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: True)
    assert f.fake.grant == b"" and f.fake.calls == ["admit", "provision", "publish"]


def test_abandonment_failure_keeps_original_exception(scenario):
    f = scenario
    f.fake.provisioning_fails = f.fake.abandon_fails = True
    with pytest.raises(OSError, match="allocation interrupted") as error:
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: True)
    assert f.fake.calls == ["admit", "provision", "abandon"]
    assert "Quick Ping preparation abandonment unconfirmed" in error.value.__notes__


@pytest.mark.parametrize("platform,args,tty", [
    ("linux", ["--confirm-prepare"], True),
    ("win32", ["--confirm-prepare", "C:/untrusted-operator"], True),
    ("win32", ["--confirm-prepare"], False),
    ("win32", [], True),
])
def test_command_rejects_noninteractive_unapproved_arguments_before_profile_lookup(
    monkeypatch, capsys, platform, args, tty,
):
    monkeypatch.setattr(host, "sys", SimpleNamespace(
        platform=platform, argv=["prepare", *args], stdin=SimpleNamespace(isatty=lambda: tty),
        stderr=sys.stderr,
    ))
    monkeypatch.setattr(host, "_windows_operator_directory", lambda: pytest.fail("searched Windows profiles"))
    assert host.main() == 1
    assert capsys.readouterr().err.strip() == "NETCONSOLE_V2_QUICK_PING_PREPARATION_REQUIRES_LOCAL_OPERATOR"


def test_inspect_exact_intent_never_opens_grant_for_write_or_admits(scenario):
    f = scenario
    displayed = host.inspect_fixed_product_quick_ping(f.operator)
    assert "device 13, address 14 (PRIMARY 192.0.2.1)" in displayed
    assert f"Site {_SITE}" in displayed and "synthetic-data" in displayed
    assert "Admission 10, source 11, generation 12, Raw slots 4" in displayed
    assert str(f.intent["expires_at_unix"]) in displayed
    assert f.fake.calls == [] and f.fake.grant == b"" and f.fake.grants_opened == [False]
    f.intent["expires_at_unix"] = _CLOCK
    with pytest.raises(PermissionError, match="expired"):
        host.inspect_fixed_product_quick_ping(f.operator)


@pytest.mark.parametrize("mode,answer,expected", [
    ("--inspect-intent", None, 0), ("--verify-intent", None, 0),
    ("--confirm-prepare", "no", 1), ("--confirm-prepare", "PREPARE", 0),
])
def test_local_cli_displays_exact_protected_scope_and_requires_prepare(scenario, monkeypatch, capsys, mode, answer, expected):
    f = scenario
    monkeypatch.setattr(host, "sys", SimpleNamespace(
        platform="win32", argv=["prepare", mode], stdin=SimpleNamespace(isatty=lambda: True), stderr=sys.stderr,
    ))
    monkeypatch.setattr(host, "_windows_operator_directory", lambda: f.operator)

    def operator_input(prompt):
        assert answer is not None, "inspection prompted for approval"
        assert "Type PREPARE" in prompt
        return answer

    monkeypatch.setattr("builtins.input", operator_input)
    assert host.main() == expected
    assert "address 14 (PRIMARY 192.0.2.1)" in capsys.readouterr().out
    assert f.fake.tools_verified == ([True] if mode == "--verify-intent" else [])
    if answer == "PREPARE":
        assert f.fake.calls == ["admit", "provision", "publish"]
        assert f.fake.grant
    else:
        assert f.fake.calls == [] and f.fake.grant == b""




@pytest.mark.parametrize("case,expected", [
    ("valid", "READY_FOR_EXPLICIT_PREPARE"),
    ("absent", "INTENT_ABSENT_OR_UNAVAILABLE"),
    ("expired", "INTENT_EXPIRED"),
    ("future", "INTENT_INVALID_OR_NOT_CURRENT"),
    ("mismatched", "INTENT_INVALID_OR_MISMATCHED"),
    ("grant-occupied", "GRANT_UNCONFIRMED_OR_OCCUPIED"),
    ("grant-replaced", "GRANT_UNCONFIRMED_OR_OCCUPIED"),
    ("data-unconfirmed", "DATA_UNCONFIRMED"),
    ("data-mismatched", "DATA_MISMATCHED"),
    ("tools-absent", "TOOLS_UNCONFIRMED"),
    ("tools-tampered", "TOOLS_UNCONFIRMED"),
    ("selection-unconfirmed", "SELECTION_UNCONFIRMED"),
])
def test_verify_cli_reports_proved_status_without_writer_or_error_detail(
    scenario, monkeypatch, capsys, case, expected,
):
    f = scenario
    monkeypatch.setattr(host, "sys", SimpleNamespace(
        platform="win32", argv=["prepare", "--verify-intent"],
        stdin=SimpleNamespace(isatty=lambda: True), stderr=sys.stderr,
    ))
    monkeypatch.setattr(host, "_windows_operator_directory", lambda: f.operator)
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("read-only status prompted for authorization"))
    if case == "absent":
        f.fake.missing = True
    elif case == "expired":
        f.intent["expires_at_unix"] = _CLOCK
    elif case == "future":
        f.intent["issued_at_unix"] = _CLOCK + 1
    elif case == "mismatched":
        f.intent["site_id"] = "1"
    elif case == "grant-occupied":
        f.fake.grant = b"untrusted-private-content"
    elif case == "grant-replaced":
        f.fake.grant_id = "0" * 32
    elif case == "data-unconfirmed":
        f.fake.preflight_failure = True
    elif case == "data-mismatched":
        def mismatch(*_):
            raise host._PreparationDataMismatch("untrusted-private-content")
        monkeypatch.setattr(host, "_verify_preparation_data", mismatch)
    elif case == "tools-absent":
        f.fake.tools_failure = FileNotFoundError("untrusted-private-tool-path")
    elif case == "tools-tampered":
        f.fake.tools_failure = ValueError("untrusted-private-tool-digest")
    elif case == "selection-unconfirmed":
        def no_selection(*_):
            raise FileNotFoundError("untrusted-private-content")
        monkeypatch.setattr(host, "read_fixed_catalog_selection", no_selection)
    before = f.fake.grant
    assert host.main() == (0 if case == "valid" else 1)
    captured = capsys.readouterr()
    marker = f"NETCONSOLE_V2_QUICK_PING_{expected}"
    if case == "valid":
        assert marker in captured.out and "verification is not authorization" in captured.out
        assert "Verified bundled fping files" in captured.out
        assert "address 14 (PRIMARY 192.0.2.1)" in captured.out
    else:
        assert captured.err.strip() == marker
        assert captured.out == ""
    assert f.fake.grant == before and not f.fake.calls and not f.fake.open_writers
    assert not any(f.fake.grants_opened)
    assert f.fake.open_intents == 0
    assert f.fake.tools_verified == ([True] if case in {"valid", "tools-absent", "tools-tampered"} else [])


def test_status_rechecks_expiry_after_data_preflight(scenario, monkeypatch):
    f = scenario
    original = host._verify_preparation_data
    def expire(*args):
        original(*args)
        f.fake.clock = f.intent["expires_at_unix"]
    monkeypatch.setattr(host, "_verify_preparation_data", expire)
    assert host._read_only_preparation_status(f.operator, verify_data=True) == ("INTENT_EXPIRED", None)
    assert f.fake.calls == [] and f.fake.grants_opened == [False]


def test_status_rechecks_expiry_after_bundled_tool_preflight(scenario, monkeypatch):
    f = scenario
    original = host.verify_bundled_quick_ping_tools
    def expire():
        original()
        f.fake.clock = f.intent["expires_at_unix"]
    monkeypatch.setattr(host, "verify_bundled_quick_ping_tools", expire)
    assert host._read_only_preparation_status(f.operator, verify_data=True) == ("INTENT_EXPIRED", None)
    assert f.fake.calls == [] and f.fake.grants_opened == [False] and f.fake.tools_verified == [True]


def test_inspection_status_never_implies_ready_for_prepare(scenario):
    f = scenario
    status, scope = host._read_only_preparation_status(f.operator, verify_data=False)
    assert status == "INTENT_INSPECTED_DATA_NOT_VERIFIED"
    assert "address 14 (PRIMARY 192.0.2.1)" in scope
    assert f.fake.preflight == [] and f.fake.tools_verified == [] and f.fake.calls == [] and f.fake.grants_opened == [False]


def test_rewind_failure_retains_published_evidence_without_abandon_or_retry(scenario):
    f = scenario
    f.fake.rewind_fails = True
    with pytest.raises(OSError, match="rewind unavailable"):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: True)
    assert f.fake.grant and f.fake.calls == ["admit", "provision", "publish"]
    with pytest.raises(ValueError, match="native size exceeds limit"):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: pytest.fail("retried publication"))



def test_wrong_native_data_stops_before_local_confirmation_or_admission(scenario):
    f = scenario
    f.fake.preflight_failure = True
    with pytest.raises(PermissionError, match="native DATA"):
        host.prepare_fixed_product_quick_ping(f.operator, confirm=lambda _: pytest.fail("wrong native DATA"))
    assert f.fake.calls == [] and f.fake.grant == b"" and len(f.fake.preflight) == 1


@pytest.mark.parametrize("target,role,generation,actual_raw,result", [
    ("192.0.2.1", "PRIMARY", 12, "5" * 32, None),
    (None, "PRIMARY", 12, "5" * 32, "management target"),
    ("192.0.2.9", "PRIMARY", 12, "5" * 32, "management target"),
    ("192.0.2.1", "BACKUP", 12, "5" * 32, "management target"),
    ("192.0.2.1", "PRIMARY", 17, "5" * 32, "management target"),
    ("192.0.2.1", "PRIMARY", 12, "9" * 32, "Raw layer"),
])
def test_existing_data_verification_requires_actual_static_and_raw_pins(
    scenario, monkeypatch, target, role, generation, actual_raw, result,
):
    f = scenario
    def open_static(domain):
        assert domain == "static"
        db = sqlite3.connect(":memory:")
        db.executescript("""
            CREATE TABLE management_addresses(address_id, device_id, role, address);
            CREATE TABLE devices(device_id, retired);
            CREATE TABLE sources(source_id);
            CREATE TABLE source_generations(source_id, generation_id);
            CREATE TABLE source_device_bindings(source_id, generation_id, device_id);
            INSERT INTO devices VALUES (13, 0);
            INSERT INTO sources VALUES (11);
            INSERT INTO source_generations VALUES (11, 12);
            INSERT INTO source_device_bindings VALUES (11, 12, 13);
        """)
        if generation != 12:
            db.execute("INSERT INTO source_generations VALUES (11, ?)", (generation,))
        if target is not None:
            db.execute("INSERT INTO management_addresses VALUES (14, 13, ?, ?)", (role, target))
        db.execute("PRAGMA query_only=ON")
        return db

    site = SimpleNamespace(directory=f.receipt.root / str(_SITE), _open=open_static)
    root = object()
    pins = object()
    approval = host.TrustedQuickPingPreparationApproval(
        host.TrustedQuickPingApproval(
            host.ApprovedV2CollectorReservation(
                host.TrustedV2CatalogEnrollment(
                    f.receipt.root, _SITE, "f" * 64, _VOLUME, "d" * 32, "e" * 64,
                ), "2" * 32,
            ), "3" * 32,
            host.QuickPingAdmission(_SITE, 10, 11, 12, 13, 14, "PRIMARY"),
        ), "1" * 32, "4" * 32, "192.0.2.1",
    )

    @contextmanager
    def read_only_history(reservation, tasks_id, history_id, *, writer, static_file_id):
        assert reservation == approval.scope.reservation
        assert (tasks_id, history_id, static_file_id) == ("3" * 32, "4" * 32, "1" * 32)
        assert writer is False
        yield site, root, pins, object()

    def pin_data_root(held_root, path, held_pins, *, directory):
        assert held_root is root and path == site.directory / "raw" and held_pins is pins and directory is True
        return object(), actual_raw

    monkeypatch.setattr(host, "_held_quick_ping_history", read_only_history)
    monkeypatch.setattr(host, "_require_history_schema", lambda view: None if view is site else pytest.fail("wrong site"))
    monkeypatch.setattr(host, "_pin_raw_object", pin_data_root)
    if result is None:
        _VERIFY_PREPARATION_DATA(approval, "5" * 32)
    else:
        with pytest.raises(PermissionError, match=result):
            _VERIFY_PREPARATION_DATA(approval, "5" * 32)
