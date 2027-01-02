"""The legacy publication entry points cannot write a real split TEST site."""

from contextlib import closing, contextmanager
from dataclasses import replace
import sqlite3

import pytest

from netconsole.repositories import v2_persistent_fit_ap_optical as optical
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from test_v2_typed_fit_ap_target import target  # noqa: F401


@pytest.mark.parametrize("entry", ("direct", "terminal"))
def test_split_version_rejected_before_optical_publication(target, monkeypatch, entry):
    folder, site, request = target
    site = replace(site, domains=("static", "dynamic", "tasks", "history"))
    source = request.target
    rows = ((request.fit_ap_id, request.address_id, "ge1/0/2", request.ac_id,
             source.source_id, source.generation_id, 125, -7.0, 2.0, None, None, "b" * 64),)
    dynamic = folder / "dynamic.sqlite3"
    with closing(sqlite3.connect(dynamic)) as db, db:
        db.execute("""INSERT INTO fit_ap_optical_current
            (fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,evidence)
            VALUES(?,?,'ge1/0/2',?,?,?,?,?,?)""",
            (*rows[0][:2], *rows[0][3:6], 120, -8.5, "a" * 64))
    raw = folder / "raw" / "fit_ap_optical" / "session-12" / "1.raw"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"existing optical evidence")
    paths = (*folder.glob("*.sqlite3"), raw)
    before = {path: path.read_bytes() for path in paths}

    @contextmanager
    def unexpected_guard(_site):
        pytest.fail("legacy publication entered a site transaction guard")
        yield

    def unexpected_prepare(*_args, **_kwargs):
        pytest.fail("legacy publication prepared a terminal write for a split site")

    monkeypatch.setattr(type(site), "transaction_guard", unexpected_guard)
    monkeypatch.setattr(optical, "_prepare_collection_finish", unexpected_prepare)
    if entry == "direct":
        with pytest.raises(ValueError, match="FIT-AP optical Dynamic identity mismatch"):
            optical._publish_verified_fit_ap_optical(site, rows)
    else:
        admission = CollectionAdmission(
            site.site_id, 11, 12, "FIT_AP_OPTICAL", source.source_id, source.generation_id,
            request.fit_ap_id, request.address_id, request.role,
        )
        with pytest.raises(ValueError, match="persistent collection Tasks identity mismatch"):
            optical.commit_terminal_fit_ap_optical(
                site, admission, rows, sequence=1, raw_receipt_sha256="b" * 64,
                raw_file_id="1" * 32, receipt_file_id="2" * 32, completed_at_ns=125,
            )
    assert {path: path.read_bytes() for path in paths} == before
