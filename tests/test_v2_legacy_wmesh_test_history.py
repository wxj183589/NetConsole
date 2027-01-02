"""Native, independently selected Windows TEST WMESH plan and stopped recovery."""

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from hashlib import sha256

import pytest
from test_v2_legacy_wmesh_conversion import (
    _PARTIAL,
    _UP,
    _UTC_NS,
    _event,
    _index,
    _raw,
    _segment,
)

from netconsole.application.rail_transit import v2_legacy_wmesh_history as history
from netconsole.application.rail_transit import (
    v2_legacy_wmesh_test_history as rehearsal,
)
from netconsole.application.rail_transit.v2_legacy_wmesh_conversion import (
    prepare_legacy_wmesh_conversion,
)
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.repositories.v2_persistent_syslog_facts import (
    read_stopped_copy_unassociated_syslog_facts,
)


@pytest.mark.skipif(os.name != "nt", reason="Windows TEST NTFS holds")
def test_wmesh_test_plan_review_native_recovery_and_cold_read(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    for key in ("NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT", "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_DEV_REAL_DATA"):
        monkeypatch.delenv(key, raising=False)
    # Keep the native exercise inside the pytest-owned run for managed cleanup.
    monkeypatch.setattr(rehearsal, "run_path", lambda base, section, task, run: tmp_path / run)
    source_site = "演练线12"
    index = _index(tmp_path / "v1", source_site)
    file_id = _segment(index, "source", [_raw(site_id=source_site), _raw(_PARTIAL, site_id=source_site)], site_id=source_site)
    _event(index, file_id, 1, site_id=source_site)
    _event(index, file_id, 2, site_id=source_site)
    input_sha = sha256(index.read_bytes()).hexdigest()
    candidates = prepare_legacy_wmesh_conversion(index, site_id=source_site).candidates
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    source = rehearsal.LegacyWmeshTestSite(source_site, 12,
                                          initialize_integer_site(snapshots, 12).export_static_snapshot(), candidates)
    empty = rehearsal.LegacyWmeshTestSite("empty", 13, initialize_integer_site(snapshots, 13).export_static_snapshot(), ())
    sites = (source, empty)
    kwargs = {"source_evidence_sha256": input_sha}
    target = tmp_path / "native-original"
    with monkeypatch.context() as blocked:
        blocked.setenv("NETCONSOLE_RUNTIME_ROOT", str(tmp_path / "unexpected"))
        with pytest.raises(PermissionError, match="isolated Windows TEST"):
            rehearsal.prepare_wmesh_test_history(target.name, sites, **kwargs)
        assert not target.exists()
    planned = rehearsal.prepare_wmesh_test_history(target.name, sites, **kwargs)
    plan = (target / rehearsal._PLAN).read_bytes()
    assert planned == sha256(plan).hexdigest()
    assert len(json.loads(plan)["sites"][0]["segments"]) == 1
    assert b"mr-fixture" not in plan and _UP not in plan
    approved = kwargs | {"approved_plan_sha256": planned}
    other_run = tmp_path / "native-other"
    other_digest = rehearsal.prepare_wmesh_test_history(other_run.name, sites, **kwargs)
    assert other_digest != planned
    with pytest.raises(OSError):
        rehearsal.prepare_wmesh_test_history(target.name, sites, **kwargs)
    with pytest.raises(PermissionError, match="approved digest"):
        rehearsal.publish_wmesh_test_history(other_run.name, sites, **approved)
    with pytest.raises(PermissionError, match="approved plan"):
        rehearsal.publish_wmesh_test_history(target.name, (replace(source, candidates=candidates[:1]), empty), **approved)
    raw_file = rehearsal._run_directory(target / "12", 1) / "1.raw"
    receipt_file = raw_file.with_suffix(".receipt")
    assert raw_file.read_bytes() == receipt_file.read_bytes() == b""
    with rehearsal._hold_root(target.name), pytest.raises(OSError):
        rehearsal.publish_wmesh_test_history(target.name, sites, **approved)
    # The first import loses the SQLite phase after both native Raw flushes.
    def stop_history(*args, **kwargs):
        raise OSError("fixture interrupted before History commit")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(history, "_publish_verified_syslog_facts", stop_history)
        with pytest.raises(OSError, match="fixture interrupted"):
            rehearsal.publish_wmesh_test_history(target.name, sites, **approved)
    with closing(sqlite3.connect(target / "12" / "history.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM syslog_facts").fetchone() == (0,)
    assert raw_file.read_bytes() == _UP + _PARTIAL and receipt_file.stat().st_size
    final = rehearsal.publish_wmesh_test_history(target.name, sites, **approved)
    projection, = final[12]
    assert final[13] == ()
    assert projection.payloads == (_UP, _PARTIAL)
    assert [(row[8], row[-3:]) for row in projection.rows] == [(_UTC_NS, (None, None, "UNMAPPED"))] * 2
    history_path = target / "12" / "history.sqlite3"
    committed = history_path.read_bytes()
    assert rehearsal.publish_wmesh_test_history(target.name, sites, **approved) == final
    assert rehearsal.verify_wmesh_test_history(target.name, sites, **approved) == final
    assert history_path.read_bytes() == committed and sha256(index.read_bytes()).hexdigest() == input_sha
    with rehearsal._hold_root(target.name) as root:
        _, site, _ = rehearsal._lease_and_bind(root, source, next(rehearsal._segments((source,)))[1], root.held)
        kwargs = {"source_ip": "192.0.2.10", "mapping_state": "UNMAPPED",
                  "received_from_ns": _UTC_NS, "received_before_ns": _UTC_NS + 1, "limit": 1}
        page, more = read_stopped_copy_unassociated_syslog_facts(site, **kwargs)
        assert more and page[0][2] == 1
        tail, more = read_stopped_copy_unassociated_syslog_facts(site, **kwargs, after=(_UTC_NS, 1, 1, 1))
        assert not more and tail[0][2] == 2
    foreign = rehearsal._run_directory(other_run / "12", 1) / "1.raw"
    foreign.write_bytes(_UP + _PARTIAL)
    with pytest.raises(ValueError, match="retain evidence"):
        rehearsal.publish_wmesh_test_history(other_run.name, sites,
                                             source_evidence_sha256=input_sha, approved_plan_sha256=other_digest)
    assert foreign.read_bytes() == _UP + _PARTIAL
    assert foreign.with_suffix(".receipt").read_bytes() == b""
