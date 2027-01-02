"""TEST-only executable contract, NOT Product Writer/schema integration."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import sqlite3

import pytest

from fit_primary_writer_fixture import FitPrimaryWriter
from netconsole.core.runtime_mode import RuntimeMode

AP = 9_007_199_254_740_993


@pytest.fixture
def writer(tmp_path):
    return FitPrimaryWriter(tmp_path / "fit-contract.sqlite", mode=RuntimeMode.TEST)


def enrolled(writer):
    for site in (1, 2):
        writer.add_fit_ap(site, AP)
        for ac in (10, 20, 30):
            writer.add_ac(site, ac)
            writer.register(site, AP, ac)
    writer.switch(1, AP, 10, expected=None, at=100, source=70)
    return writer


def test_multiple_registrations_but_one_entity_primary(writer):
    enrolled(writer)
    assert writer.registrations(1, AP) == [10, 20, 30]
    assert writer.primary(1, AP) == 10
    assert writer.primary(2, AP) is None
    with pytest.raises(sqlite3.IntegrityError):
        writer.register(1, AP, 999)
    with pytest.raises(sqlite3.IntegrityError):
        writer.register(1, AP + 1, 10)
    assert writer.primary(1, AP) == 10


def test_atomic_switch_failure_retains_primary_and_current(writer):
    enrolled(writer)
    assert writer.observe(1, AP, 10, source=70, observed=110, expires=300, now=120, raw=b"old")
    with pytest.raises(RuntimeError, match="injected"):
        writer.switch(1, AP, 20, expected=10, at=130, source=80, fail=True)
    assert writer.primary(1, AP) == 10
    assert writer.current(1, AP, now=140)["raw"] == b"old"
    assert len(writer.audit()) == 1


def test_concurrent_switch_has_one_cas_winner(writer):
    enrolled(writer)
    barrier = Barrier(2)
    def switch(ac):
        contender = FitPrimaryWriter(writer.path, mode=RuntimeMode.TEST)
        barrier.wait(timeout=5)
        return contender.switch(1, AP, ac, expected=10, at=130, source=80)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(switch, (20, 30)))
    assert sorted(results) == [False, True]
    assert writer.primary(1, AP) in (20, 30)
    assert len(writer.audit()) == 2


def test_non_primary_and_wrong_source_keep_raw_not_primary_current(writer):
    enrolled(writer)
    assert writer.observe(1, AP, 10, source=70, observed=110, expires=300, now=120, raw=b"valid")
    assert not writer.observe(1, AP, 20, source=80, observed=130, expires=300, now=140, raw=b"secondary")
    assert not writer.observe(1, AP, 10, source=71, observed=130, expires=300, now=140, raw=b"wrong-source")
    assert writer.current(1, AP, now=150)["raw"] == b"valid"
    assert [row[0] for row in writer.evidence()] == [b"valid", b"secondary", b"wrong-source"]


def test_aba_requires_fresh_observation_not_old_primary_cache(writer):
    enrolled(writer)
    assert writer.observe(1, AP, 10, source=70, observed=110, expires=900, now=120, raw=b"old-A")
    writer.switch(1, AP, 20, expected=10, at=200, source=80)
    writer.switch(1, AP, 10, expected=20, at=300, source=70)
    cold = FitPrimaryWriter(writer.path, mode=RuntimeMode.TEST)
    assert cold.current(1, AP, now=310) is None
    assert not cold.observe(1, AP, 10, source=70, observed=110, expires=900, now=310, raw=b"late-A")
    assert cold.current(1, AP, now=310) is None
    assert cold.observe(1, AP, 10, source=70, observed=320, expires=900, now=330, raw=b"fresh-A")
    assert cold.current(1, AP, now=340)["raw"] == b"fresh-A"
    assert len(cold.evidence()) == 3


@pytest.mark.parametrize("status,observed,expires", [
    ("FAILED", 130, 300), ("CANCELLED", 130, 300), ("UNKNOWN", 130, 300),
    ("OBSERVED", 130, 135), ("OBSERVED", 105, 300), ("OBSERVED", 150, 300),
])
def test_invalid_observation_retains_valid_current_and_raw(writer, status, observed, expires):
    enrolled(writer)
    writer.observe(1, AP, 10, source=70, observed=110, expires=300, now=120, raw=b"valid")
    assert not writer.observe(1, AP, 10, source=70, observed=observed, expires=expires,
                              now=140, raw=b"invalid", status=status)
    assert writer.current(1, AP, now=140)["raw"] == b"valid"
    assert writer.evidence()[-1] == (b"invalid", status, 0)
    assert writer.current(1, AP, now=300) is None


def test_exact_ids_site_isolation_and_no_primary(writer):
    enrolled(writer)
    writer.switch(2, AP, 20, expected=None, at=100, source=80)
    assert writer.primary(1, AP) == 10
    assert writer.primary(2, AP) == 20
    writer.switch(1, AP, None, expected=10, at=200, source=None)
    assert writer.primary(1, AP) is None
    assert writer.current(1, AP, now=210) is None
    assert writer.primary(2, AP) == 20
    for bad in (True, "10", 0, -1, 1.0):
        with pytest.raises(ValueError):
            writer.add_ac(1, bad)


def test_constraint_and_failed_target_leave_existing_primary_unchanged(writer):
    enrolled(writer)
    with writer.db() as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO primary_relation VALUES (?,?,?,?,?)", (1, AP, 20, 120, 80))
    with pytest.raises(sqlite3.IntegrityError):
        writer.switch(1, AP, 999, expected=10, at=130, source=80)
    assert writer.primary(1, AP) == 10
    assert len(writer.audit()) == 1


def test_current_read_rechecks_primary_even_if_stale_row_remains(writer):
    enrolled(writer)
    writer.observe(1, AP, 10, source=70, observed=110, expires=300, now=120, raw=b"valid")
    # Simulate a stale projection, not a supported writer call.
    with writer.db() as db:
        db.execute("UPDATE primary_relation SET ac=20,source=80,since=130 WHERE site=1 AND ap=?", (AP,))
    assert writer.current(1, AP, now=140) is None
    assert writer.evidence() == [(b"valid", "OBSERVED", 1)]


def test_no_primary_and_cutover_boundary_keep_raw_without_publication(writer):
    enrolled(writer)
    writer.switch(1, AP, None, expected=10, at=200, source=None)
    assert not writer.observe(1, AP, 10, source=70, observed=210, expires=900, now=220, raw=b"unowned")
    writer.switch(1, AP, 20, expected=None, at=300, source=80)
    assert not writer.observe(1, AP, 20, source=80, observed=300, expires=900, now=310, raw=b"boundary")
    assert writer.current(1, AP, now=310) is None
    assert len(writer.evidence()) == 2


def test_runtime_guard_rejects_production_path_before_open(tmp_path):
    path = tmp_path / "forbidden.sqlite"
    with pytest.raises(ValueError, match="TEST"):
        FitPrimaryWriter(path, mode=RuntimeMode.DESKTOP)
    assert not path.exists()
