"""Synthetic Static qualification, not Windows-native or device acceptance."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, _ReadOnlySite


@pytest.mark.parametrize(("entrypoint", "additional_legacy"), [
    ("netconsole.backend.v2_persistent_product_child", ()),
    ("netconsole.application.rail_transit.v2_persistent_fit_ap", ("netconsole.services.netmiko_connection",)),
    ("netconsole.application.rail_transit.v2_integer_trackside_switch", ("netconsole.services.netmiko_connection",)),
], ids=["product-child", "fit-ap", "trackside-switch"])
def test_v2_trackside_entrypoints_avoid_legacy_adapter(entrypoint, additional_legacy):
    src = Path(__file__).resolve().parents[1] / "src"
    check = """
from importlib import import_module
from importlib.abc import MetaPathFinder
import sys

sys.path.insert(0, sys.argv[1])
legacy = {
    'netconsole.adapters.trackside_switch',
    'netconsole.core.database',
    'netconsole.repositories.device_repository',
}.union(sys.argv[3:])

class LegacyTracksideDenied(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in legacy:
            raise AssertionError(f'{sys.argv[2]} loaded {fullname}')

assert not legacy.intersection(sys.modules)
sys.meta_path.insert(0, LegacyTracksideDenied())
import_module(sys.argv[2])
assert not legacy.intersection(sys.modules)
"""
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", check, str(src), entrypoint, *additional_legacy],
        capture_output=True, text=True, timeout=20,
    )
    assert child.returncode == 0, child.stdout + child.stderr


@pytest.fixture
def enrolled_fit_ap(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "fit-ap-admission" / "isolated"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)

    site = foundation.initialize_integer_site(run, 8)
    ac, other_ac = [site.register_device("same name AC", kind="ac") for _ in range(2)]
    ap, other_ap = [site.register_device("same name AP", kind="fit_ap") for _ in range(2)]
    site.enroll_fit_ap(ap, ac)
    site.enroll_fit_ap(other_ap, other_ac)
    address = site.register_management_address(ap, "PRIMARY", "192.0.2.12")
    backup = site.register_management_address(ap, "BACKUP", "192.0.2.12")
    other_address = site.register_management_address(other_ap, "PRIMARY", "192.0.2.12")
    source_id = site.register_source("collector")
    generation = site.enroll_source_generation(source_id)
    keys = [SourceDeviceKey(source_id, generation, local_id) for local_id in (10, 20, 30, 40)]
    for key, device in zip(keys, (ac, other_ac, ap, other_ap), strict=True):
        site.bind_source_device(key, device)

    request = fit_ap.IntegerFitApRequest(8, keys[0], keys[2], ac, ap, address, "PRIMARY")
    reservation = ApprovedV2CollectorReservation(TrustedV2CatalogEnrollment(
        run, 8, "a" * 64, "a" * 16, "b" * 32, "c" * 64,
    ), "d" * 32)
    approval = fit_ap.TrustedFitApTargetApproval(reservation, request, "192.0.2.12")
    events = []

    @contextmanager
    def hold(actual):
        assert actual is reservation
        view = _ReadOnlySite(site.directory, site.site_id, Event())
        events.append("acquired")
        try:
            yield view
        finally:
            view.closed.set()
            events.append("released")

    monkeypatch.setattr(fit_ap, "_reserve_persistent_v2_collector", hold)
    monkeypatch.setattr(fit_ap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    return site, approval, events, keys, other_ac, backup, other_address


def test_protected_target_is_held_and_leaves_static_unchanged(enrolled_fit_ap):
    site, approval, events, *_ = enrolled_fit_ap
    path = site.directory / "static.sqlite3"
    before = path.read_bytes()
    with fit_ap.hold_persistent_fit_ap_target(approval) as target:
        assert target is approval.request
        assert events == ["acquired"]
    assert events == ["acquired", "released"]
    assert path.read_bytes() == before


def test_legacy_fit_ap_target_refuses_split_static(tmp_path):
    request = fit_ap.IntegerFitApRequest(8, SourceDeviceKey(1, 1, 10), SourceDeviceKey(1, 1, 20), 1, 2, 1, "PRIMARY")
    split = foundation.initialize_fit_ap_split_test_site(tmp_path, request.site_id)
    view = _ReadOnlySite(split, request.site_id, Event(), site_schema=foundation.FIT_AP_SPLIT_SITE_VERSION)
    static = split / "static.sqlite3"
    before = static.read_bytes()
    with pytest.raises(PermissionError, match="independent FIT-AP target binding"):
        fit_ap._read_current_fit_ap_address(view, request)
    assert static.read_bytes() == before


@pytest.mark.parametrize("case", [
    "wrong_parent", "wrong_binding", "wrong_controller_binding", "wrong_role", "wrong_shared_ip", "wrong_address",
])
def test_rejects_cross_scope_even_with_matching_names_and_addresses(enrolled_fit_ap, case):
    _, approval, events, keys, other_ac, backup, other_address = enrolled_fit_ap
    replacements = {
        "wrong_parent": dict(ac_id=other_ac, controller=keys[1]),
        "wrong_binding": dict(target=keys[3]),
        "wrong_controller_binding": dict(controller=keys[1]),
        "wrong_role": dict(address_id=backup),
        "wrong_shared_ip": dict(address_id=other_address),
    }
    if case in replacements:
        invalid = replace(approval, request=replace(approval.request, **replacements[case]))
    else:
        invalid = replace(approval, approved_address="192.0.2.13")
    with pytest.raises(PermissionError, match="not current"), fit_ap.hold_persistent_fit_ap_target(invalid):
        pytest.fail("not admitted")
    assert events == ["acquired", "released"]


@pytest.mark.parametrize("retired", ["ac", "ap"])
def test_retired_pair_member_cannot_be_admitted(enrolled_fit_ap, retired):
    site, approval, *_ = enrolled_fit_ap
    chosen = approval.request.ac_id if retired == "ac" else approval.request.fit_ap_id
    site.retire_device(chosen)
    with pytest.raises(PermissionError, match="not current"), fit_ap.hold_persistent_fit_ap_target(approval):
        pytest.fail("not admitted")


def test_stale_generation_and_cross_site_denied(enrolled_fit_ap):
    site, approval, *_ = enrolled_fit_ap
    site.enroll_source_generation(approval.request.target.source_id)
    with pytest.raises(PermissionError, match="not current"), fit_ap.hold_persistent_fit_ap_target(approval):
        pytest.fail("not admitted")
    with pytest.raises(ValueError, match="selected site"):
        replace(approval, request=replace(approval.request, site_id=9))


def test_non_desktop_never_acquires_guard(enrolled_fit_ap, monkeypatch):
    _, approval, events, *_ = enrolled_fit_ap
    monkeypatch.setattr(fit_ap, "runtime_mode", lambda: RuntimeMode.TEST)
    with pytest.raises(PermissionError, match="Desktop"), fit_ap.hold_persistent_fit_ap_target(approval):
        pytest.fail("not admitted")
    assert not events


def test_caller_failure_releases_guard(enrolled_fit_ap):
    _, approval, events, *_ = enrolled_fit_ap
    with pytest.raises(RuntimeError, match="caller failed"), fit_ap.hold_persistent_fit_ap_target(approval):
        raise RuntimeError("caller failed")
    assert events == ["acquired", "released"]


@pytest.mark.parametrize("case", ["valid", "wrong_scope", "bad_readback", "unparsed", "cancel", "drain", "pressure", "defer", "wrong_session"])
def test_desktop_optical_projects_only_verified_scoped_raw(enrolled_fit_ap, case):
    from hashlib import sha256

    _, approval, events, *_ = enrolled_fit_ap
    trace = []
    stop = Event()
    if case == "cancel":
        stop.set()
    limit = ResourceBudget()

    def sample():
        if case == "pressure":
            return ResourceSample(limit.disk_reserve_bytes)
        if case == "defer":
            return ResourceSample(limit.disk_soft_bytes)
        return ResourceSample(limit.disk_soft_bytes + 1)

    raw = (
        b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
        b"Current diagnostic parameters:\r\n"
        b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
        b"43       3.31       6.10     -7.55         -6.09\r\n"
    ) if case != "unparsed" else b"Command rejected"

    class Session:
        host = "192.0.2.99" if case == "wrong_session" else approval.approved_address

        def send_command_timing(self, command, **options):
            assert command == "display transceiver diagnosis interface"
            assert options == {
                "read_timeout": 12, "last_read": 2, "strip_prompt": False, "strip_command": False,
            }
            assert events == ["acquired"]
            trace.append("collect")
            if case == "drain":
                stop.set()
            return raw.decode("utf-8")

    collect = fit_ap.ApprovedH3cFitApOpticalCollector(approval, Session())

    def persist(capture, payload):
        assert capture.target == approval.request and capture.session_id == 12
        trace.append("raw")
        if case == "wrong_scope":
            capture = replace(capture, sequence=2)
        return fit_ap.FitApOpticalRawReceipt(capture, sha256(payload).hexdigest(), len(payload))

    def read_verified(receipt):
        assert receipt.capture.sequence == 1
        assert events == ["acquired"]
        trace.append("read")
        return raw if case != "bad_readback" else b"wrong"

    def publish(receipt, rows):
        assert events == ["acquired"]
        assert receipt.capture.target == approval.request and len(rows) == 1
        trace.append("facts")

    port = fit_ap.TrustedFitApOpticalPort(approval, 12, collect, persist, read_verified, publish)
    def run():
        return fit_ap.run_persistent_fit_ap_optical(port, sequence=1, budget=limit, sample=sample, stop=stop)

    if case == "cancel":
        with pytest.raises(InterruptedError):
            run()
        assert not events and not trace
        return
    if case == "valid":
        assert run() == 1
        assert trace == ["collect", "raw", "read", "facts"]
    elif case in {"drain", "defer"}:
        with pytest.raises(fit_ap.FitApOpticalDeferred) as deferred:
            run()
        assert deferred.value.receipt.capture.target == approval.request
        assert trace == ["collect", "raw", "read"]
    elif case == "wrong_session":
        with pytest.raises(PermissionError, match="endpoint"):
            run()
        assert not trace
    elif case == "pressure":
        with pytest.raises(RuntimeError, match="budget"):
            run()
        assert not trace
    else:
        with pytest.raises(ValueError):
            run()
        assert trace == (["collect", "raw"] if case == "wrong_scope" else ["collect", "raw", "read"])
    assert events == ["acquired", "released"]
