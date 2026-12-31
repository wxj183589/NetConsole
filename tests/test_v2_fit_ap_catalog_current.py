"""Actual split four-store detail reconciliation; native handles remain emulated."""

from contextlib import closing
import sqlite3

import pytest

from netconsole.application.rail_transit.v2_fit_ap_catalog_current import read_fit_ap_detail_current
from test_v2_fit_ap_current_observation import current_site  # noqa: F401


def test_catalog_current_uses_original_subject_and_keeps_catalog_shape(current_site):  # noqa: F811
    folder, site, root, query, _ = current_site
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    result = read_fit_ap_detail_current(site, root, **query)
    assert result["status"] == "observed"
    assert (result["entity_kind"], result["fit_ap_id"], result["ac_id"]) == ("FIT_AP", 1, 1)
    row, = result["observations"]
    assert row.task_id == query["expected_task_id"] and row.session_id == query["expected_session_id"]
    assert row.receipt_sha256 == query["expected_receipt_sha256"] and row.original_line
    assert "address_id" not in result and "device_id" not in result
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("fault", ["stale", "missing_subject", "retired", "raw_changed"])
def test_catalog_current_missing_evidence_is_unknown_without_history_fallback(current_site, fault):  # noqa: F811
    folder, site, root, query, path = current_site
    if fault == "stale":
        query = query | {"expected_task_id": 999}
    elif fault == "raw_changed":
        path.write_bytes(path.read_bytes() + b" ")
    else:
        domain = "static" if fault == "retired" else "history"
        with closing(sqlite3.connect(folder / f"{domain}.sqlite3")) as db, db:
            db.execute("UPDATE fit_ap_devices SET retired=1" if fault == "retired" else "DELETE FROM collection_fit_ap_subjects")
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    result = read_fit_ap_detail_current(site, root, **query)
    assert result["status"] == "unknown" and result["observations"] == ()
    assert {p: p.read_bytes() for p in before} == before


def test_catalog_current_wrong_ac_is_rejected_before_observation_read(current_site):  # noqa: F811
    _, site, root, query, _ = current_site
    with pytest.raises(LookupError):
        read_fit_ap_detail_current(site, root, **(query | {"ac_id": 2}))
