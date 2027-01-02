"""Executable split publication boundary, not a substitute Facts writer.

The shared fixture uses real TEST SQLite/Raw and doubles for native pins and
operation consumption. Its seal binds coordinates; it does not admit a task.
"""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from netconsole.application.rail_transit.v2_persistent_fit_ap import _fit_ap_optical_rows
from netconsole.backend import v2_product_fit_ap_optical_binding as binding
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_persistent_fit_ap_optical import (
    commit_terminal_fit_ap_optical, read_fit_ap_optical_current,
)
from netconsole.repositories.v2_typed_fit_ap_target import read_typed_fit_ap_target
from test_v2_product_fit_ap_optical_binding import pair  # noqa: F401
from test_v2_typed_fit_ap_target import target  # noqa: F401


@pytest.fixture
def split_store(pair):  # noqa: F811
    site = replace(pair.site, domains=("static", "tasks", "history", "dynamic"))
    request = pair.operation.target
    source = request.target
    # Seed only a prior fixture value in the existing split Dynamic table.
    # Do not insert a legacy devices/fit_ap_ac relation for the independent AP.
    with closing(sqlite3.connect(site.directory / "dynamic.sqlite3")) as db, db:
        db.execute("""INSERT INTO fit_ap_optical_current
            (fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,evidence)
            VALUES(?,?,'ge1/0/2',?,?,?,?,?,?)""",
            (request.fit_ap_id, request.address_id, request.ac_id, source.source_id,
             source.generation_id, 120, -8.5, "ab" * 32))
    paths = tuple(site.directory / f"{domain}.sqlite3" for domain in site.domains) + (pair.raw, pair.receipt)
    return site, {path: path.read_bytes() for path in paths}


def test_verified_split_raw_reaches_transaction_version_gate(pair, split_store):
    site, before = split_store
    operation, capture = pair.operation, pair.proof
    request = operation.target
    source = request.target
    assert read_typed_fit_ap_target(site, request) == operation.address
    assert pair.verify() == ((1, "ge1/0/2"),)
    parsed, = _fit_ap_optical_rows(pair.raw.read_bytes())
    # Reuse the existing terminal API only to exercise its actual split DB
    # rejection. A TEST admission descriptor is not a persisted split task.
    admission = CollectionAdmission(site.site_id, capture.task_id, capture.session_id, "FIT_AP_OPTICAL",
                                    source.source_id, source.generation_id, request.ac_id,
                                    request.address_id, request.role)
    row = (request.fit_ap_id, request.address_id, parsed["optical_interface_normalized"], request.ac_id,
           source.source_id, source.generation_id, capture.observed_at_ns, float(parsed["rx_power"]),
           float(parsed["tx_power"]), parsed.get("module_status"), parsed.get("optical_status"),
           capture.receipt_sha256)
    with pytest.raises(ValueError, match="persistent collection Tasks identity mismatch"):
        commit_terminal_fit_ap_optical(
            site, admission, (row,), sequence=capture.sequence, raw_receipt_sha256=capture.receipt_sha256,
            raw_file_id=operation.raw_file_id, receipt_file_id=operation.receipt_file_id,
            completed_at_ns=capture.observed_at_ns,
        )
    assert {path: path.read_bytes() for path in before} == before
    # The in-memory fixture claim is already consumed although publication
    # failed. This is not durable replay or proof of an atomic claim/write.
    with pytest.raises(PermissionError, match="already claimed"):
        pair.verify()
    assert {path: path.read_bytes() for path in before} == before


@pytest.mark.parametrize(("changes", "expired", "message"), [
    ({"task_id": 30}, False, "sealed task receipt"),
    ({"session_id": 18}, False, "approved target or slot"),
    ({"sequence": 24}, False, "approved target or slot"),
    ({}, True, "outside its window"),
])
def test_inexact_or_expired_split_receipt_leaves_current_and_raw_unchanged(
    pair, split_store, monkeypatch, changes, expired, message,
):
    _, before = split_store
    if expired:
        monkeypatch.setattr(binding, "time_ns", lambda: pair.operation.expires_ns)
    with pytest.raises(PermissionError, match=message):
        pair.verify(capture=replace(pair.proof, **changes))
    assert not pair.claims
    assert {path: path.read_bytes() for path in before} == before


def test_current_consumer_does_not_resolve_independent_split_identity(pair, split_store):
    site, before = split_store
    request = pair.operation.target
    assert read_typed_fit_ap_target(site, request) == pair.operation.address
    # Characterize the exact current break, not an intended public error.
    with pytest.raises(sqlite3.OperationalError, match="no such table: fit_ap_ac"):
        read_fit_ap_optical_current(site, fit_ap_id=request.fit_ap_id, address_id=request.address_id, after="", limit=1)
    assert {path: path.read_bytes() for path in before} == before
