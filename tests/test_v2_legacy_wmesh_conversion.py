"""Offline V1 Ground to V2 ready-to-approve evidence, without writing a V2 store."""

import base64
import gzip
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from netconsole.application.rail_transit import v2_legacy_wmesh_conversion as conversion
from netconsole.application.rail_transit.v2_legacy_wmesh_conversion import (
    prepare_legacy_wmesh_conversion,
)
from netconsole.storage.quiescent_sqlite import QuiescentSqliteError
from scripts.storage import reconcile_v1_ground_wmesh as wmesh_audit
from scripts.storage.convert_v1_device_static import convert
from scripts.storage.reconcile_v1_ground_wmesh import main, preview_v1_ground_wmesh, reconcile_v1_ground_wmesh

_WHEN = "2026-12-22T12:00:00.123456789+08:00"
_UTC_NS = 1797912000123456789
_UP = (Path(__file__).parent / "fixtures/ground_unattended/h3c_mr_syslog_3cd.txt").read_bytes().splitlines()[1]
_PARTIAL = b"<189>Dec 22 12:00:00 host WMESH/5/MESH_LINKUP: peer TEST-PEER_0200-0000-0001"


def _raw(payload=_UP, **changes):
    record = {
        "site_id": "fixture", "device_uuid": "mr-fixture", "device_id": 17,
        "train_id": "fixture-train", "mr_role": "CW", "source_ip": "192.0.2.10", "identity_status": "VERIFIED",
        "receive_time": _WHEN, "source_port": 6349, "transport": "UDP",
        "raw_bytes_base64": base64.b64encode(payload).decode("ascii"),
        "raw_text": _UP.decode("utf-8"),
    }
    return (json.dumps(record | changes) + "\n").encode("utf-8")


def _index(root, site_id="fixture"):
    index = root / "sites" / site_id / "files/rail_transit/ground_unattended/index.sqlite"
    index.parent.mkdir(parents=True)
    with closing(sqlite3.connect(index)) as conn, conn:
        conn.executescript("""
            CREATE TABLE ground_unattended_wmesh_events (
                id INTEGER PRIMARY KEY, site_id TEXT, run_id TEXT, device_uuid TEXT, device_id INTEGER,
                train_id TEXT, mr_role TEXT, event_type TEXT, receive_time TEXT, source_ip TEXT,
                raw_file_id TEXT, raw_line_number INTEGER
            );
            CREATE TABLE ground_unattended_raw_files (
                file_id TEXT PRIMARY KEY, site_id TEXT, run_id TEXT, device_uuid TEXT, data_type TEXT,
                status TEXT, archive_status TEXT, relative_path TEXT, gzip_path TEXT,
                record_count INTEGER, size_bytes INTEGER, sha256 TEXT
            );
        """)
    return index


def _segment(index, filename, lines, *, state="CLOSED", digest=None, relative=None, archive_status="PENDING", site_id="fixture"):
    name = relative or "active/run/" + filename + ".ndjson"
    file_id = "raw_" + sha256(name.encode("utf-8")).hexdigest()[:32]
    data = b"".join(lines)
    suffix = ".gz" if state == "RAW_PURGED" else ""
    if relative is None:
        output = index.parent / (name + suffix)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(gzip.compress(data) if suffix else data)
    with closing(sqlite3.connect(index)) as conn, conn:
        conn.execute("INSERT INTO ground_unattended_raw_files VALUES (?, ?, 'run', 'mr-fixture', 'syslog', ?, ?, ?, ?, ?, ?, ?)",
                     (file_id, site_id, state, archive_status, name, name + suffix if suffix else "", len(lines), len(data),
                      digest or sha256(data).hexdigest()))
    return file_id


def _event(index, file_id, number, *, event_type="MESH_LINKUP", receive_time=_WHEN,
           source_ip="192.0.2.10", device_uuid="mr-fixture", device_id=17, site_id="fixture"):
    with closing(sqlite3.connect(index)) as conn, conn:
        conn.execute("INSERT INTO ground_unattended_wmesh_events VALUES (NULL, ?, 'run', ?, ?, 'fixture-train', 'CW', ?, ?, ?, ?, ?)",
                     (site_id, device_uuid, device_id, event_type, receive_time, source_ip, file_id, number))


def test_converts_exact_plain_and_registered_gzip_originals_with_nanosecond_receive_time(tmp_path):
    index = _index(tmp_path)
    payload = _UP + b"\x00\r\n"
    line = _raw(payload)
    plain = _segment(index, "plain", [line], state="RECOVERED")
    compressed = _segment(index, "purged", [_raw(_PARTIAL, transport="TCP")], state="RAW_PURGED")
    _event(index, plain, 1, receive_time="2026-12-22T04:00:00.123456789Z")
    _event(index, compressed, 1)
    _event(index, None, None, event_type="CFGMAN_CFGCHANGED")
    files_before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}

    result = prepare_legacy_wmesh_conversion(index, site_id="fixture")

    assert [row.legacy_event_id for row in result.candidates] == [1, 2]
    first, second = result.candidates
    assert first.received_ns == second.received_ns == _UTC_NS
    assert first.payload == payload and first.payload_sha256 == sha256(payload).hexdigest()
    assert first.raw_file_sha256 == first.raw_line_sha256 == sha256(line).hexdigest()
    assert first.source_ip == "192.0.2.10" and first.source_port == 6349 and first.transport == "UDP"
    assert first.radio_event.state == "PARSED" and first.radio_event.event_type == "MESH_LINKUP"
    assert (first.legacy_device_id, first.legacy_mr_position, first.legacy_identity_status) == (17, "CW", "VERIFIED")
    assert second.payload == _PARTIAL and second.radio_event.state == "PARTIAL" and second.transport == "TCP"
    assert [(row.legacy_event_id, row.reason) for row in result.excluded] == [(3, "NOT_A_WMESH_CONNECTION_REPORT")]
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == files_before


def test_reports_unproven_raw_time_mismatch_and_event_without_reconstructing(tmp_path):
    index = _index(tmp_path)
    file_id = _segment(index, "proof", [
        _raw(raw_bytes_base64=""), _raw(receive_time="2026-12-22T12:00:00"),
        _raw(source_port=0), _raw(device_uuid="unrelated"), _raw(b"<189>Dec 22 12:00:00 host CFGMAN/5/CFGMAN_CFGCHANGED: other"),
        _raw(b"\xff"), _raw(), _raw(), _raw(receive_time="2026-12-22T12:00:00.123456788+08:00"),
    ])
    for number in range(1, 11):
        _event(index, file_id, number)
    _event(index, file_id, 8)
    _event(index, "unregistered", 1)

    result = prepare_legacy_wmesh_conversion(index, site_id="fixture")

    assert [row.legacy_event_id for row in result.candidates] == [7]
    assert {row.legacy_event_id: row.reason for row in result.excluded} == {
        1: "ORIGINAL_PAYLOAD_UNAVAILABLE", 2: "RECEIVE_TIME_UNVERIFIED", 3: "TRANSPORT_METADATA_UNVERIFIED",
        4: "RAW_EVENT_SCOPE_MISMATCH", 5: "PAYLOAD_EVENT_TYPE_MISMATCH", 6: "PAYLOAD_NOT_SUPPORTED_BY_V2",
        8: "DUPLICATE_RAW_REFERENCE", 9: "RECEIVE_TIME_UNVERIFIED", 10: "RAW_LINE_NOT_FOUND",
        11: "DUPLICATE_RAW_REFERENCE", 12: "RAW_REFERENCE_UNAVAILABLE",
    }


def test_rejects_tampered_or_unsealed_files_and_outside_locators_per_item(tmp_path):
    index = _index(tmp_path)
    for key, kwargs in (
        ("tampered", {"state": "RAW_PURGED", "digest": "0" * 64}),
        ("active", {"state": "OPEN"}),
        ("escape", {"relative": "active/../outside.ndjson"}),
        ("archived", {"archive_status": "ARCHIVED"}),
        ("missing", {"relative": "active/run/missing.ndjson"}),
    ):
        _event(index, _segment(index, key, [_raw()], **kwargs), 1)
    result = prepare_legacy_wmesh_conversion(index, site_id="fixture")
    assert not result.candidates
    assert [entry.reason for entry in result.excluded] == [
        "RAW_SEAL_MISMATCH", "RAW_NOT_SEALED", "UNSAFE_RAW_LOCATOR",
        "UNSUPPORTED_ARCHIVE_CONTAINER", "RAW_FILE_MISSING",
    ]


def test_refuses_to_read_an_uncheckpointed_source(tmp_path):
    index = _index(tmp_path)
    with closing(sqlite3.connect(index)) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        with conn:
            conn.execute("INSERT INTO ground_unattended_wmesh_events(id) VALUES (1)")
        with pytest.raises(QuiescentSqliteError, match="sidecar"):
            prepare_legacy_wmesh_conversion(index, site_id="fixture")


def test_only_selected_development_or_isolated_fixture_paths_can_reach_sqlite(tmp_path, monkeypatch):
    index = _index(tmp_path)
    accessed = []
    monkeypatch.setattr(conversion, "read_quiescent_sqlite", lambda path, reader: accessed.append(path))
    root = Path(tmp_path.anchor)
    tail = Path("sites/fixture/files/rail_transit/ground_unattended/index.sqlite")
    for unapproved in (root / "NetConsoleData" / tail, root / "NetConsoleData-dev-v2" / tail,
                       root / "other" / tail, tmp_path / "index.sqlite", tmp_path / ".." / tail):
        with pytest.raises(ValueError, match="explicit absolute|selected V1"):
            prepare_legacy_wmesh_conversion(unapproved, site_id="fixture")
    with pytest.raises(ValueError, match="selected V1"):
        prepare_legacy_wmesh_conversion(index, site_id="another")
    with pytest.raises(ValueError, match="selected V1"):
        prepare_legacy_wmesh_conversion(index, site_id="Fixture")
    for unsafe in ("../fixture", "线/站", "线\\站", "线:流", "线.", "线 ", "线\n站", "COM1", "LPT²", "\u202e线"):
        with pytest.raises(ValueError, match="site ID"):
            prepare_legacy_wmesh_conversion(index, site_id=unsafe)
    assert accessed == []
    assert prepare_legacy_wmesh_conversion(index, site_id="fixture") is None
    if conversion._DEVELOPMENT_ROOT.is_absolute():
        assert prepare_legacy_wmesh_conversion(conversion._DEVELOPMENT_ROOT / tail, site_id="fixture") is None
    assert accessed[0] == index


def test_legacy_archive_column_is_not_per_file_gzip_evidence(tmp_path):
    index = _index(tmp_path)
    plain = _segment(index, "plain", [_raw()], state="RECOVERED")
    purged = _segment(index, "purged", [_raw()], state="RAW_PURGED")
    archive = _segment(index, "archive", [_raw()], state="CLOSED", archive_status="ARCHIVED")
    for file_id in (plain, purged, archive):
        _event(index, file_id, 1)
    with closing(sqlite3.connect(index)) as db, db:
        db.execute("ALTER TABLE ground_unattended_raw_files RENAME COLUMN gzip_path TO compressed_path")
    result = prepare_legacy_wmesh_conversion(index, site_id="fixture")
    assert [item.payload for item in result.candidates] == [_UP]
    assert [(item.legacy_event_id, item.reason) for item in result.excluded] == [
        (2, "UNSUPPORTED_ARCHIVE_CONTAINER"), (3, "UNSUPPORTED_ARCHIVE_CONTAINER"),
    ]


@pytest.mark.parametrize(("budget", "limit", "message"), [
    ("_MAX_BATCH_PAYLOAD", len(_UP), "retained payload budget"),
    ("_MAX_BATCH_RAW", len(_raw()), "total Raw scan budget"),
    ("_MAX_ROW_METADATA", 12, "metadata budget"),
])
def test_batch_budget_rejects_the_whole_read_instead_of_silently_truncating(tmp_path, monkeypatch, budget, limit, message):
    index = _index(tmp_path)
    for name in ("first", "second"):
        _event(index, _segment(index, name, [_raw()]), 1)
    monkeypatch.setattr(conversion, budget, limit)
    with pytest.raises(ValueError, match=message):
        prepare_legacy_wmesh_conversion(index, site_id="fixture")


@pytest.mark.parametrize(("site_id", "include_fit_aps"), [
    pytest.param("fixture", False, id="legacy"),
    pytest.param("示例12号线", False, id="chinese-site"),
    pytest.param("fixture", True, id="with-fit-aps"),
])
def test_site_audit_requires_original_identity_and_never_infers_address_role(tmp_path, site_id, include_fit_aps, monkeypatch):
    index = _index(tmp_path, site_id)
    source = index.parents[3] / "db/devices.db"
    source.parent.mkdir()
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript("CREATE TABLE device_groups(id INTEGER,site_id TEXT,name TEXT);"
                         "CREATE TABLE devices(id INTEGER,device_uuid TEXT,name TEXT,device_type TEXT,group_id INTEGER,"
                         "primary_address TEXT,backup_address TEXT);")
        db.execute("INSERT INTO device_groups VALUES(4,?,'group')", (site_id,))
        db.execute("INSERT INTO devices VALUES(17,'mr-fixture','MR','MR',4,'192.0.2.10',NULL)")
        if include_fit_aps:
            db.executescript(
                "CREATE TABLE ac_fit_ap_resources(id INTEGER,ap_uuid TEXT,ac_device_uuid TEXT,ap_name TEXT,"
                "ap_mac TEXT,site_key TEXT);"
                "CREATE TABLE ap_entities(id INTEGER,ap_uuid TEXT,ac_device_uuid TEXT,ap_name TEXT,"
                "ap_mac TEXT,site_key TEXT,site_id TEXT);"
            )
            db.execute("INSERT INTO devices VALUES(18,'ac-fixture','AC','AC',4,'192.0.2.20',NULL)")
            db.executemany("INSERT INTO ac_fit_ap_resources VALUES(?,?,'ac-fixture',?,?,?)", [
                (1, "ap-fixture", "AP", "02aa-bbcc-dd01", site_id),
                (2, "ap-conflict", "AP conflict", "02aa-bbcc-dd02", site_id),
            ])
            db.executemany("INSERT INTO ap_entities VALUES(?,?,'ac-fixture',?,?,?,?)", [
                (1, "ap-fixture", "AP", "02:aa:bb:cc:dd:01", site_id, site_id),
                (2, "ap-conflict", "AP conflict", "02:aa:bb:cc:dd:02", site_id, "demo"),
            ])
    segment = _segment(index, "source", [
        _raw(site_id=site_id), _raw(site_id=site_id, identity_status="UNCONFIRMED_SOURCE_IP"),
        _raw(site_id=site_id, device_id=7), _raw(_PARTIAL, site_id=site_id, source_ip="192.0.2.11"),
        _raw(site_id=site_id, device_id=None),
    ], site_id=site_id)
    for number, device_id, ip in ((1, 17, "192.0.2.10"), (2, 17, "192.0.2.10"), (3, 7, "192.0.2.10"),
                                  (4, 17, "192.0.2.11"), (5, None, "192.0.2.10")):
        _event(index, segment, number, device_id=device_id, source_ip=ip, site_id=site_id)
    _event(index, None, None, event_type="CFGMAN_CFGCHANGED", site_id=site_id)
    options = {"include_fit_aps": True} if include_fit_aps else {}
    snapshot, report = convert(source, source_site=site_id, target_site=12, display_name="line", **options)
    args = {
        "source_site": site_id, "target_site": 12, "display_name": "line", "target_snapshot": snapshot,
        "approved_device_sha256": report["source_sha256"],
    }
    files_before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    if include_fit_aps:
        records = json.loads(snapshot)["records"]
        assert records["fit_ap_ac"] == [{"fit_ap_id": 19, "ac_id": 18}]
        assert report["fit_aps"]["excluded_by_reason"] == {"site_conflict": 1}
        with pytest.raises(ValueError, match="Static records differ"):
            reconcile_v1_ground_wmesh(index, **args)

    audit = reconcile_v1_ground_wmesh(index, **args, **options)

    assert audit.source_site == site_id and audit.target_site == 12
    assert audit.source_device_sha256 == sha256(files_before[source]).hexdigest()
    assert audit.target_static_sha256 == sha256(snapshot).hexdigest()
    assert [(row.legacy_event_id, row.target_device_id, row.exact_static_address_id) for row in audit.rows] == [
        (1, 17, 1), (2, None, None), (3, None, None), (4, 17, None), (5, None, None), (6, None, None),
    ]
    assert audit.counts() == {
        "INDEX_ROWS": 6, "INVENTORY_ID_MATCHES_OBSERVATION": 3, "DEVICE_IDENTITY_RECONCILED": 2, "EXACT_STATIC_ADDRESS": 1,
        "HISTORICAL_ADDRESS_ROLE_UNAVAILABLE": 5, "HISTORICAL_IDENTITY_UNCONFIRMED_SOURCE_IP": 1,
        "HISTORICAL_DEVICE_ID_CONFLICT": 1, "HISTORICAL_DEVICE_ID_UNAVAILABLE": 1,
        "PARTIAL_RADIO_REPORT": 1, "CURRENT_STATIC_ADDRESS_NOT_FOUND": 1, "NOT_A_WMESH_CONNECTION_REPORT": 1,
    }
    assert "mr-fixture" not in repr(audit) and "192.0.2.10" not in repr(audit)
    _add_receive_indexes(index)
    files_before[index] = index.read_bytes()
    preview = preview_v1_ground_wmesh(index, received_window=("2026-12-22T04:00:00.123456789Z", "2026-12-22T04:00:00.123456790Z"),
                                      **args, **options)
    assert preview["time_basis"] == "ORIGINAL_RECEIVE_TIME" and preview["before_exclusive"] is True
    assert preview["counts"] == audit.counts()
    assert preview["not_established"] == ["HISTORICAL_ADDRESS_ROLE", "V2_SOURCE_GENERATION",
                                         "PRODUCT_HISTORY_IMPORT_RECEIPT"]
    assert "mr-fixture" not in repr(preview) and "192.0.2.10" not in repr(preview)
    snapshot_path = tmp_path / "approved-static.json"
    snapshot_path.write_bytes(snapshot)
    files_before[snapshot_path] = snapshot
    cli_args = [str(index), "--source-site", site_id, "--target-site", "12", "--display-name", "line",
                "--source-sha256", report["source_sha256"], "--target-snapshot", str(snapshot_path),
                "--received-from", "2026-12-22T04:00:00.123456789Z",
                "--received-before", "2026-12-22T04:00:00.123456790Z"]
    if include_fit_aps:
        cli_args.append("--include-fit-aps")
    repo = Path(__file__).resolve().parents[1]
    cli = subprocess.run(
        [sys.executable, "-m", "scripts.storage.reconcile_v1_ground_wmesh", *cli_args],
        cwd=repo, env=os.environ | {"PYTHONPATH": str(repo / "src")}, capture_output=True, timeout=30, check=True,
    )
    assert json.loads(cli.stdout) == preview
    assert not cli.stderr
    with monkeypatch.context() as guards:
        guards.setattr(conversion, "read_quiescent_sqlite", lambda *a: pytest.fail("must not open Ground index"))
        guards.setattr(conversion, "_verified_lines", lambda *a: pytest.fail("must not open Raw"))
        with pytest.raises(ValueError, match="digest differs"):
            reconcile_v1_ground_wmesh(index, **(args | {"approved_device_sha256": "0" * 64}), **options)
        with pytest.raises(ValueError, match="Static records differ"):
            preview_v1_ground_wmesh(
                index, received_window=(_WHEN, "2026-12-22T12:01:00+08:00"),
                **(args | {"display_name": "Different approval"}), **options,
            )
    with pytest.raises(ValueError, match="site"):
        reconcile_v1_ground_wmesh(index, **(args | {"target_site": 13}), **options)
    if include_fit_aps:
        changed = json.loads(snapshot)
        next(row for row in changed["records"]["devices"] if row["kind"] == "fit_ap")["name"] = "Unapproved AP"
        changed_snapshot = json.dumps(changed, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        with pytest.raises(ValueError, match="Static records differ"):
            reconcile_v1_ground_wmesh(index, **(args | {"target_snapshot": changed_snapshot}), **options)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == files_before


def test_preview_cli_requires_explicit_window_and_rejects_snapshot_outside_run(tmp_path, capsys):
    args = [str(tmp_path / "private-index.sqlite"), "--source-site", "fixture", "--target-site", "12",
            "--display-name", "line", "--source-sha256", "0" * 64, "--target-snapshot", "private-snapshot.json"]
    with pytest.raises(SystemExit) as failure:
        main(args)
    assert failure.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "--received-from" in output.err and "--received-before" in output.err

    assert main(args + ["--received-from", _WHEN, "--received-before", "2026-12-22T12:01:00+08:00"]) == 2
    output = capsys.readouterr()
    assert not output.out
    assert "WMESH_PREVIEW_BLOCKED" in output.err and "private-" not in output.err


def test_preview_validates_index_location_and_window_before_opening_source_databases(tmp_path, monkeypatch):
    index = _index(tmp_path)
    monkeypatch.setattr(wmesh_audit, "reconcile_device_identities", lambda *a, **k: pytest.fail("must not open devices"))
    monkeypatch.setattr(conversion, "read_quiescent_sqlite", lambda *a: pytest.fail("must not open Ground index"))
    args = {"target_site": 12, "display_name": "fixture", "target_snapshot": b"", "approved_device_sha256": "0" * 64}
    with pytest.raises(ValueError, match="selected V1 development site"):
        preview_v1_ground_wmesh(index, source_site="other", received_window=(_WHEN, "2026-12-22T12:01:00+08:00"), **args)
    with pytest.raises(ValueError, match="receive-time offset"):
        preview_v1_ground_wmesh(index, source_site="fixture", received_window=(_WHEN, "2026-12-22T12:01:00"), **args)


def _add_receive_indexes(index):
    with closing(sqlite3.connect(index)) as con, con:
        con.executescript("""
            CREATE INDEX idx_ground_history_wmesh_events_time_desc ON ground_unattended_wmesh_events
                (site_id, julianday(receive_time) DESC, CAST(id AS TEXT) ASC);
            CREATE INDEX idx_ground_wmesh_raw_line ON ground_unattended_wmesh_events
                (site_id, raw_file_id, raw_line_number);
        """)


def test_original_receive_window_filters_before_raw_and_keeps_exact_offset_boundary(tmp_path, monkeypatch):
    index = _index(tmp_path)
    _add_receive_indexes(index)
    stamps = (
        "2026-12-19T16:00:00.123456788Z", "2026-12-20T00:00:00.123456789+08:00",
        "2026-12-19T16:00:00.123456790Z", "2026-12-19T16:00:00.123456791Z",
    )
    for number, stamp in enumerate(stamps):
        file_id = _segment(index, f"segment-{number}", [_raw(receive_time=stamp)])
        _event(index, file_id, 1, receive_time=stamp)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    read = conversion._verified_lines
    opened = []

    def tracked(root, row, line_numbers):
        opened.append(row["relative_path"])
        return read(root, row, line_numbers)

    monkeypatch.setattr(conversion, "_verified_lines", tracked)
    received = ("2026-12-19T16:00:00.123456789Z", stamps[-1])
    result = prepare_legacy_wmesh_conversion(index, site_id="fixture", received_window=received)
    assert [row.legacy_event_id for row in result.candidates] == [2, 3]
    assert sorted(opened) == ["active/run/segment-1.ndjson", "active/run/segment-2.ndjson"]
    assert not result.excluded
    assert {path: path.read_bytes() for path in before} == before
    assert {path for path in tmp_path.rglob("*") if path.is_file()} == before.keys()
    opened.clear()
    monkeypatch.setattr(conversion, "_MAX_EVENTS", 3)
    with pytest.raises(ValueError, match="bounded conversion size"):
        prepare_legacy_wmesh_conversion(index, site_id="fixture", received_window=received)
    assert not opened


def test_receive_window_fails_closed_without_indexes_or_indexable_clock(tmp_path, monkeypatch):
    index = _index(tmp_path)
    window = ("2026-12-19T16:00:00Z", "2026-12-19T16:01:00Z")
    monkeypatch.setattr(conversion, "_verified_lines", lambda *args: pytest.fail("must not open Raw"))
    with pytest.raises(ValueError, match="preview indexes unavailable"):
        prepare_legacy_wmesh_conversion(index, site_id="fixture", received_window=window)
    _add_receive_indexes(index)
    _event(index, None, None, receive_time="not-a-timestamp")
    with pytest.raises(ValueError, match="unindexed WMESH receive time"):
        prepare_legacy_wmesh_conversion(index, site_id="fixture", received_window=window)


def test_duplicate_raw_locator_outside_the_window_is_still_rejected(tmp_path, monkeypatch):
    index = _index(tmp_path)
    _add_receive_indexes(index)
    inside = "2026-12-19T16:00:00Z"
    file_id = _segment(index, "shared", [_raw(receive_time=inside)])
    _event(index, file_id, 1, receive_time=inside)
    _event(index, file_id, 1, receive_time="2026-12-20T16:00:00Z")
    monkeypatch.setattr(conversion, "_verified_lines", lambda *args: pytest.fail("must not open duplicate Raw"))
    result = prepare_legacy_wmesh_conversion(index, site_id="fixture",
                                            received_window=(inside, "2026-12-19T16:01:00Z"))
    assert not result.candidates
    assert [item.reason for item in result.excluded] == ["DUPLICATE_RAW_REFERENCE"]
