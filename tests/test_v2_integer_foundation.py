from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from netconsole.core.v2_integer_identity import (
    JSON_MAX_SAFE_ID,
    SQLITE_MAX_ID,
    SourceDeviceKey,
    decode_id,
    encode_id,
)
from netconsole.repositories import v2_integer_foundation as foundation


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "integer" / "fixture"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def test_fresh_site_four_distinct_databases_and_persistent_integer_binding(isolated):
    a = foundation.initialize_integer_site(isolated, 1)
    b = foundation.initialize_integer_site(isolated, 2)
    first = a.register_device("same label")
    second = a.register_device("same label")
    assert (first, second, b.register_device("same label")) == (1, 2, 1)
    source_a, source_b = a.register_source("A"), a.register_source("B")
    epoch = a.enroll_source_generation(source_a)
    assert epoch == a.enroll_source_generation(source_b) == 1
    key_a, key_b = SourceDeviceKey(source_a, epoch, 101), SourceDeviceKey(source_b, epoch, 101)
    a.bind_source_device(key_a, first)
    a.bind_source_device(key_b, second)
    a.bind_source_device(key_a, first)
    with pytest.raises(ValueError, match="different device"):
        a.bind_source_device(key_a, second)
    assert a.retire_device(first)
    assert not a.retire_device(first)
    reopened = foundation.IntegerSite(isolated, 1)
    assert reopened.device(first) == (first, "same label", True)
    assert reopened.resolve_source_device(key_a) == first
    assert reopened.resolve_source_device(key_b) == second
    assert reopened.resolve_source_device(SourceDeviceKey(source_a, a.enroll_source_generation(source_a), 101)) is None
    assert b.resolve_source_device(key_a) is None
    assert reopened.register_device("new device") == 3
    assert {file.name for file in a.directory.iterdir()} == {
        "static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3", "ready",
        "raw", "facts", "derived", "archive",
    }
    for domain in ("static", "dynamic", "tasks", "history"):
        with closing(sqlite3.connect(a.directory / f"{domain}.sqlite3")) as conn:
            assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert conn.execute("PRAGMA foreign_key_check").fetchone() is None
            assert conn.execute("SELECT typeof(site_id),domain FROM site_meta").fetchone() == ("integer", domain)
            for (table,) in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'"):
                if table.startswith("sqlite_"):
                    continue
                columns = conn.execute(f"PRAGMA table_info({table})").fetchall()
                types = {column[1]: column[2] for column in columns}
                assert all(
                    types[column[1]] == "INTEGER"
                    for column in columns
                    if column[5] and column[1].endswith("_id")
                )
                for foreign_key in conn.execute(f"PRAGMA foreign_key_list({table})"):
                    local_column, target_table, target_column = foreign_key[3], foreign_key[2], foreign_key[4]
                    if local_column.endswith("_id"):
                        assert types[local_column] == "INTEGER"
                    else:
                        target_types = {column[1]: column[2] for column in conn.execute(f"PRAGMA table_info({target_table})")}
                        assert types[local_column] == target_types[target_column]
    with closing(sqlite3.connect(a.directory / "static.sqlite3")) as conn:
        assert conn.execute(
            "SELECT typeof(source_id),typeof(generation_id),typeof(local_device_id),typeof(device_id) "
            "FROM source_device_bindings ORDER BY source_id",
        ).fetchall() == [("integer",) * 4] * 2
    with pytest.raises(FileExistsError):
        foundation.initialize_integer_site(isolated, 1)


def test_existing_not_ready_root_is_never_rebuilt(isolated):
    partial = isolated / "1"
    partial.mkdir()
    (partial / "preserve").write_bytes(b"own backup")
    with pytest.raises(FileExistsError):
        foundation.initialize_integer_site(isolated, 1)
    with pytest.raises(ValueError, match="not initialized"):
        foundation.IntegerSite(isolated, 1).register_device("do not create DB")
    assert (partial / "preserve").read_bytes() == b"own backup"


def test_foundation_does_not_initialize_other_root(isolated, monkeypatch):
    outside = isolated.parents[2]
    assert isinstance(outside, Path)
    with pytest.raises(ValueError, match="isolated TEST"):
        foundation.initialize_integer_site(outside, 1)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="isolated TEST"):
        foundation.initialize_integer_site(isolated, 1)
    assert list(isolated.iterdir()) == []


def test_foundation_remains_test_only_for_a_formal_root(tmp_path, monkeypatch):
    root = tmp_path / "formal-v2-root"
    root.mkdir()
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "server")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="isolated TEST"):
        foundation.initialize_integer_site(root, 1)
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("value", [1, 2, JSON_MAX_SAFE_ID, JSON_MAX_SAFE_ID + 1, SQLITE_MAX_ID])
def test_id_wire_round_trips_without_precision_loss(value):
    wire = encode_id(value)
    assert (type(wire) is str) == (value > JSON_MAX_SAFE_ID)
    assert decode_id(wire) == value


@pytest.mark.parametrize("invalid", [True, 0, -1, "1", "09007199254740992", "１２３４５６７８９０１２３４５６",
                                      JSON_MAX_SAFE_ID + 1, str(SQLITE_MAX_ID + 1), 1.0])
def test_id_wire_denies_ambiguous_representations(invalid):
    with pytest.raises(ValueError):
        decode_id(invalid)


def test_static_engineering_resources_use_site_local_integer_references(isolated):
    site = foundation.initialize_integer_site(isolated, 9)
    line = site.register_organization("fixture line", "line")
    station = site.register_organization("fixture station", "station", line)
    ac = site.register_device("same name", kind="ac", org_id=station)
    ap = site.register_device("same name", kind="fit_ap", org_id=station)
    with pytest.raises(ValueError, match="FIT-AP and an AC"):
        site.enroll_fit_ap(ac, ap)
    site.enroll_fit_ap(ap, ac)
    port = site.register_port(ac, "GigabitEthernet1/0/1")
    primary = site.register_management_address(ac, "PRIMARY", "192.0.2.10")
    backup = site.register_management_address(ac, "BACKUP", "192.0.2.11")
    assert port == 1 and (primary, backup) == (1, 2)
    with pytest.raises(sqlite3.IntegrityError):
        site.register_device("unresolved location", org_id=999)
    assert site.retire_device(ac)
    with pytest.raises(ValueError, match="current V2 device"):
        site.register_port(ac, "GigabitEthernet1/0/2")

    other = foundation.initialize_integer_site(isolated, 10)
    assert other.register_organization("fixture line", "line") == line
    assert other.register_device("same name", kind="fit_ap") == ac
    with closing(sqlite3.connect(site.directory / "static.sqlite3")) as conn:
        assert conn.execute(
            "SELECT fit_ap_id,ac_id,typeof(fit_ap_id),typeof(ac_id) FROM fit_ap_ac",
        ).fetchall() == [(ap, ac, "integer", "integer")]
        assert conn.execute(
            "SELECT address_id,role,address FROM management_addresses ORDER BY address_id",
        ).fetchall() == [(primary, "PRIMARY", "192.0.2.10"), (backup, "BACKUP", "192.0.2.11")]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_static_discovery_replay_is_idempotent_and_conflicts_keep_integer_identity(isolated):
    site = foundation.initialize_integer_site(isolated, 11)
    line = site.register_organization("Line", "line")
    assert site.register_organization("Line", "line") == line
    station = site.register_organization("Station", "station", line)
    switch = site.register_device("Switch", kind="switch", org_id=station)
    port = site.register_port(switch, "GigabitEthernet1/0/1")
    assert site.register_port(switch, "GigabitEthernet1/0/1") == port
    address = site.register_management_address(switch, "PRIMARY", "192.0.2.10")
    assert site.register_management_address(switch, "PRIMARY", "192.0.2.10") == address
    ac = site.register_device("AC", kind="ac")
    ap = site.register_device("AP", kind="fit_ap")
    site.enroll_fit_ap(ap, ac)
    site.enroll_fit_ap(ap, ac)

    with pytest.raises(ValueError, match="different AC"):
        site.enroll_fit_ap(ap, site.register_device("Other AC", kind="ac"))
    with closing(sqlite3.connect(site.directory / "static.sqlite3")) as conn:
        assert conn.execute("SELECT count(*) FROM organizations").fetchone() == (2,)
        assert conn.execute("SELECT count(*) FROM ports").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM management_addresses").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM fit_ap_ac").fetchone() == (1,)


def test_apply_pack_reopen_replay_and_retirement(isolated):
    from netconsole.core.v2_integer_light_pack import DeviceChange, DeviceLightPack, encode_device_light_pack

    site = foundation.initialize_integer_site(isolated, 1)
    source = site.register_source("origin")
    epoch = site.enroll_source_generation(source)
    key = SourceDeviceKey(source, epoch, 20)

    def apply(base, *changes):
        pack = DeviceLightPack(1, source, epoch, base, base + 1, changes)
        return foundation.IntegerSite(isolated, 1).apply_device_light_pack(
            encode_device_light_pack(pack), source_id=source, generation_id=epoch,
        )

    assert apply(0, DeviceChange(20, 0, "first"))
    assert not apply(0, DeviceChange(20, 0, "first"))
    with pytest.raises(ValueError, match="reused"):
        apply(0, DeviceChange(20, 0, "altered"))
    device = site.resolve_source_device(key)
    assert site.device(device) == (device, "first", False)
    assert apply(1, DeviceChange(20, 1, "renamed"))
    assert apply(2, DeviceChange(20, 2, None))
    assert not apply(0, DeviceChange(20, 0, "first"))
    assert site.device(device) == (device, "renamed", True)
    with pytest.raises(ValueError, match="conflicts"):
        apply(3, DeviceChange(20, 3, "revived"))
    assert site.resolve_source_device(key) == device


def test_device_pack_conflict_rolls_back_and_retry_matches_last_revision(isolated):
    from netconsole.core.v2_integer_light_pack import DeviceChange, DeviceLightPack, encode_device_light_pack

    site = foundation.initialize_integer_site(isolated, 1)
    a, b = site.register_source("A"), site.register_source("B")
    for source in (a, b):
        assert site.enroll_source_generation(source) == 1

    def apply(source, base, *changes):
        return site.apply_device_light_pack(
            encode_device_light_pack(DeviceLightPack(1, source, 1, base, base + 1, changes)),
            source_id=source, generation_id=1,
        )

    historical = site.register_device("same")
    history = site.directory / "history.sqlite3"
    with closing(sqlite3.connect(history)) as conn, conn:
        conn.execute(
            "INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'kept')",
            (historical,),
        )
    before = history.read_bytes()
    site.bind_source_device(SourceDeviceKey(a, 1, 2), historical)
    with pytest.raises(ValueError, match="conflicts"):
        apply(a, 0, DeviceChange(1, 0, "same"), DeviceChange(2, 0, "same"))
    assert site.resolve_source_device(SourceDeviceKey(a, 1, 1)) is None
    assert apply(a, 0, DeviceChange(1, 0, "same"))
    assert apply(b, 0, DeviceChange(1, 0, "same"))
    da = site.resolve_source_device(SourceDeviceKey(a, 1, 1))
    db = site.resolve_source_device(SourceDeviceKey(b, 1, 1))
    assert len({historical, da, db}) == 3
    site.bind_source_device(SourceDeviceKey(b, 1, 9), da)
    with pytest.raises(ValueError, match="shared"):
        apply(a, 1, DeviceChange(1, 1, None))
    assert site.device(da) == (da, "same", False)
    assert site.device(historical) == (historical, "same", False)
    assert site.retire_device(db)
    with pytest.raises(ValueError, match="conflicts"):
        apply(b, 1, DeviceChange(1, 1, "can't resurrect"))
    assert history.read_bytes() == before


def test_pack_rejects_other_site_unregistered_or_stale_sources_and_gaps(isolated):
    from netconsole.core.v2_integer_light_pack import DeviceChange, DeviceLightPack, encode_device_light_pack

    site = foundation.initialize_integer_site(isolated, 1)
    source = site.register_source("s")

    def body(sid=1, epoch=1, base=0):
        return encode_device_light_pack(DeviceLightPack(
            sid, source, epoch, base, base + 1, (DeviceChange(5, 0, "x"),),
        ))

    with pytest.raises(ValueError, match="unenrolled"):
        site.apply_device_light_pack(body(), source_id=source, generation_id=1)
    site.enroll_source_generation(source)
    with pytest.raises(ValueError, match="site or source"):
        site.apply_device_light_pack(body(sid=2), source_id=source, generation_id=1)
    with pytest.raises(ValueError, match="site or source"):
        site.apply_device_light_pack(body(), source_id=source + 1, generation_id=1)
    with pytest.raises(ValueError, match="accepted revision"):
        site.apply_device_light_pack(body(base=1), source_id=source, generation_id=1)
    site.enroll_source_generation(source)
    with pytest.raises(ValueError, match="inactive"):
        site.apply_device_light_pack(body(), source_id=source, generation_id=1)
    assert site.apply_device_light_pack(body(epoch=2), source_id=source, generation_id=2)


def test_pack_cannot_enroll_its_own_source_or_create_devices(isolated):
    from netconsole.core.v2_integer_light_pack import DeviceChange, DeviceLightPack, encode_device_light_pack

    site = foundation.initialize_integer_site(isolated, 1)
    source_id = 41
    data = encode_device_light_pack(DeviceLightPack(
        1, source_id, 1, 0, 1, (DeviceChange(7, 0, "untrusted"),),
    ))

    with pytest.raises(ValueError, match="unenrolled"):
        site.apply_device_light_pack(data, source_id=source_id, generation_id=1)

    with closing(sqlite3.connect(site.directory / "static.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM sources").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM source_generations").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM devices").fetchone() == (0,)


def test_static_snapshot_preserves_structure_and_leaves_other_domains_alone(isolated):
    import json

    one = foundation.initialize_integer_site(isolated, 1)
    two = foundation.initialize_integer_site(isolated, 2)
    line = one.register_organization("线路", "line")
    large_id = JSON_MAX_SAFE_ID + 1
    with closing(sqlite3.connect(one.directory / "static.sqlite3")) as db, db:
        db.execute(
            "INSERT INTO organizations(org_id,parent_org_id,kind,name) VALUES (?,?,?,?)",
            (large_id, line, "depot", "车辆段"),
        )
    ac = one.register_device("ac", kind="ac", org_id=large_id)
    fit = one.register_device("fit", kind="fit_ap", org_id=large_id)
    one.enroll_fit_ap(fit, ac)
    primary = one.register_management_address(ac, "PRIMARY", "192.0.2.1")
    backup = one.register_management_address(ac, "BACKUP", "192.0.2.2")
    port = one.register_port(ac, "p1")
    source = one.register_source("internal source not exported")
    one.bind_source_device(SourceDeviceKey(source, one.enroll_source_generation(source), 15), ac)
    assert one.retire_device(fit)
    two.register_device("other site not exported")
    before = {p: p.read_bytes() for p in one.directory.glob("*.sqlite3")}
    exported = one.export_static_snapshot()
    assert exported == foundation.IntegerSite(isolated, 1).export_static_snapshot()
    assert {p: p.read_bytes() for p in before} == before
    assert b"internal source not exported" not in exported
    assert b"other site not exported" not in exported
    assert json.loads(exported) == {
        "kind": "netconsole-v2-static-snapshot", "schema": 1, "site_id": 1,
        "records": {
            "organizations": [
                {"org_id": line, "parent_org_id": None, "kind": "line", "name": "线路"},
                {"org_id": str(large_id), "parent_org_id": line, "kind": "depot", "name": "车辆段"},
            ],
            "devices": [
                {"device_id": ac, "name": "ac", "kind": "ac", "org_id": str(large_id), "retired": False},
                {"device_id": fit, "name": "fit", "kind": "fit_ap", "org_id": str(large_id), "retired": True},
            ],
            "management_addresses": [
                {"address_id": primary, "device_id": ac, "role": "PRIMARY", "address": "192.0.2.1"},
                {"address_id": backup, "device_id": ac, "role": "BACKUP", "address": "192.0.2.2"},
            ],
            "ports": [{"port_id": port, "device_id": ac, "name": "p1"}],
            "fit_ap_ac": [{"fit_ap_id": fit, "ac_id": ac}],
        },
    }


def test_static_snapshot_refuses_exceeding_limits_instead_of_truncating(isolated, monkeypatch):
    site = foundation.initialize_integer_site(isolated, 1)
    site.register_device("d")
    site.register_organization("line", "line")
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_LIMIT", 1)
    with pytest.raises(ValueError, match="record limit"):
        site.export_static_snapshot()
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_LIMIT", 2)
    assert site.export_static_snapshot()
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_BYTES", 1)
    with pytest.raises(ValueError, match="byte limit"):
        site.export_static_snapshot()


def test_static_snapshot_does_not_mix_concurrent_commits(isolated, monkeypatch):
    import json

    site = foundation.initialize_integer_site(isolated, 1)
    device = site.register_device("before")
    site.register_management_address(device, "PRIMARY", "192.0.2.1")
    static = site.directory / "static.sqlite3"
    with closing(sqlite3.connect(static)) as db, db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    phases = []
    actual_open = foundation.IntegerSite._open

    def interleave(sql):
        if "FROM devices ORDER BY" not in sql or phases:
            return
        try:
            with closing(sqlite3.connect(static, timeout=1)) as writer, writer:
                writer.execute("UPDATE devices SET name='after'")
                writer.execute("UPDATE management_addresses SET address='192.0.2.2'")
        except sqlite3.Error as exc:
            phases.append(exc)
        else:
            phases.append("committed")

    def traced_open(self, store, *, writable=False):
        db = actual_open(self, store, writable=writable)
        db.set_trace_callback(interleave)
        return db

    monkeypatch.setattr(foundation.IntegerSite, "_open", traced_open)
    first = json.loads(site.export_static_snapshot())["records"]
    assert phases == ["committed"]
    assert first["devices"][0]["name"] == "before"
    assert first["management_addresses"][0]["address"] == "192.0.2.1"
    second = json.loads(site.export_static_snapshot())["records"]
    assert second["devices"][0]["name"] == "after"
    assert second["management_addresses"][0]["address"] == "192.0.2.2"


def test_first_static_import_reopens_same_ids_without_history_or_trust(isolated):
    origin = foundation.initialize_integer_site(isolated, 9)
    line = origin.register_organization("Line", "line")
    yard = origin.register_organization("Yard", "parking_yard", parent_id=line)
    ac = origin.register_device("Controller", kind="ac", org_id=yard)
    ap = origin.register_device("AP", kind="fit_ap", org_id=yard)
    origin.enroll_fit_ap(ap, ac)
    for role in ("PRIMARY", "BACKUP"):
        origin.register_management_address(ac, role, "192.0.2.10")
    origin.register_port(ac, "Uplink")
    assert origin.retire_device(ap)
    source = origin.register_source("not exported")
    key = SourceDeviceKey(source, origin.enroll_source_generation(source), 1)
    origin.bind_source_device(key, ac)
    with closing(sqlite3.connect(origin.directory / "history.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'not exported')",
            (ac,),
        )
    data = origin.export_static_snapshot()
    receiver = isolated.parent / "independent"
    receiver.mkdir()
    imported = foundation.initialize_integer_site_from_snapshot(receiver, 9, data)
    assert imported.directory != origin.directory
    assert foundation.IntegerSite(receiver, 9).export_static_snapshot() == data
    assert imported.device(ap) == (ap, "AP", True)
    assert imported.resolve_source_device(key) is None
    with closing(sqlite3.connect(imported.directory / "history.sqlite3")) as conn:
        assert conn.execute("SELECT count(*) FROM device_events").fetchone() == (0,)
    before = {p: p.read_bytes() for p in imported.directory.glob("*.sqlite3")}
    with pytest.raises(FileExistsError):
        foundation.initialize_integer_site_from_snapshot(receiver, 9, data)
    assert {p: p.read_bytes() for p in before} == before
    assert imported.register_device("new device") > max(ac, ap)


def test_invalid_first_import_never_claims_site_or_overwrites_existing(isolated):
    origin = foundation.initialize_integer_site(isolated, 10)
    origin.register_device("source")
    data = origin.export_static_snapshot()
    target = isolated.parent / "target"
    target.mkdir()
    with pytest.raises(ValueError):
        foundation.initialize_integer_site_from_snapshot(target, 9, data)
    with pytest.raises(ValueError):
        foundation.initialize_integer_site_from_snapshot(target, 10, b'{"legacy":true}')
    assert not list(target.iterdir())


@pytest.mark.parametrize("address", ["not-an-ip", "fe80::1%3", "2001:0DB8:0:0:0:0:0:1"])
def test_first_import_rejects_address_outside_registrars_canonical_form(isolated, address):
    import json

    origin = foundation.initialize_integer_site(isolated, 10)
    device = origin.register_device("device")
    origin.register_management_address(device, "PRIMARY", "2001:db8::1")
    packet = json.loads(origin.export_static_snapshot())
    packet["records"]["management_addresses"].append(
        {"address_id": 2, "device_id": device, "role": "PRIMARY", "address": address},
    )
    packet_bytes = json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    target = isolated.parent / "address-receiver"
    target.mkdir()

    with pytest.raises(ValueError, match="canonical unscoped IP address"):
        foundation.initialize_integer_site_from_snapshot(target, 10, packet_bytes)
    assert not list(target.iterdir())


def test_canonical_shared_address_survives_cold_import_for_distinct_devices_and_roles(isolated):
    import json

    origin = foundation.initialize_integer_site(isolated, 10)
    first = origin.register_device("first")
    second = origin.register_device("second")
    for device, role in ((first, "PRIMARY"), (first, "BACKUP"), (second, "PRIMARY")):
        origin.register_management_address(device, role, "2001:0DB8:0:0:0:0:0:1")
    origin.register_management_address(second, "BACKUP", "192.0.2.1")
    data = origin.export_static_snapshot()
    target = isolated.parent / "address-receiver"
    target.mkdir()

    foundation.initialize_integer_site_from_snapshot(target, 10, data)
    reopened = foundation.IntegerSite(target, 10)
    assert reopened.export_static_snapshot() == data
    records = json.loads(reopened.export_static_snapshot())["records"]["management_addresses"]
    assert [(row["device_id"], row["role"], row["address"]) for row in records] == [
        (first, "PRIMARY", "2001:db8::1"), (first, "BACKUP", "2001:db8::1"),
        (second, "PRIMARY", "2001:db8::1"), (second, "BACKUP", "192.0.2.1"),
    ]


def test_failed_static_insert_rolls_back_without_ready_marker(isolated, monkeypatch):
    origin = foundation.initialize_integer_site(isolated, 10)
    origin.register_device("source")
    data = origin.export_static_snapshot()
    target = isolated.parent / "target"
    target.mkdir()
    original = foundation.preflight_static_snapshot

    def invalid_write(*args, **kwargs):
        snapshot = original(*args, **kwargs)
        snapshot.records["devices"][0]["org_id"] = 999
        return snapshot

    monkeypatch.setattr(foundation, "preflight_static_snapshot", invalid_write)
    with pytest.raises(ValueError, match="references are inconsistent"):
        foundation.initialize_integer_site_from_snapshot(target, 10, data)
    partial = target / "10"
    assert not (partial / "ready").exists()
    with closing(sqlite3.connect(partial / "static.sqlite3")) as conn:
        assert conn.execute("SELECT count(*) FROM devices").fetchone() == (0,)
    with pytest.raises(ValueError, match="not initialized"):
        foundation.IntegerSite(target, 10).device(1)


def test_rail_snapshot_round_trip_preserves_station_and_ap_links(isolated):
    import json

    sender = foundation.initialize_integer_site(isolated, 12)
    line = sender.register_organization("Line", "line")
    a = sender.register_organization("One", "station", line)
    b = sender.register_organization("Two", "station", line)
    down = sender.register_rail_segment(b, a, "DOWN")
    up = sender.register_rail_segment(a, b, "UP")
    device = sender.register_device("Trackside AP", kind="fit_ap", org_id=a)
    sender.assign_fit_ap_segment(device, up)
    sender.assign_fit_ap_segment(device, down)
    with pytest.raises(ValueError, match="station endpoints"):
        sender.register_rail_segment(line, b, "UP")
    with pytest.raises(ValueError, match="only FIT-AP"):
        sender.assign_fit_ap_segment(sender.register_device("AC", kind="ac"), up)

    raw = sender.export_static_snapshot(include_rail=True)
    assert json.loads(sender.export_static_snapshot())["schema"] == 1
    package = json.loads(raw)
    assert package["schema"] == 2
    assert package["records"]["fit_ap_segments"] == [
        {"fit_ap_id": device, "segment_id": down}, {"fit_ap_id": device, "segment_id": up},
    ]
    other = isolated.parent / "receiver"
    other.mkdir()
    result = foundation.initialize_integer_site_from_snapshot(other, 12, raw)
    assert result.export_static_snapshot(include_rail=True) == raw
    assert result.register_rail_segment(a, b, "OTHER") > max(down, up)

    rejected = isolated.parent / "rejected"
    rejected.mkdir()
    package["records"]["rail_segments"][0]["from_org_id"] = line
    corrupt = json.dumps(package, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="station endpoints"):
        foundation.initialize_integer_site_from_snapshot(rejected, 12, corrupt)
    assert not (rejected / "12").exists()


def test_site_profile_snapshot_preserves_site_and_vehicle_identity(isolated):
    import json

    sender = foundation.initialize_integer_site(isolated, 17)
    line = sender.register_organization("Line", "line")
    depot = sender.register_organization("Home depot", "depot", line)
    yard = sender.register_organization("Parking", "parking_yard", line)
    with pytest.raises(ValueError, match="not been initialized"):
        sender.export_static_snapshot(include_site_profile=True)
    sender.register_site_profile("Demo site", line)
    first = sender.register_vehicle("001", home_org_id=depot)
    second = sender.register_vehicle("002", home_org_id=yard)
    with pytest.raises(ValueError, match="depot or a parking yard"):
        sender.register_vehicle("Not an assignment", home_org_id=line)
    with pytest.raises(ValueError, match="already exists"):
        sender.register_site_profile("Do not overwrite", line)
    pack = sender.export_static_snapshot(include_site_profile=True)
    body = json.loads(pack)
    assert body["schema"] == 3
    assert body["records"]["site_profile"] == [{"site_id": 17, "display_name": "Demo site", "line_org_id": line}]
    assert body["records"]["vehicles"] == [
        {"vehicle_id": first, "fleet_code": "001", "home_org_id": depot},
        {"vehicle_id": second, "fleet_code": "002", "home_org_id": yard},
    ]
    other = isolated.parent / "profile-receiver"
    other.mkdir()
    receiver = foundation.initialize_integer_site_from_snapshot(other, 17, pack)
    assert receiver.export_static_snapshot(include_site_profile=True) == pack
    assert receiver.register_vehicle("003") > second

    rejected = isolated.parent / "profile-reject"
    rejected.mkdir()
    body["records"]["site_profile"][0]["site_id"] = 18
    corrupt = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="own site identity"):
        foundation.initialize_integer_site_from_snapshot(rejected, 17, corrupt)
    assert not (rejected / "17").exists()


def test_prepared_syslog_settings_portably_persist_without_runtime_activation(isolated):
    import json

    sender = foundation.initialize_integer_site(isolated, 29)
    line = sender.register_organization("Line", "line")
    sender.register_site_profile("Preview site", line)
    with pytest.raises(ValueError, match="not been initialized"):
        sender.export_static_snapshot(include_collection_config=True)
    sender.set_syslog_settings()
    assert sender.read_syslog_settings() == {
        "site_id": 29, "bind_address": "0.0.0.0", "port": 514, "tcp_enabled": True, "udp_enabled": True,
    }
    sender.set_syslog_settings(bind_address="127.0.0.1", port=6514, udp_enabled=False)
    with pytest.raises(ValueError, match="enabled transport"):
        sender.set_syslog_settings(tcp_enabled=False, udp_enabled=False)
    with pytest.raises(ValueError, match="shared port"):
        sender.set_syslog_settings(port=True)
    pack = sender.export_static_snapshot(include_collection_config=True)
    assert json.loads(pack)["schema"] == 4
    receiver_root = isolated.parent / "config-receiver"
    receiver_root.mkdir()
    receiver = foundation.initialize_integer_site_from_snapshot(receiver_root, 29, pack)
    assert receiver.read_syslog_settings() == sender.read_syslog_settings()
    assert receiver.export_static_snapshot(include_collection_config=True) == pack
    assert json.loads(receiver.export_static_snapshot(include_site_profile=True))["schema"] == 3
    assert not list((receiver.directory / "raw").iterdir())
    with closing(receiver._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)

    wrong = isolated.parent / "config-reject"
    wrong.mkdir()
    body = json.loads(pack)
    body["records"]["syslog_settings"][0]["site_id"] = 28
    corrupt = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="own site identity"):
        foundation.initialize_integer_site_from_snapshot(wrong, 29, corrupt)
    assert not (wrong / "29").exists()


def test_persistent_snapshot_chunk_boundary_exact_canonical_bytes_and_budgets(isolated, monkeypatch):
    """The writer's independently compared SHA must not depend on chunk framing."""
    import json

    site = foundation.PersistentIntegerSite(isolated, 29)
    site.directory.mkdir()
    foundation._build_integer_site(site.directory, 29)
    big_id = JSON_MAX_SAFE_ID + 1
    ids = [*range(1, 513), big_id]
    orgs = [(1, None, "line", "线路 9"), (2, 1, "station", '站点 "A"'), (3, 1, "depot", "车辆段")]
    devices = [(i, f'设备 "{i}"', "ac" if i == 1 else "fit_ap", 2, int(i == 512)) for i in ids]
    addresses = [(i, i, "PRIMARY" if i % 2 else "BACKUP", f"10.9.{n//254}.{n%254+1}") for n, i in enumerate(ids)]
    ports = [(i, i, "GE1/0/1") for i in ids]
    ac_links = [(i, 1) for i in ids[1:]]
    segments = [(1, 2, 3, "UP")]
    ap_segments = [(big_id, 1)]
    profile = [(29, "杭州开发测试", 1)]
    vehicles = [(big_id, "T-001", 3)]
    settings = [(29, "0.0.0.0", 514, 1, 1)]
    tables = {
        "organizations": orgs, "devices": devices, "management_addresses": addresses,
        "ports": ports, "fit_ap_ac": ac_links, "rail_segments": segments,
        "fit_ap_segments": ap_segments, "site_profile": profile, "vehicles": vehicles,
        "syslog_settings": settings,
    }
    projections = (
        foundation._STATIC_EXPORT_PROJECTIONS + foundation._STATIC_RAIL_PROJECTIONS
        + foundation._STATIC_SITE_PROJECTIONS + foundation._STATIC_COLLECTION_PROJECTIONS
    )
    with closing(site._open("static", writable=True)) as db, db:
        for table, columns, _ in projections:
            db.executemany(
                f"INSERT INTO {table}({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                tables[table],
            )
    before = (site.directory / "static.sqlite3").read_bytes()

    def expected(schema, selected):
        records = {}
        for table, columns, integer_ids in selected:
            records[table] = []
            for row in tables[table]:
                item = dict(zip(columns, row, strict=True))
                for index in integer_ids:
                    if row[index] is not None:
                        item[columns[index]] = encode_id(row[index])
                if table == "devices":
                    item["retired"] = bool(item["retired"])
                if table == "syslog_settings":
                    item["tcp_enabled"] = bool(item["tcp_enabled"])
                    item["udp_enabled"] = bool(item["udp_enabled"])
                records[table].append(item)
        return json.dumps(
            dict(kind="netconsole-v2-static-snapshot", schema=schema, site_id=29, records=records),
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode()

    for schema, flags, tables_selected in (
        (1, {}, foundation._STATIC_EXPORT_PROJECTIONS),
        (2, dict(include_rail=True), foundation._STATIC_EXPORT_PROJECTIONS + foundation._STATIC_RAIL_PROJECTIONS),
        (3, dict(include_site_profile=True), projections[:-1]),
        (4, dict(include_collection_config=True), projections),
    ):
        assert site.export_static_snapshot(**flags) == expected(schema, tables_selected)

    exact = expected(4, projections)
    records = sum(len(rows) for rows in tables.values())
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_LIMIT", records)
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_BYTES", len(exact))
    assert site.export_static_snapshot(include_collection_config=True) == exact
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_LIMIT", records - 1)
    with pytest.raises(ValueError, match="record limit"):
        site.export_static_snapshot(include_collection_config=True)
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_LIMIT", records)
    monkeypatch.setattr(foundation, "_STATIC_EXPORT_BYTES", len(exact) - 1)
    with pytest.raises(ValueError, match="byte limit"):
        site.export_static_snapshot(include_collection_config=True)
    assert (site.directory / "static.sqlite3").read_bytes() == before


def test_ordinary_organization_exact_rename_preserves_ids_members_and_distinct_same_name(isolated):
    from contextlib import closing

    primary = foundation.initialize_integer_site(isolated, 61)
    other = foundation.initialize_integer_site(isolated, 62)
    line = primary.register_organization("Line", "line")
    depot = primary.register_organization("Depot", "depot", line)
    target = primary.register_organization("Station", "station", line)
    sibling = primary.register_organization("Other", "station", line)
    same_name = primary.register_organization("Station", "station", depot)
    child = primary.register_organization("Child", "other", target)
    device = primary.save_device("AP", kind="fit_ap", org_id=target, primary_address="192.0.2.1")
    other.register_organization("Other line", "line")
    other_before = other.export_static_snapshot()
    with pytest.raises(ValueError, match="duplicate"):
        primary.rename_organization(target, "Other", expected_name="Station", expected_kind="station", expected_parent_id=line)
    with pytest.raises(ValueError, match="metadata changed"):
        primary.rename_organization(target, "Renamed", expected_name="Station", expected_kind="station", expected_parent_id=depot)
    with pytest.raises(ValueError, match="metadata changed"):
        primary.rename_organization(target, "Renamed", expected_name="stale", expected_kind="station", expected_parent_id=line)
    assert primary.rename_organization(target, "Renamed", expected_name="Station", expected_kind="station", expected_parent_id=line) == target
    with pytest.raises(ValueError, match="metadata changed"):
        primary.rename_organization(target, "repeat", expected_name="Station", expected_kind="station", expected_parent_id=line)
    with closing(primary._open("static")) as db:
        assert db.execute("SELECT org_id,name,parent_org_id FROM organizations WHERE org_id IN (?,?,?,?) ORDER BY org_id",
                          (target,same_name,child,sibling)).fetchall()==[
            (target,"Renamed",line),(sibling,"Other",line),(same_name,"Station",depot),(child,"Child",target)]
        assert db.execute("SELECT device_id,org_id FROM devices").fetchall()==[(device,target)]
        assert db.execute("SELECT address_id,device_id,address FROM management_addresses").fetchall()==[(1,device,"192.0.2.1")]
    assert other.export_static_snapshot()==other_before


def test_ordinary_create_allocates_independent_device_and_address_ids_without_guessing_identity(isolated):
    site=foundation.initialize_integer_site(isolated,71)
    other=foundation.initialize_integer_site(isolated,72)
    org=site.register_organization("Actual org","line")
    elsewhere=site.register_organization("Same site other org","line")
    foreign_org=other.register_organization("Other site org","line")
    other.register_organization("Foreign org not in primary","station",foreign_org)
    other.register_organization("Another foreign org","station",foreign_org)
    before=other.export_static_snapshot()
    first=site.create_managed_device("Device",kind="switch",org_id=org,primary_address="2001:0DB8:0:0:0:0:0:1")
    assert first==1
    with pytest.raises(ValueError,match="identity already exists"):
        site.create_managed_device("Device",kind="switch",org_id=org,primary_address="2001:db8::1",backup_address="192.0.2.1")
    second=site.create_managed_device("Device",kind="switch",org_id=elsewhere,primary_address="2001:db8::1",backup_address="2001:db8::1")
    assert second==2
    third=site.create_managed_device("Different device",kind="switch",org_id=org,primary_address="2001:db8::1")
    assert third==3
    with pytest.raises(ValueError,match="organization does not exist"):
        site.create_managed_device("Wrong org",kind="switch",org_id=3,primary_address="192.0.2.6")
    for target in (None,"","bogus","0.0.0.0","::","255.255.255.255","239.0.0.1","ff02::1"):
        with pytest.raises(ValueError):
            site.create_managed_device("Invalid",kind="switch",org_id=org,primary_address=target)
    with pytest.raises(ValueError,match="usable"):
        site.create_managed_device("Bad backup",kind="switch",org_id=org,primary_address="192.0.2.6",backup_address="0.0.0.0")
    assert site.retire_device(first)
    with pytest.raises(ValueError,match="identity already exists"):
        site.create_managed_device("Device",kind="switch",org_id=org,primary_address="2001:db8::1")
    fourth=site.create_managed_device("New identity",kind="other",org_id=None,primary_address="192.0.2.6")
    assert fourth==4
    with closing(site._open("static")) as db:
        assert db.execute("SELECT device_id,retired FROM devices ORDER BY device_id").fetchall()==[(1,1),(2,0),(3,0),(4,0)]
        assert db.execute("SELECT address_id,device_id,role,address FROM management_addresses ORDER BY address_id").fetchall()==[
            (1,first,"PRIMARY","2001:db8::1"),
            (2,second,"PRIMARY","2001:db8::1"),(3,second,"BACKUP","2001:db8::1"),
            (4,third,"PRIMARY","2001:db8::1"),(5,fourth,"PRIMARY","192.0.2.6")]
        assert db.execute("SELECT count(*) FROM source_device_bindings").fetchone()==(0,)
    assert other.export_static_snapshot()==before


def test_managed_ac_retirement_refuses_current_ap_preserves_retired_relations(isolated):
    site=foundation.initialize_integer_site(isolated,1)
    ac=site.create_managed_device("ac",kind="ac",org_id=None,primary_address="192.0.2.1")
    ap=site.create_managed_device("ap",kind="fit_ap",org_id=None,primary_address="192.0.2.2")
    site.enroll_fit_ap(ap,ac)
    port=site.register_port(ac,"port1")
    with pytest.raises(ValueError,match="current FIT-AP"):
        site.retire_managed_device(ac)
    assert site.retire_managed_device(ap)
    assert site.retire_managed_device(ac)
    with site._open("static") as db:
        assert db.execute("SELECT fit_ap_id,ac_id FROM fit_ap_ac").fetchall()==[(ap,ac)]
        assert db.execute("SELECT port_id,device_id FROM ports").fetchall()==[(port,ac)]
        assert db.execute("SELECT device_id FROM management_addresses ORDER BY address_id").fetchall()==[(ac,),(ap,)]
    assert site.register_device("fresh") > ap
