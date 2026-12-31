"""Closed native evidence created with the pre-year parser remains immutable."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess

import pytest

from netconsole.application.rail_transit import v2_persistent_syslog_history as history
from netconsole.application.rail_transit import v2_persistent_syslog_raw_run as rolling
from netconsole.services.local_network_services import syslog_facts_parser as parser
from test_v2_persistent_syslog_raw_run import _env, _fixture, _native_id


@pytest.mark.parametrize("fault", [None, "time", "message", "size", "raw", "receipt", "new-write"])
@pytest.mark.parametrize("shape", ["plain", "trailing", "app-127", "app-128", "message-1499", "message-1500",
                                  "time-60", "time-61", "time-62", "time-63"])
def test_closed_h3c_pre_year_facts_upgrade_cold_read(monkeypatch, tmp_path, fault, shape):
    approval, api, run, _ = _fixture(monkeypatch, tmp_path, with_history=True)
    payload = (b"<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: "
               b"Mesh Link is up: RSSI = 37")
    if shape == "trailing":
        payload += b"   "
    elif shape.startswith("app-"):
        # Old app includes hostname + space, new app does not.
        size = int(shape.split("-")[1])
        tag = b"%%10WMESH/5/MESH_LINKUP"
        host = b"H" * (size - len(tag) - 1)
        payload = b"<189>Dec 21 17:18:50 2026 " + host + b" " + tag + b": ready"
    elif shape.startswith("message-"):
        payload = b"<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: " + b"x" * int(shape.split("-")[1])
    elif shape.startswith("time-"):
        payload = payload.replace(b"Dec 21", b"Dec" + b" " * (int(shape.split("-")[1]) - 14) + b"21")
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        batch = writer.persist_batch((_env(1, payload),))
        closed = writer.close()
    site = run.parents[2]
    permit = history.TrustedPersistentSyslogHistory(
        batch.slot, batch.seal, closed, _native_id(api, site / "static.sqlite3", native=False),
        _native_id(api, site / "history.sqlite3", native=False),
    )
    # Run the exact baseline implementation, not a guessed edited Fact row.
    source = subprocess.run([
        "git", "show", "9d2b3510358de1e63dd688dca97a763170a42bbb:src/netconsole/services/local_network_services/protocols.py",
    ], cwd=Path(__file__).resolve().parents[1], check=True, stdout=subprocess.PIPE).stdout
    namespace = {"__name__": "baseline_syslog_protocols"}
    exec(compile(source, "baseline_syslog_protocols", "exec"), namespace)
    with monkeypatch.context() as old:
        if fault != "new-write":
            old.setattr(parser, "parse_syslog_record", namespace["parse_syslog_record"])
        published = history.publish_closed_syslog_history(permit)
    expected = parser._verified_parser_projection(payload)
    if fault == "new-write":
        assert published[0].reported_time_text == expected[-2]
    elif shape in {"app-128", "message-1500"}:
        assert published[0].reported_time_text is None
    elif shape.startswith("time-"):
        assert len(published[0].reported_time_text) == int(shape.split("-")[1])
    else:
        assert published[0].reported_time_text == "Dec 21 17:18:50"
    if fault in {"time", "message", "size"}:
        field, value = {"time": ("reported_time_text", "Dec 21 17:18:51"),
                        "message": ("message", "forged"), "size": ("raw_size", len(payload) + 1)}[fault]
        with closing(sqlite3.connect(site / "history.sqlite3")) as db, db:
            db.execute(f"UPDATE syslog_facts SET {field}=?", (value,))
    elif fault in {"raw", "receipt"}:
        target = run / ("1.raw" if fault == "raw" else "1.receipt")
        target.write_bytes(target.read_bytes() + b"damage")
    snapshot = {path: sha256(path.read_bytes()).hexdigest() for path in site.rglob("*") if path.is_file()}
    if fault not in (None, "new-write"):
        with pytest.raises(ValueError):
            history.read_closed_syslog_history(permit)
    else:
        rows = history.read_closed_syslog_history(permit)
        assert rows[0].reported_time_text == published[0].reported_time_text
        assert rows[0].device_time_with_offset is None
        assert rows[0].message == published[0].message
        assert (rows[0].device_id, rows[0].address_id, rows[0].mapping_state) == (
            published[0].device_id, published[0].address_id, published[0].mapping_state,
        )
        assert history.read_closed_syslog_history(permit) == rows
    assert {path: sha256(path.read_bytes()).hexdigest() for path in snapshot} == snapshot


def test_h3c_compatibility_requires_verified_payload_and_complete_exact_row():
    from netconsole.services.local_network_services.protocols import parse_syslog_record

    raw = b"<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: ready"
    parsed = parse_syslog_record(raw)
    projected = (31, 41, 1, 21, 1, "UDP", "192.0.2.9", 514, 100, len(raw), sha256(raw).hexdigest(),
                 "a" * 64, parser.PARSER, "PARSED", "rfc3164", 189, parsed["message"], parsed["timestamp"],
                 None, 1, 1, "MAPPED")
    old = (*projected[:-5], "Dec 21 17:18:50", None, *projected[-3:])
    assert not parser.matches_verified_syslog_fact(old, projected)
    assert parser.matches_verified_syslog_fact(old, projected, verified_payload=raw)
    for index in range(len(old)):
        value = old[index]
        changed = (*old[:index], 999 if isinstance(value, int) else "wrong", *old[index + 1:])
        assert not parser.matches_verified_syslog_fact(changed, projected, verified_payload=raw), index
    assert not parser.matches_verified_syslog_fact(old, projected, verified_payload=raw + b"changed")


def test_old_projection_uses_actual_legacy_strip_and_rejection_semantics():
    source = subprocess.run([
        "git", "show", "9d2b3510358de1e63dd688dca97a763170a42bbb:src/netconsole/services/local_network_services/protocols.py",
    ], cwd=Path(__file__).resolve().parents[1], check=True, stdout=subprocess.PIPE).stdout
    namespace = {"__name__": "baseline_syslog_protocols"}
    exec(compile(source, "baseline_syslog_protocols", "exec"), namespace)
    for host_size in (8, 104, 105, 106, 255):
        for body in (b"ready   ", b"x" * 1499, b"x" * 1500, b"x" * 1499 + b"  "):
            raw = b"<189>Dec 21 17:18:50 2026 " + b"H" * host_size + b" %%10WMESH/5/MESH_LINKUP: " + body
            assert parser.parse_syslog_record(raw, _pre_h3c_year=True) == namespace["parse_syslog_record"](raw)
            current = parser._verified_parser_projection(raw)
            old = parser._verified_parser_projection(raw, pre_year=True)
            projected = (31, 41, 1, 21, 1, "UDP", "192.0.2.9", 514, 100, len(raw), sha256(raw).hexdigest(),
                         "a" * 64, parser.PARSER, *current, 1, 1, "MAPPED")
            stored = (*projected[:-9], *old, *projected[-3:])
            assert parser.matches_verified_syslog_fact(stored, projected, verified_payload=raw)
            mixed = (*projected[:-5], old[-2], None, *projected[-3:])
            if mixed not in (stored, projected):
                assert not parser.matches_verified_syslog_fact(mixed, projected, verified_payload=raw)
