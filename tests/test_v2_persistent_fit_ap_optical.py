"""Real synthetic Dynamic transactions with emulated native handles."""

from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.core.runtime_mode import RuntimeMode
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


@pytest.fixture
def native_optics(enrolled_fit_ap, monkeypatch):  # noqa: F811 - pytest resolves the imported fixture by name
    site, target, *_ = enrolled_fit_ap
    scope = site.directory / "raw" / "fit_ap_optical" / "session-12"
    scope.mkdir(parents=True)
    raw = scope / "1.raw"
    receipt = scope / "1.receipt"
    dynamic = site.directory / "dynamic.sqlite3"
    capture = fit_ap.FitApOpticalCapture(target.request, 12, 1)
    payload = (
        b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
        b"Current diagnostic parameters:\r\n"
        b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
        b"43       3.31       6.10     -7.55         -6.09\r\n"
    )
    identities = {scope: b"s"*16, raw: b"r"*16, receipt: b"i"*16, dynamic: b"d"*16}
    enrollment = target.reservation.enrollment

    class Driver:
        def open_checked(self, path, _stack, **options):
            assert options["read_control"]
            return path, SimpleNamespace(
                volume=int(enrollment.approved_root_volume_id, 16), file_id=identities.get(path, b"f"*16),
            )

        def snapshot_length(self, path, limit):
            size = path.stat().st_size
            assert size <= limit
            return size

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

    monkeypatch.setattr(optical, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(optical, "_reserve_persistent_v2_collector", fit_ap._reserve_persistent_v2_collector)
    monkeypatch.setattr(optical, "runtime_mode", lambda: RuntimeMode.DESKTOP)

    def prepare(stamp, data=payload):
        body = optical._fit_ap_optical_receipt(capture, target.approved_address, data, stamp)
        raw.write_bytes(data)
        receipt.write_bytes(body)
        return optical.ApprovedFitApOpticalProjection(
            target, capture, identities[dynamic].hex(), identities[scope].hex(),
            identities[raw].hex(), identities[receipt].hex(), sha256(body).hexdigest(),
        )

    return site, prepare, raw


def test_exact_replay_and_stale_observation(native_optics):
    site, prepare, _ = native_optics
    approval = prepare(100)
    assert optical.publish_native_fit_ap_optical(approval) == 1
    assert optical.publish_native_fit_ap_optical(approval) == 1
    stale = prepare(99)
    with pytest.raises(ValueError, match="stale"):
        optical.publish_native_fit_ap_optical(stale)
    with closing(site._open("dynamic")) as db:
        assert db.execute(
            "SELECT observed_at_ns,rx_dbm,tx_dbm,evidence FROM fit_ap_optical_current",
        ).fetchall() == [(100, -7.55, -6.09, approval.receipt_sha256)]


def test_tampered_raw_wrong_file_and_missing_schema_rejected(native_optics):
    site, prepare, raw = native_optics
    approval = prepare(100)
    raw.write_bytes(b"not the confirmed bytes")
    with pytest.raises(ValueError, match="do not match receipt"):
        optical.publish_native_fit_ap_optical(approval)
    approval = prepare(100)
    with pytest.raises(ValueError, match="Dynamic differs"):
        optical.publish_native_fit_ap_optical(replace(approval, dynamic_file_id="e"*32))
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("DROP TABLE fit_ap_optical_current")
    with pytest.raises(ValueError, match="not independently provisioned"):
        optical.publish_native_fit_ap_optical(approval)
    with closing(site._open("dynamic")) as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name='fit_ap_optical_current'",
        ).fetchone()
