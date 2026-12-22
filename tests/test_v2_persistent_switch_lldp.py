"""Native-handle emulation, real synthetic Dynamic transactions; no network."""

from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
from netconsole.application.rail_transit import v2_persistent_switch_lldp as switch
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import SourceDeviceKey
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401

_HEADER = (
    b"<TEST-SW>display lldp neighbor-information list\r\n"
    b"Local Interface    Neighbor Sysname    Neighbor Interface    Management Address\r\n"
)
_ROW = b"GE1/0/1            NEIGHBOR            GE1/0/2               192.0.2.20\r\n"
_END = b"<TEST-SW>\r\n"


@pytest.fixture
def native_switch(enrolled_fit_ap, monkeypatch):  # noqa: F811 - pytest resolves the imported fixture by name
    site, target, *_ = enrolled_fit_ap
    device = site.register_device("Synthetic SW", kind="switch")
    address = "192.0.2.21"
    address_id = site.register_management_address(device, "PRIMARY", address)
    source = site.register_source("switch source")
    generation = site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source, generation, 13), device)
    request = switch.IntegerTracksideSwitchRequest(site.site_id, source, generation, 13, device, address_id)
    scope = site.directory / "raw" / "switch_lldp" / "session-12"
    scope.mkdir(parents=True)
    raw, receipt = scope / "1.raw", scope / "1.receipt"
    dynamic = site.directory / "dynamic.sqlite3"
    identities = {scope: b"s"*16, raw: b"r"*16, receipt: b"i"*16, dynamic: b"d"*16}
    enrollment = target.reservation.enrollment

    class Driver:
        def open_checked(self, path, _stack, **options):
            assert options["read_control"]
            return path, SimpleNamespace(
                volume=int(enrollment.approved_root_volume_id, 16), file_id=identities.get(path, b"f"*16),
            )

        def snapshot_length(self, path, limit):
            length = path.stat().st_size
            if length > limit:
                raise ValueError("native snapshot exceeds bound")
            return length

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

        def snapshot_chunks(self, path, size):
            yield self.read_snapshot(path, min(size, 512))

    @contextmanager
    def pin(root):
        assert root == enrollment.root
        yield SimpleNamespace(
            api=Driver(), acl=SimpleNamespace(check=lambda *_args, **_kwargs: None),
            file_id=enrollment.approved_root_file_id, volume_id=enrollment.approved_root_volume_id,
        )

    monkeypatch.setattr(switch, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(switch, "_reserve_persistent_v2_collector", fit_ap._reserve_persistent_v2_collector)
    monkeypatch.setattr(switch, "runtime_mode", lambda: RuntimeMode.DESKTOP)

    def prepare(stamp, payload=_HEADER + _ROW + _END):
        body = switch._switch_lldp_receipt(request, address, 12, payload, stamp)
        raw.write_bytes(payload)
        receipt.write_bytes(body)
        return switch.ApprovedSwitchLldpProjection(
            target.reservation, request, address, 12, identities[dynamic].hex(), identities[scope].hex(),
            identities[raw].hex(), identities[receipt].hex(), sha256(body).hexdigest(),
        )

    return site, prepare, raw


def test_native_switch_current_replay_zero_replaces_and_failed_or_stale_do_not(native_switch):
    site, prepare, _ = native_switch
    approved = prepare(100)
    assert switch.publish_native_switch_lldp(approved) == 1
    assert switch.publish_native_switch_lldp(approved) == 1
    with closing(site._open("dynamic")) as db:
        [(neighbors,)] = db.execute("SELECT neighbors_json FROM switch_lldp_current").fetchall()
    assert "NEIGHBOR" in neighbors and "neighbor_device_id" not in neighbors
    zero = prepare(101, _HEADER + _END)
    assert switch.publish_native_switch_lldp(zero) == 0
    assert switch.publish_native_switch_lldp(zero) == 0
    with pytest.raises(ValueError, match="matching prompt"):
        switch.publish_native_switch_lldp(prepare(102, _HEADER))
    with pytest.raises(ValueError, match="stale"):
        switch.publish_native_switch_lldp(prepare(100))
    with closing(site._open("dynamic")) as db:
        [(stamp, digest, neighbors)] = db.execute(
            "SELECT observed_at_ns,evidence,neighbors_json FROM switch_lldp_current",
        ).fetchall()
    assert (stamp, digest, neighbors) == (101, zero.receipt_sha256, "[]")
    assert switch.publish_native_switch_lldp(prepare(103)) == 1
    with closing(site._open("dynamic")) as db:
        [(stamp, neighbors)] = db.execute("SELECT observed_at_ns,neighbors_json FROM switch_lldp_current").fetchall()
    assert stamp == 103 and "NEIGHBOR" in neighbors


def test_native_switch_checks_exact_raw_file_and_current_source(native_switch):
    site, prepare, raw = native_switch
    approved = prepare(100)
    raw.write_bytes(b"changed")
    with pytest.raises(ValueError, match="do not match receipt"):
        switch.publish_native_switch_lldp(approved)
    approved = prepare(100)
    with pytest.raises(ValueError, match="Dynamic differs"):
        switch.publish_native_switch_lldp(replace(approved, dynamic_file_id="e"*32))
    site.enroll_source_generation(approved.request.source_id)
    with pytest.raises(PermissionError, match="current target"):
        switch.publish_native_switch_lldp(approved)
