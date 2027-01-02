"""Four-store rejection proof, NOT a successful independent FIT-AP writer.

No Host approval or native writable grant is fabricated. The current split
implementation can retain Raw but has no atomic typed Facts/Current publisher.
"""
from contextlib import closing
from dataclasses import replace
import sqlite3
from threading import Event

import pytest

from netconsole.application.rail_transit.v2_persistent_fit_ap import _fit_ap_optical_rows
from netconsole.backend.v2_product_fit_ap_optical_tasks import _allocate_split_optical_task
from netconsole.repositories import v2_persistent_fit_ap_optical as optical
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from test_v2_typed_fit_ap_target import target  # noqa: F401


def _snapshot(folder):
    return {name: (folder / f"{name}.sqlite3").read_bytes()
            for name in ("static", "dynamic", "tasks", "history")}


@pytest.mark.parametrize("entry", ("unapproved", "direct", "terminal"))
def test_rejected_publication_retains_four_stores_and_raw_on_cold_retry(target, entry):  # noqa: F811
    folder, site, request = target
    site = replace(site, domains=("static", "dynamic", "tasks", "history"))
    raw = folder / "raw" / "fit_ap_optical" / "retained.raw"
    raw.parent.mkdir(parents=True)
    payload = (b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
               b"  Current diagnostic parameters:\r\n"
               b"    RX power: -7.55 dBm, TX power: -6.09 dBm\r\n")
    raw.write_bytes(payload)
    facts = _fit_ap_optical_rows(payload)
    assert len(facts) == 1
    row = (request.fit_ap_id, request.address_id, "ge1/0/2", request.ac_id,
           request.target.source_id, request.target.generation_id, 125,
           -7.55, -6.09, None, None, "b" * 64)
    with closing(sqlite3.connect(folder / "dynamic.sqlite3")) as db, db:
        db.execute("INSERT INTO fit_ap_optical_current "
                   "(fit_ap_id,address_id,interface,ac_id,source_id,generation_id,"
                   "observed_at_ns,rx_dbm,evidence) VALUES(?,?,?,?,?,?,?,?,?)",
                   (*row[:6], 120, -8.5, "a" * 64))
    before = _snapshot(folder)
    admission = CollectionAdmission(site.site_id, 11, 12, "FIT_AP_OPTICAL",
                                    row[4], row[5], request.fit_ap_id, request.address_id, request.role)
    for _ in range(2):
        if entry == "unapproved":
            with pytest.raises(PermissionError, match="lacks verified approval"):
                _allocate_split_optical_task(site, request, authorize=None)
        elif entry == "direct":
            with pytest.raises(ValueError, match="Dynamic identity mismatch"):
                optical._publish_verified_fit_ap_optical(site, (row,))
        else:
            with pytest.raises(ValueError, match="Tasks identity mismatch"):
                optical.commit_terminal_fit_ap_optical(
                    site, admission, (row,), sequence=1, raw_receipt_sha256="b" * 64,
                    raw_file_id="1" * 32, receipt_file_id="2" * 32, completed_at_ns=125,
                )
        assert _snapshot(folder) == before
        assert raw.read_bytes() == payload
        # Fresh SQLite connections, not an in-process publication cache.
        with closing(sqlite3.connect(folder / "dynamic.sqlite3")) as db:
            assert db.execute("SELECT observed_at_ns,rx_dbm,evidence FROM fit_ap_optical_current").fetchall() == [
                (120, -8.5, "a" * 64),
            ]
        with closing(sqlite3.connect(folder / "tasks.sqlite3")) as db:
            assert db.execute("SELECT * FROM tasks").fetchall() == []
        site.closed.set()
        site = replace(site, closed=Event())
