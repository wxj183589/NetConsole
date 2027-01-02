from __future__ import annotations

import gzip
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from hashlib import sha256

import pytest

from netconsole.repositories.mesh_catalog_schema import migrate_mesh_catalog
from netconsole.storage.quiescent_sqlite import QuiescentSqliteError
from scripts.storage import reconcile_v1_mr_raw as mr_raw


@pytest.fixture
def catalog(tmp_path):
    path = tmp_path / "sites" / "selected" / "files" / "rail_transit" / "mr_raw_mesh" / "catalog.sqlite"
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as db, db:
        migrate_mesh_catalog(db, now="synthetic")
        db.execute("""INSERT INTO mr_profiles
                    (mr_id, display_name, safe_folder_name, relative_folder_path, created_at, updated_at)
                    VALUES ('test-mr', 'sample', 'test-mr', 'ignored/other/site', 'synthetic', 'synthetic')""")
    return path


def _index(db, key, filename, raw=None, content=None, *, parsed="indexed"):
    db.execute("""INSERT INTO mesh_session_index
               (session_id,mr_id,source_file_id,mr_name,source_type,original_filename,parsed_status,
                first_sample_time,last_sample_time,updated_at)
               VALUES (?, 'test-mr', ?, 'sample', 'manual_upload', 'alternative.log', ?,
                       '2020-01-01 01:01:00','2020-01-01 01:02:00','synthetic')""", (f"id-{key}", key, parsed))
    if filename is not None:
        db.execute("""INSERT INTO mesh_source_fingerprints
                   (mr_id,source_file_id,stored_filename,raw_sha256,content_sha256,updated_at)
                   VALUES ('test-mr', ?, ?, ?, ?, 'synthetic')""", (key, filename, raw or "", content or ""))


def _run(catalog):
    return mr_raw.reconcile_v1_mr_raw(catalog, source_site="selected")


def test_reconcile_keeps_evidence_separate_and_never_touches_legacy_files(catalog):
    raw_dir = catalog.parent / "test-mr" / "raw"
    raw_dir.mkdir(parents=True)
    text = b"[1] 2026/12/21 10:00:00.101 (2)\r\n[1] 2026/12/21 10:00:05 (2)\n"
    gzip_bytes = gzip.compress(b"\xef\xbb\xbf" + text, mtime=1)
    files = {"archive.log.gz": gzip_bytes, "duplicate.log": text, "unknown.log": b"no embedded clock\n",
             "broken.log.gz": b"invalid gzip", "alternative.log": b"must never select this file"}
    for name, data in files.items():
        (raw_dir / name).write_bytes(data)
    with closing(sqlite3.connect(catalog)) as db, db:
        _index(db, 1, "archive.log.gz", sha256(gzip_bytes).hexdigest(), sha256(text).hexdigest(), parsed="unreadable")
        _index(db, 2, "duplicate.log", "0" * 64, "1" * 64)
        _index(db, 3, "missing.log", "0" * 64, "1" * 64)
        _index(db, 4, "unknown.log", sha256(files["unknown.log"]).hexdigest(), sha256(files["unknown.log"]).hexdigest())
        _index(db, 5, "broken.log.gz", sha256(files["broken.log.gz"]).hexdigest(), "1" * 64)
        _index(db, 6, None)
        _index(db, 7, "unknown.log", "0" * 64, "1" * 64)
        db.execute("""INSERT INTO mesh_source_fingerprints VALUES
                       (?, ?, 'test-mr', 7, 'archive.log.gz', 'synthetic')""", ("2" * 64, "3" * 64))
    snapshot = {path: path.read_bytes() for path in catalog.parent.rglob("*") if path.is_file()}
    result = _run(catalog)
    assert result.catalog_status == "CATALOG_READABLE"
    assert result == _run(catalog)
    a, b, missing, clock, broken, absent, ambiguous = result.rows
    assert (a.legacy_parsed_status, a.raw_status, a.source_type) == ("unreadable", "RAW_READABLE", "manual_upload")
    assert a.relative_raw_path == "test-mr/raw/archive.log.gz"
    assert a.raw_sha256 == sha256(gzip_bytes).hexdigest() and a.content_sha256 == sha256(text).hexdigest()
    assert a.first_log_timestamp == datetime(2026, 12, 21, 10, 0, 0, 101000)
    assert a.last_log_timestamp == datetime(2026, 12, 21, 10, 0, 5)
    assert a.findings == ("DUPLICATE_CONTENT",)
    assert b.findings == ("RAW_DIGEST_MISMATCH", "CONTENT_DIGEST_MISMATCH", "DUPLICATE_CONTENT")
    assert (missing.raw_status, missing.raw_sha256, missing.content_sha256) == ("RAW_MISSING", None, None)
    assert clock.raw_status == "RAW_READABLE" and clock.first_log_timestamp is None
    assert clock.findings == ("RAW_CLOCK_UNKNOWN",)
    assert broken.raw_status == "RAW_UNREADABLE" and broken.content_sha256 is None
    assert broken.raw_sha256 == sha256(files["broken.log.gz"]).hexdigest()
    assert absent.findings[0] == "FINGERPRINT_MISSING"
    assert ambiguous.findings[0] == "FINGERPRINT_AMBIGUOUS"
    assert result.counts()["DUPLICATE_CONTENT"] == 2
    assert snapshot == {path: path.read_bytes() for path in catalog.parent.rglob("*") if path.is_file()}


@pytest.mark.parametrize("filename", ["../other.log", r"..\other.log", r"D:\other.log", "other:stream", "NUL.log", "x.log."])
def test_catalog_cannot_choose_arbitrary_raw_paths(catalog, filename):
    with closing(sqlite3.connect(catalog)) as db, db:
        _index(db, 1, filename)
    row, = _run(catalog).rows
    assert row.raw_status == "NOT_CHECKED" and row.relative_raw_path is None
    assert row.findings[0] == "STORED_FILENAME_INVALID"


def test_cross_site_and_missing_catalog(catalog):
    with pytest.raises(ValueError, match="selected site"):
        mr_raw.reconcile_v1_mr_raw(catalog, source_site="other")
    metadata = catalog.parents[3] / "site_meta.json"
    metadata.write_text('{"site_id":"other"}', encoding="utf-8")
    with pytest.raises(ValueError, match="source metadata site differs"):
        _run(catalog)
    metadata.write_text('{"site_id":"selected"}', encoding="utf-8")
    catalog.unlink()
    result = _run(catalog)
    assert result.catalog_status == "CATALOG_MISSING"
    assert result.counts() == {"INDEX_ROWS": 0}
    assert not catalog.exists()


def test_raw_cross_site_hard_link_is_rejected(catalog, tmp_path):
    root = catalog.parent / "test-mr" / "raw"
    root.mkdir(parents=True)
    other = tmp_path / "sites" / "other" / "other.log"
    other.parent.mkdir()
    other.write_bytes(b"another site's bytes")
    os.link(other, root / "same-name.log")
    with closing(sqlite3.connect(catalog)) as db, db:
        _index(db, 1, "same-name.log")
        _index(db, 2, "would-leave-site.log")
        db.execute("UPDATE mr_profiles SET safe_folder_name = '../other'")
    assert all(row.findings[0] == "MR_FOLDER_INVALID" for row in _run(catalog).rows)
    with closing(sqlite3.connect(catalog)) as db, db:
        db.execute("UPDATE mr_profiles SET safe_folder_name = 'test-mr'")
    unsafe, missing = _run(catalog).rows
    assert (unsafe.raw_status, missing.raw_status) == ("RAW_UNSAFE_OR_CHANGED", "RAW_MISSING")
    assert unsafe.raw_sha256 is None and other.read_bytes() == b"another site's bytes"


def test_active_wal_blocks_catalog_read(catalog):
    with closing(sqlite3.connect(catalog)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        _index(db, 1, "test.log")
        db.commit()
        with pytest.raises(QuiescentSqliteError, match="sidecar blocks"):
            _run(catalog)


def test_expansion_is_bounded_and_original_hash_is_retained(catalog, monkeypatch):
    monkeypatch.setattr(mr_raw, "_MAX_BYTES", 64)
    raw_dir = catalog.parent / "test-mr" / "raw"
    raw_dir.mkdir(parents=True)
    raw = gzip.compress(b"x" * 2048, mtime=1)
    (raw_dir / "expanded.log.gz").write_bytes(raw)
    with closing(sqlite3.connect(catalog)) as db, db:
        _index(db, 1, "expanded.log.gz", sha256(raw).hexdigest(), "0" * 64)
    row, = _run(catalog).rows
    assert row.raw_status == "RAW_LIMIT_EXCEEDED"
    assert row.raw_sha256 == sha256(raw).hexdigest() and row.content_sha256 is None


def _dated_fixture(catalog, *, overrides=None, flat=False):
    profile = catalog.parent / "test-mr"
    candidate = profile / "raw/2026/12/date.log.gz"
    candidate.parent.mkdir(parents=True)
    content = b"[1] 2026/12/21 10:00:00 (2)\n"
    raw = gzip.compress(content, mtime=1)
    candidate.write_bytes(raw)
    if flat:
        (profile / "raw/date.log.gz").write_bytes(b"flat file is present but damaged")
    expected = sha256(raw).hexdigest(), sha256(content).hexdigest()
    with closing(sqlite3.connect(catalog)) as db, db:
        _index(db, 1, "date.log.gz", *expected)
    fields = dict(id=1, mr_id="test-mr", stored_filename="date.log.gz", raw_sha256=expected[0],
                  content_sha256=expected[1], file_size=len(raw), raw_relative_path="raw/2026/12/date.log.gz",
                  log_date="2026-12-21")
    fields.update(overrides or {})
    with closing(sqlite3.connect(profile / "mesh.sqlite")) as db, db:
        db.execute("""CREATE TABLE source_files (id INTEGER PRIMARY KEY, mr_id TEXT,
                      stored_filename TEXT, raw_sha256 TEXT, content_sha256 TEXT,
                      file_size INTEGER, raw_relative_path TEXT, log_date TEXT)""")
        db.execute("INSERT INTO source_files VALUES (?, ?, ?, ?, ?, ?, ?, ?)", tuple(fields.values()))
    return candidate


def test_dated_archive_reads_only_the_verified_mr_database_reference(catalog):
    candidate = _dated_fixture(catalog)
    snapshot = {path: path.read_bytes() for path in catalog.parent.rglob("*") if path.is_file()}
    row, = _run(catalog).rows
    assert row.raw_status == "RAW_READABLE" and row.findings == ("ARCHIVE_DATED_PATH",)
    assert row.relative_raw_path == "test-mr/raw/2026/12/date.log.gz"
    assert row.raw_sha256 == sha256(candidate.read_bytes()).hexdigest()
    assert row.first_log_timestamp == datetime(2026, 12, 21, 10)
    assert snapshot == {path: path.read_bytes() for path in catalog.parent.rglob("*") if path.is_file()}


@pytest.mark.parametrize(("override", "finding"), [
    ({"id": 2}, "ARCHIVE_REFERENCE_MISSING"),
    ({"mr_id": "different-mr"}, "ARCHIVE_REFERENCE_MISSING"),
    ({"stored_filename": "different.log.gz"}, "ARCHIVE_REFERENCE_INVALID"),
    ({"raw_sha256": "0" * 64}, "ARCHIVE_REFERENCE_INVALID"),
    ({"content_sha256": "1" * 64}, "ARCHIVE_REFERENCE_INVALID"),
    ({"log_date": "2026-11-21"}, "ARCHIVE_REFERENCE_INVALID"),
    ({"raw_relative_path": "raw/../12/date.log.gz"}, "ARCHIVE_REFERENCE_INVALID"),
    ({"raw_relative_path": r"raw\2026\12\date.log.gz"}, "ARCHIVE_REFERENCE_INVALID"),
    ({"raw_relative_path": "D:/unrelated/date.log.gz"}, "ARCHIVE_REFERENCE_INVALID"),
    ({"raw_relative_path": "raw/2026/12/date.log.gz:ads"}, "ARCHIVE_REFERENCE_INVALID"),
])
def test_dated_archive_never_guesses_a_path(catalog, override, finding):
    _dated_fixture(catalog, overrides=override)
    row, = _run(catalog).rows
    assert row.raw_status == "RAW_MISSING" and finding in row.findings
    assert row.raw_sha256 is None and row.relative_raw_path == "test-mr/raw/date.log.gz"


def test_dated_archive_rejects_wrong_file_size(catalog):
    _dated_fixture(catalog, overrides={"file_size": 1})
    row, = _run(catalog).rows
    assert row.raw_status == "RAW_SIZE_MISMATCH" and row.raw_sha256 is None


def test_dated_archive_rejects_a_cross_site_link(catalog, tmp_path):
    candidate = _dated_fixture(catalog)
    other = tmp_path / "sites" / "other" / "date.log.gz"
    other.parent.mkdir()
    candidate.replace(other)
    os.link(other, candidate)
    row, = _run(catalog).rows
    assert row.raw_status == "RAW_UNSAFE_OR_CHANGED" and row.raw_sha256 is None


def test_read_failure_of_existing_flat_path_cannot_switch_to_dated_copy(catalog):
    _dated_fixture(catalog, flat=True)
    row, = _run(catalog).rows
    assert row.raw_status == "RAW_UNREADABLE" and "ARCHIVE_DATED_PATH" not in row.findings
    assert row.relative_raw_path == "test-mr/raw/date.log.gz"
