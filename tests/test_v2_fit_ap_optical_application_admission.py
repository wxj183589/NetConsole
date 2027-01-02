"""A split read-only view or ended legacy lease cannot publish native optical Facts."""

from contextlib import closing, contextmanager
from dataclasses import replace
import sqlite3

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_typed_fit_ap_target import read_typed_fit_ap_target
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_persistent_fit_ap_optical import native_optics  # noqa: F401
from test_v2_typed_fit_ap_target import target  # noqa: F401


def _unexpected_io(*_args, **_kwargs):
    pytest.fail("rejected optical request reached native I/O")


@pytest.mark.parametrize("entry", ("capture", "publication"))
def test_split_read_scope_cannot_reach_legacy_optical_io(target, monkeypatch, entry):
    from threading import Event

    folder, site, typed = target
    address = read_typed_fit_ap_target(site, typed)
    assert address == "192.0.2.11"
    enrollment = TrustedV2CatalogEnrollment(folder.parent, site.site_id, "a" * 64,
                                            "a" * 16, "b" * 32, "c" * 64, site_schema=site.site_schema)
    reservation = fit_ap.ApprovedV2CollectorReservation(enrollment, "d" * 32)
    # The exact typed IDs collide across entity kinds; the legacy request can
    # represent only distinct IDs and is not admissible for this enrollment.
    legacy = fit_ap.IntegerFitApRequest(site.site_id, typed.controller, SourceDeviceKey(1, 1, 2),
                                       typed.ac_id, 2, typed.address_id, typed.role)
    approval = fit_ap.TrustedFitApTargetApproval(reservation, legacy, address)
    capture = fit_ap.FitApOpticalCapture(legacy, 12, 1)
    pins = tuple(digit * 32 for digit in "12345")
    raw = folder / "raw" / "fit_ap_optical" / "session-12" / "1.raw"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"retained raw")
    receipt = raw.with_suffix(".receipt")
    receipt.write_bytes(b"retained receipt")
    with closing(sqlite3.connect(folder / "dynamic.sqlite3")) as db, db:
        db.execute("""INSERT INTO fit_ap_optical_current
            (fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,evidence)
            VALUES(1,1,'ge1/0/2',1,1,1,120,-8.5,?)""", ("c" * 64,))
    paths = (*folder.glob("*.sqlite3"), raw, receipt)
    before = {path: path.read_bytes() for path in paths}
    monkeypatch.setattr(optical, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(optical, "_reserve_persistent_v2_collector", _unexpected_io)
    monkeypatch.setattr(optical, "pin_persistent_windows_root", _unexpected_io)
    with pytest.raises(PermissionError, match="exact typed target and independent write admission"):
        if entry == "capture":
            slot = optical.ApprovedFitApOpticalSlot(approval, capture, *pins)
            collector = fit_ap.ApprovedH3cFitApOpticalCollector(approval, _NoDevice())
            optical.capture_native_fit_ap_optical(slot, collect=collector, budget=ResourceBudget(),
                                                  sample=_unexpected_io, stop=Event())
        else:
            witness = optical.ApprovedFitApOpticalProjection(approval, capture, *pins, "e" * 64)
            optical.publish_native_fit_ap_optical(witness)
    assert {path: path.read_bytes() for path in paths} == before


class _NoDevice:
    send_command_timing = staticmethod(_unexpected_io)


def test_ended_legacy_scope_rejects_before_publication_io(native_optics, monkeypatch):
    site, prepare, raw = native_optics
    witness = prepare(120)
    reservation = optical._reserve_persistent_v2_collector

    @contextmanager
    def ended(*args, **kwargs):
        with reservation(*args, **kwargs) as view:
            view.closed.set()
            yield replace(view)

    paths = (*site.directory.glob("*.sqlite3"), raw, raw.with_suffix(".receipt"))
    before = {path: path.read_bytes() for path in paths}
    monkeypatch.setattr(optical, "_reserve_persistent_v2_collector", ended)
    monkeypatch.setattr(optical, "pin_persistent_windows_root", _unexpected_io)
    with pytest.raises(PermissionError, match="active legacy enrollment"):
        optical.publish_native_fit_ap_optical(witness)
    assert {path: path.read_bytes() for path in paths} == before
