from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from netconsole.repositories import v2_integer_catalog as catalog
from netconsole.repositories import v2_integer_foundation as foundation


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    run = tmp_path / "_runs" / "integer-catalog" / "fixture"
    run.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    return run


def _seed(site: foundation.IntegerSite) -> None:
    line = site.register_organization("line", "line")
    station = site.register_organization("station", "station", line)
    for index in range(4):
        site.register_device(f"device-{index}", kind="switch", org_id=station)


def test_catalog_is_site_local_and_returns_exact_integer_keys(isolated):
    first = foundation.initialize_integer_site(isolated, 1)
    second = foundation.initialize_integer_site(isolated, 2)
    _seed(first)
    _seed(second)

    first_page = catalog.IntegerCatalog(first).list_devices(limit=2)
    second_page = catalog.IntegerCatalog(second).list_organizations()

    assert [item.device_id for item in first_page.items] == [1, 2]
    assert all(type(item.device_id) is int for item in first_page.items)
    assert all(item.org_id == 2 for item in first_page.items)
    assert [item.org_id for item in second_page.items] == [1, 2]
    assert second_page.items[1].parent_org_id == 1
    assert all(type(item.org_id) is int for item in second_page.items)


def test_catalog_uses_bounded_keyset_pages_and_keeps_retired_rows(isolated):
    site = foundation.initialize_integer_site(isolated, 7)
    _seed(site)
    site.retire_device(2)
    reader = catalog.IntegerCatalog(site)

    first = reader.list_devices(limit=2)
    second = reader.list_devices(after_id=first.next_cursor, limit=2)
    final = reader.list_devices(after_id=4, limit=2)

    assert first.has_more and first.next_cursor == 2
    assert [item.device_id for item in second.items] == [3, 4]
    assert second.items[0].retired is False
    assert not final.has_more and final.next_cursor is None and final.items == []


def test_catalog_kind_filter_runs_before_paging_and_combines_with_exact_search(isolated):
    site = foundation.initialize_integer_site(isolated, 73)
    site.register_device("same name", kind="switch")
    first_id = site.register_device("same name", kind="mr")
    ac_id = site.register_device("same name", kind="ac")
    second_id = site.register_device("same name", kind="mr")
    site.retire_device(second_id)
    reader = catalog.IntegerCatalog(site)
    first = reader.list_devices(kind="mr", limit=1)
    assert [row.device_id for row in first.items] == [first_id]
    assert first.has_more and first.next_cursor == first_id
    second = reader.find_devices(name_contains="same", kind="mr", after_id=first.next_cursor, limit=1)
    assert [row.device_id for row in second.items] == [second_id]
    assert second.items[0].retired
    assert not second.has_more and second.next_cursor is None
    assert reader.find_devices(exact_device_id=ac_id, kind="mr").items == []
    assert reader.find_devices(exact_device_id=first_id, kind="mr").items[0].device_id == first_id
    with pytest.raises(ValueError, match="device kind"):
        reader.list_devices(kind="MR")


def test_native_device_metadata_edit_preserves_address_ids_and_history(isolated):
    site = foundation.initialize_integer_site(isolated, 71)
    org = site.register_organization("station", "station")

    device_id = site.save_device(
        "switch-1", kind="switch", org_id=org,
        primary_address="192.0.2.10", backup_address=None,
    )
    detail = catalog.IntegerCatalog(site).get_device(device_id)
    assert detail is not None
    assert detail.device.org_id == org
    assert [(item.role, item.address) for item in detail.addresses.items] == [("PRIMARY", "192.0.2.10")]
    primary_id = detail.addresses.items[0].address_id

    with closing(site._open("history", writable=True)) as connection, connection:
        connection.execute(
            "INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,?,?,?)",
            (device_id, 1, 1, "inventory"),
        )
        connection.execute(
            "INSERT INTO quick_ping_test_samples_v1 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1, 1, 1, 1, 1, device_id, primary_id, "PRIMARY", "a" * 64,
             "2026-12-22T00:00:00Z", 0, 1, 1.0),
        )

    site.save_device(
        "switch-1-renamed", kind="switch", org_id=None, device_id=device_id,
    )
    updated = catalog.IntegerCatalog(site).get_device(device_id)
    assert updated is not None
    assert updated.device.name == "switch-1-renamed" and updated.device.org_id is None
    assert [(item.address_id, item.role, item.address) for item in updated.addresses.items] == [
        (primary_id, "PRIMARY", "192.0.2.10"),
    ]
    with closing(site._open("history")) as connection:
        assert connection.execute(
            "SELECT address_id FROM quick_ping_test_samples_v1 WHERE device_id = ?", (device_id,),
        ).fetchone() == (primary_id,)

    with pytest.raises(ValueError, match="no collection evidence"):
        site.save_device(
            "must not overwrite", kind="switch", org_id=None, device_id=device_id,
            primary_address="192.0.2.11", backup_address=None,
        )
    unchanged = catalog.IntegerCatalog(site).get_device(device_id)
    assert unchanged.device.name == "switch-1-renamed"
    assert [(item.address_id, item.role, item.address) for item in unchanged.addresses.items] == [
        (primary_id, "PRIMARY", "192.0.2.10"),
    ]
    with closing(site._open("history")) as connection:
        assert connection.execute(
            "SELECT address_id FROM quick_ping_test_samples_v1 WHERE device_id = ?", (device_id,),
        ).fetchone() == (primary_id,)

    with pytest.raises(ValueError, match="cannot be added, removed, or ambiguous"):
        site.save_device(
            "switch-1-renamed", kind="switch", org_id=None, device_id=device_id,
            primary_address=None, backup_address="2001:db8::10",
        )

    with pytest.raises(ValueError, match="concrete IP"):
        site.save_device("invalid", primary_address="not-an-ip")
    with pytest.raises(ValueError, match="organization"):
        site.save_device("invalid", org_id=999)



def test_native_device_edit_rejects_stale_metadata_and_address_snapshots(isolated):
    site = foundation.initialize_integer_site(isolated, 72)
    first = site.register_organization("first", "station")
    second = site.register_organization("second", "station")
    device_id = site.save_device("switch", kind="switch", org_id=first, primary_address="192.0.2.20")

    site.save_device("new name", kind="switch", org_id=first, device_id=device_id)
    with pytest.raises(foundation.DeviceEditConflict, match="metadata changed"):
        site.save_device(
            "stale name", kind="switch", org_id=second, device_id=device_id,
            expected_metadata=("switch", "switch", first),
        )
    current = catalog.IntegerCatalog(site).get_device(device_id)
    assert current is not None and current.device.name == "new name" and current.device.org_id == first

    with pytest.raises(foundation.DeviceEditConflict, match="addresses changed"):
        site.save_device(
            "new name", kind="switch", org_id=first, device_id=device_id,
            primary_address="192.0.2.21", backup_address=None,
            expected_metadata=("new name", "switch", first),
            expected_addresses=("192.0.2.19", None),
        )
    current = catalog.IntegerCatalog(site).get_device(device_id)
    assert current is not None and current.addresses.items[0].address == "192.0.2.20"


def test_organization_edit_rejects_stale_snapshot(isolated):
    site = foundation.initialize_integer_site(isolated, 74)
    line = site.register_organization("line", "line")
    first = site.register_organization("station", "station", line)
    second = site.register_organization("other", "station", line)
    site.update_organization(first, "renamed", line, expected_name="station", expected_kind="station", expected_parent_id=line)
    with pytest.raises(ValueError, match="metadata changed"):
        site.update_organization(first, "stale", second, expected_name="station", expected_kind="station", expected_parent_id=line)
    with closing(site._open("static")) as db:
        assert db.execute("SELECT name,parent_org_id FROM organizations WHERE org_id=?", (first,)).fetchone() == ("renamed", line)


def test_line_organization_cannot_be_moved_under_a_child(isolated):
    site = foundation.initialize_integer_site(isolated, 75)
    line = site.register_organization("line", "line")
    station = site.register_organization("station", "station", line)
    with pytest.raises(ValueError, match="line organization must remain a root"):
        site.update_organization(line, "line", station, expected_name="line", expected_kind="line", expected_parent_id=None)
    with closing(site._open("static")) as db:
        assert db.execute("SELECT parent_org_id FROM organizations WHERE org_id=?", (line,)).fetchone() == (None,)


def test_native_unused_address_correction_keeps_primary_backup_identity_separate(isolated):
    site = foundation.initialize_integer_site(isolated, 73)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.20", backup_address="192.0.2.20")
    before = catalog.IntegerCatalog(site).get_device(device)
    ids = {item.role: item.address_id for item in before.addresses.items}
    assert ids["PRIMARY"] != ids["BACKUP"]
    before_layers = {name: (site.directory / f"{name}.sqlite3").read_bytes() for name in ("dynamic", "tasks", "history")}
    assert site.save_device("renamed", kind="switch", device_id=device,
                            primary_address="2001:0DB8::1", backup_address="192.0.2.20") == device
    after = catalog.IntegerCatalog(site).get_device(device)
    assert [(item.address_id, item.role, item.address) for item in after.addresses.items] == [
        (ids["PRIMARY"], "PRIMARY", "2001:db8::1"), (ids["BACKUP"], "BACKUP", "192.0.2.20"),
    ]
    assert site.save_device("renamed", kind="switch", device_id=device,
                            primary_address="2001:db8::1", backup_address="192.0.2.21") == device
    reopened = catalog.IntegerCatalog(foundation.IntegerSite(isolated, 73)).get_device(device)
    assert [(item.address_id, item.role, item.address) for item in reopened.addresses.items] == [
        (ids["PRIMARY"], "PRIMARY", "2001:db8::1"), (ids["BACKUP"], "BACKUP", "192.0.2.21"),
    ]
    assert {name: (site.directory / f"{name}.sqlite3").read_bytes() for name in before_layers} == before_layers
    for invalid in ("not-an-ip", "2001:db8::1%eth0"):
        with pytest.raises(ValueError, match="concrete IP"):
            site.save_device("must not change", kind="switch", device_id=device,
                             primary_address=invalid, backup_address="192.0.2.42")
    with pytest.raises(ValueError, match="cannot be added, removed, or ambiguous"):
        site.save_device("must not change", kind="switch", device_id=device,
                         primary_address=None, backup_address="192.0.2.42")
    assert catalog.IntegerCatalog(site).get_device(device) == reopened


def test_address_correction_checks_current_collection_tables(isolated):
    site = foundation.initialize_integer_site(isolated, 75)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.10")
    address = catalog.IntegerCatalog(site).get_device(device).addresses.items[0].address_id

    with closing(site._open("tasks", writable=True)) as tasks, tasks:
        tasks.execute("INSERT INTO tasks(state) VALUES ('APPROVED')")
        task_id = tasks.execute("SELECT task_id FROM tasks").fetchone()[0]
        tasks.execute("INSERT INTO sessions(task_id) VALUES (?)", (task_id,))
        session_id = tasks.execute("SELECT session_id FROM sessions").fetchone()[0]
        tasks.execute(
            "INSERT INTO collection_admissions(task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (task_id, session_id, "SWITCH_PORT_INVENTORY", 1, 1, device, address, "PRIMARY", 1),
        )

    with pytest.raises(ValueError, match="no collection evidence"):
        site.save_device(
            "must not change", kind="switch", device_id=device,
            primary_address="192.0.2.11", backup_address=None,
        )
    assert catalog.IntegerCatalog(site).get_device(device).addresses.items[0].address_id == address


def test_organization_retirement_refuses_formal_heartbeat_current_evidence(isolated):
    site = foundation.initialize_integer_site(isolated, 76)
    line = site.register_organization("line", "line")
    station = site.register_organization("station", "station", line)
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute(
            "INSERT INTO heartbeat_current VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1, 1, "PRIMARY", 1, 1, 1, 1, "192.0.2.1", "2026-12-28T00:00:00Z",
             0, "REPLY", 1.0, 1000, "a" * 64),
        )

    with pytest.raises(ValueError, match="prior collection evidence"):
        site.retire_unused_organization(
            station, expected_name="station", expected_kind="station", expected_parent_id=line,
        )


def test_address_correction_checks_formal_mr_mesh_current_evidence(isolated):
    site = foundation.initialize_integer_site(isolated, 77)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.20")
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS mr_mesh_link_current (
            device_id INTEGER NOT NULL CHECK(device_id > 0),
            address_id INTEGER NOT NULL CHECK(address_id > 0),
            role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
            source_id INTEGER NOT NULL CHECK(source_id > 0),
            generation_id INTEGER NOT NULL CHECK(generation_id > 0),
            task_id INTEGER NOT NULL CHECK(task_id > 0),
            session_id INTEGER NOT NULL CHECK(session_id > 0),
            received_ns INTEGER NOT NULL CHECK(received_ns > 0),
            receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256) = 64),
            observations_json TEXT NOT NULL CHECK(length(observations_json) BETWEEN 2 AND 1048576),
            PRIMARY KEY(device_id,address_id,role)
        ) STRICT, WITHOUT ROWID""")

    assert site.save_device(
        "switch", kind="switch", device_id=device,
        primary_address="192.0.2.21", backup_address=None,
    ) == device

    with closing(site._open("static")) as db:
        address_id = db.execute(
            "SELECT address_id FROM management_addresses WHERE device_id=? AND role='PRIMARY'",
            (device,),
        ).fetchone()[0]
    with closing(site._open("dynamic", writable=True)) as db, db:
        db.execute(
            "INSERT INTO mr_mesh_link_current VALUES (?,?,?,?,?,?,?,?,?,?)",
            (device, address_id, "PRIMARY", 1, 1, 1, 1, 1, "a" * 64, "[]"),
        )

    with pytest.raises(ValueError, match="no collection evidence"):
        site.save_device(
            "switch", kind="switch", device_id=device,
            primary_address="192.0.2.22", backup_address=None,
        )


@pytest.mark.parametrize("store,table", [
    ("dynamic", "device_software_version_current"),
    ("dynamic", "heartbeat_current"),
    ("dynamic", "mr_mesh_link_current"),
    ("history", "device_software_version_facts"),
    ("history", "mr_mesh_link_observations"),
    ("history", "mr_mesh_switch_history_facts"),
    ("history", "mr_channel_busy_facts"),
    ("tasks", "ac_mesh_runtime_origins"),
])
def test_address_correction_checks_optional_collection_evidence_tables(isolated, store, table):
    site = foundation.initialize_integer_site(isolated, 76)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.10")
    address = catalog.IntegerCatalog(site).get_device(device).addresses.items[0].address_id

    with closing(site._open(store, writable=True)) as db, db:
        db.execute(f"DROP TABLE IF EXISTS {table}")
        db.execute(f"CREATE TABLE {table}(value INTEGER)")
        db.execute(f"INSERT INTO {table}(value) VALUES (1)")

    with pytest.raises(ValueError, match="no collection evidence"):
        site.save_device("must not change", kind="switch", device_id=device,
                         primary_address="192.0.2.11", backup_address=None)
    assert catalog.IntegerCatalog(site).get_device(device).addresses.items[0].address_id == address
    assert catalog.IntegerCatalog(site).get_device(device).addresses.items[0].address == "192.0.2.10"


@pytest.mark.parametrize("store,table", [
    ("dynamic", "device_software_version_current"),
    ("dynamic", "heartbeat_current"),
    ("dynamic", "mr_mesh_link_current"),
    ("history", "device_software_version_facts"),
    ("history", "mr_mesh_link_observations"),
    ("history", "mr_mesh_switch_history_facts"),
    ("history", "mr_channel_busy_facts"),
    ("tasks", "ac_mesh_runtime_origins"),
])
def test_address_correction_accepts_absent_optional_collection_evidence_tables(isolated, store, table):
    site = foundation.initialize_integer_site(isolated, 77)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.10")
    address = catalog.IntegerCatalog(site).get_device(device).addresses.items[0].address_id

    with closing(site._open(store, writable=True)) as db, db:
        db.execute(f"DROP TABLE IF EXISTS {table}")

    assert site.save_device("corrected", kind="switch", device_id=device,
                            primary_address="192.0.2.11", backup_address=None) == device
    updated = catalog.IntegerCatalog(site).get_device(device)
    assert updated.addresses.items[0].address_id == address
    assert updated.addresses.items[0].address == "192.0.2.11"


def test_address_correction_accepts_empty_ac_mesh_runtime_origin_table(isolated):
    from netconsole.repositories.v2_ac_mesh_runtime_origins import _DDL

    site = foundation.initialize_integer_site(isolated, 77)
    device = site.save_device("ac", kind="ac", primary_address="192.0.2.10")
    address = catalog.IntegerCatalog(site).get_device(device).addresses.items[0].address_id
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute(_DDL)
    assert site.save_device("corrected", kind="ac", device_id=device,
                            primary_address="192.0.2.11", backup_address=None) == device
    updated = catalog.IntegerCatalog(site).get_device(device).addresses.items[0]
    assert (updated.address_id, updated.address) == (address, "192.0.2.11")


@pytest.mark.parametrize("evidence", ["dynamic", "tasks", "history", "raw", "detached_archive", "binding", "unknown_schema"])
def test_address_correction_refuses_collection_or_unknown_evidence_without_touching_original(isolated, evidence):
    site = foundation.initialize_integer_site(isolated, 74)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.10")
    initial = catalog.IntegerCatalog(site).get_device(device)
    address_id = initial.addresses.items[0].address_id
    if evidence == "dynamic":
        with closing(site._open("dynamic", writable=True)) as db, db:
            db.execute("INSERT INTO switch_lldp_current VALUES (?,?,?,?,?,?,?,?)",
                       (1, device, address_id, 1, 1, 1, "a" * 64, "[]"))
    elif evidence == "tasks":
        with closing(site._open("tasks", writable=True)) as db, db:
            db.execute("INSERT INTO tasks(state) VALUES ('APPROVED')")
    elif evidence == "history":
        with closing(site._open("history", writable=True)) as db, db:
            db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,?,?,?)",
                       (device, 1, 1, "inventory"))
    elif evidence == "raw":
        (site.directory / "raw" / "unmapped.log").write_bytes(b"synthetic")
    elif evidence == "detached_archive":
        (site.directory / "archive" / "old-generation").mkdir()
    elif evidence == "binding":
        source = site.register_source("synthetic")
        generation = site.enroll_source_generation(source)
        site.bind_source_device(foundation.SourceDeviceKey(source, generation, 1), device)
    elif evidence == "unknown_schema":
        with closing(site._open("history", writable=True)) as db, db:
            db.execute("CREATE TABLE unknown_event(value INTEGER)")
    before = {path.relative_to(site.directory): path.read_bytes()
              for path in site.directory.rglob("*") if path.is_file()}
    with pytest.raises(ValueError, match="no collection evidence"):
        site.save_device("must not rename", kind="switch", device_id=device,
                         primary_address="192.0.2.11", backup_address=None)
    assert catalog.IntegerCatalog(site).get_device(device) == initial
    assert {path.relative_to(site.directory): path.read_bytes()
            for path in site.directory.rglob("*") if path.is_file()} == before
    # Identical address pair is not a correction; metadata remains available.
    assert site.save_device("metadata only", kind="switch", device_id=device,
                            primary_address="192.0.2.10", backup_address=None) == device
    assert catalog.IntegerCatalog(site).get_device(device).addresses.items == initial.addresses.items

def test_native_device_metadata_edit_preserves_multiple_addresses_and_retirement(isolated):
    site = foundation.initialize_integer_site(isolated, 72)
    org = site.register_organization("station", "station")
    device_id = site.save_device(
        "switch", kind="switch", org_id=org,
        primary_address="192.0.2.20", backup_address="2001:db8::20",
    )
    site.register_management_address(device_id, "PRIMARY", "192.0.2.21")
    site.register_management_address(device_id, "BACKUP", "2001:db8::21")
    before = catalog.IntegerCatalog(site).get_device(device_id)
    assert before is not None
    expected = [(item.address_id, item.role, item.address) for item in before.addresses.items]

    site.save_device("renamed", kind="switch", org_id=None, device_id=device_id)
    after = catalog.IntegerCatalog(site).get_device(device_id)
    assert after is not None
    assert [(item.address_id, item.role, item.address) for item in after.addresses.items] == expected

    site.retire_device(device_id)
    retired = catalog.IntegerCatalog(site).get_device(device_id)
    assert retired is not None and retired.device.retired
    assert [(item.address_id, item.role, item.address) for item in retired.addresses.items] == expected

    with pytest.raises(ValueError, match="retired V2 device"):
        site.save_device("nope", device_id=device_id)


def test_native_device_kind_change_refuses_existing_fit_ap_relation(isolated):
    site = foundation.initialize_integer_site(isolated, 73)
    fit_ap = site.save_device("fit-ap", kind="fit_ap")
    ac = site.save_device("ac", kind="ac")
    site.enroll_fit_ap(fit_ap, ac)

    with pytest.raises(ValueError, match="AC/FIT-AP relationship"):
        site.save_device("fit-ap", kind="switch", device_id=fit_ap)


def test_catalog_is_read_only_and_rejects_unbounded_or_nonpositive_cursors(isolated):
    site = foundation.initialize_integer_site(isolated, 8)
    _seed(site)
    path = Path(site.directory) / "static.sqlite3"
    before = path.read_bytes()
    reader = catalog.IntegerCatalog(site)

    assert reader.list_devices(limit=catalog.MAX_PAGE_SIZE).items
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match="positive SQLite integer"):
        reader.list_devices(after_id=0)
    with pytest.raises(ValueError, match="positive SQLite integer"):
        reader.list_devices(after_id=True)
    with pytest.raises(ValueError, match="page size"):
        reader.list_devices(limit=catalog.MAX_PAGE_SIZE + 1)
    with pytest.raises(ValueError, match="page size"):
        reader.list_organizations(limit=True)


def test_site_profile_reads_authoritative_display_name_and_line_id_without_writes(isolated):
    site = foundation.initialize_integer_site(isolated, 17)
    line = site.register_organization("line", "line")
    site.register_site_profile("Authoritative site", line)
    path = Path(site.directory) / "static.sqlite3"
    before = path.read_bytes()

    profile = catalog.IntegerCatalog(site).get_site_profile()

    assert profile == catalog.SiteProfileCatalogEntry(17, "Authoritative site", line)
    assert path.read_bytes() == before


def test_site_profile_is_explicitly_missing(isolated):
    site = foundation.initialize_integer_site(isolated, 18)

    assert catalog.IntegerCatalog(site).get_site_profile() is None


def test_device_search_uses_literal_keyset_pages_and_skips_exact_tail_read(isolated):
    site = foundation.initialize_integer_site(isolated, 9)
    first = site.register_device("Switch % exact")
    second = site.register_device("switch % 后续")
    site.register_device("switch ordinary")

    class CountingScope:
        def __init__(self, wrapped):
            self.wrapped = wrapped
            self.opens = 0

        def _open(self, store):
            self.opens += 1
            return self.wrapped._open(store)

    scope = CountingScope(site)
    reader = catalog.IntegerCatalog(scope)
    page = reader.find_devices(name_contains="SWITCH %", limit=1)
    assert [item.device_id for item in page.items] == [first]
    assert page.next_cursor == first and page.has_more
    next_page = reader.find_devices(name_contains="SWITCH %", after_id=first, limit=1)
    assert [item.device_id for item in next_page.items] == [second]
    assert not next_page.has_more

    exact = reader.find_devices(exact_device_id=second, limit=1)
    assert [item.device_id for item in exact.items] == [second]
    opens = scope.opens
    tail = reader.find_devices(exact_device_id=second, after_id=second, limit=1)
    assert tail == catalog.IntegerCatalogPage([], None, False)
    assert scope.opens == opens


def test_device_detail_scopes_relations_and_pages_to_selected_integer_site(isolated):
    site_a = foundation.initialize_integer_site(isolated, 41)
    site_b = foundation.initialize_integer_site(isolated, 42)
    for site, suffix, ip in ((site_a, "A", "192.0.2.12"), (site_b, "B", "192.0.2.22")):
        org = site.register_organization(f"station-{suffix}", "station")
        ap = site.register_device(f"ap-{suffix}", kind="fit_ap", org_id=org)
        ac = site.register_device(f"ac-{suffix}", kind="ac")
        assert (ap, ac) == (1, 2)
        site.enroll_fit_ap(ap, ac)
        site.register_management_address(ap, "PRIMARY", ip)
        site.register_management_address(ac, "PRIMARY", "192.0.2.30")
        site.register_management_address(ap, "BACKUP", "2001:db8::5")
        site.register_port(ap, f"port-1-{suffix}")
        site.register_port(ac, "ac-port")
        site.register_port(ap, f"port-2-{suffix}")
    site_a.retire_device(1)
    reader = catalog.IntegerCatalog(site_a)
    first = reader.get_device(1, limit=1)
    assert first is not None
    assert first.device == catalog.DeviceCatalogEntry(1, "ap-A", "fit_ap", 1, True)
    assert first.controller_id == 2
    assert first.addresses == catalog.IntegerCatalogPage(
        [catalog.ManagementAddressCatalogEntry(1, "PRIMARY", "192.0.2.12")], 1, True,
    )
    assert first.ports == catalog.IntegerCatalogPage([catalog.PortCatalogEntry(1, "port-1-A")], 1, True)

    next_page = reader.get_device(
        1, after_address_id=first.addresses.next_cursor, after_port_id=first.ports.next_cursor, limit=1,
    )
    assert next_page is not None
    assert next_page.addresses == catalog.IntegerCatalogPage(
        [catalog.ManagementAddressCatalogEntry(3, "BACKUP", "2001:db8::5")], None, False,
    )
    assert next_page.ports == catalog.IntegerCatalogPage([catalog.PortCatalogEntry(3, "port-2-A")], None, False)
    controller = reader.get_device(2)
    assert controller is not None and controller.controller_id is None
    assert reader.get_device(3) is None

    other = catalog.IntegerCatalog(site_b).get_device(1)
    assert other is not None and other.device.name == "ap-B" and not other.device.retired
    assert other.addresses.items[0].address == "192.0.2.22"
    assert other.ports.items[0].name == "port-1-B"


def test_organization_detail_reads_relations_from_one_site_snapshot(isolated):
    site_a = foundation.initialize_integer_site(isolated, 51)
    site_b = foundation.initialize_integer_site(isolated, 52)
    line_a = site_a.register_organization("line-A", "line")
    station_a = site_a.register_organization("station-A", "station", line_a)
    depot_a = site_a.register_organization("depot-A", "depot", station_a)
    yard_a = site_a.register_organization("yard-A", "parking_yard", station_a)
    first_device = site_a.register_device("switch-A-1", org_id=station_a)
    second_device = site_a.register_device("switch-A-2", org_id=station_a)
    site_a.retire_device(second_device)
    line_b = site_b.register_organization("line-B", "line")
    station_b = site_b.register_organization("station-B", "station", line_b)
    site_b.register_organization("depot-B", "depot", station_b)
    before = Path(site_a.directory / "static.sqlite3").read_bytes()

    reader = catalog.IntegerCatalog(site_a)
    first = reader.get_organization(station_a, limit=1)
    assert first == catalog.OrganizationCatalogDetail(
        organization=catalog.OrganizationCatalogEntry(station_a, line_a, "station", "station-A"),
        parent=catalog.OrganizationCatalogEntry(line_a, None, "line", "line-A"),
        children=catalog.IntegerCatalogPage(
            [catalog.OrganizationCatalogEntry(depot_a, station_a, "depot", "depot-A")], depot_a, True,
        ),
        devices=catalog.IntegerCatalogPage(
            [catalog.DeviceCatalogEntry(first_device, "switch-A-1", "other", station_a, False)], first_device, True,
        ),
    )

    second = reader.get_organization(
        station_a,
        after_child_id=first.children.next_cursor,
        after_device_id=first.devices.next_cursor,
        limit=1,
    )
    assert second is not None
    assert second.children == catalog.IntegerCatalogPage(
        [catalog.OrganizationCatalogEntry(yard_a, station_a, "parking_yard", "yard-A")], None, False,
    )
    assert second.devices == catalog.IntegerCatalogPage(
        [catalog.DeviceCatalogEntry(second_device, "switch-A-2", "other", station_a, True)], None, False,
    )
    assert reader.get_organization(999) is None
    other = catalog.IntegerCatalog(site_b).get_organization(station_b)
    assert other is not None and other.organization.name == "station-B"
    assert other.parent is not None and other.parent.name == "line-B"
    assert Path(site_a.directory / "static.sqlite3").read_bytes() == before


def test_organization_detail_reads_parent_with_one_bounded_join(isolated):
    site = foundation.initialize_integer_site(isolated, 53)
    line = site.register_organization("line", "line")
    station = site.register_organization("station", "station", line)
    site.register_organization("depot", "depot", station)
    device = site.register_device("switch", org_id=station)
    statements = []

    class TracingScope:
        def _open(self, store):
            connection = site._open(store)
            connection.set_trace_callback(statements.append)
            return connection

    result = catalog.IntegerCatalog(TracingScope()).get_organization(station, limit=1)

    assert result is not None
    assert result.organization == catalog.OrganizationCatalogEntry(station, line, "station", "station")
    assert result.parent == catalog.OrganizationCatalogEntry(line, None, "line", "line")
    assert result.children.items[0].name == "depot"
    assert result.devices.items[0].device_id == device
    selects = [statement for statement in statements if statement.lstrip().upper().startswith("SELECT ")]
    assert len(selects) == 3
    assert any("LEFT JOIN organizations AS p" in statement for statement in selects)


@pytest.mark.parametrize(
    "device_id,kwargs",
    [(False, {}), (1, {"limit": 501}), (1, {"after_address_id": 0}), (1, {"after_port_id": "1"})],
)
def test_device_detail_rejects_invalid_ids_and_unbounded_pages(isolated, device_id, kwargs):
    site = foundation.initialize_integer_site(isolated, 41)
    with pytest.raises(ValueError):
        catalog.IntegerCatalog(site).get_device(device_id, **kwargs)


def test_device_detail_reads_one_snapshot_during_concurrent_static_change(isolated, monkeypatch):
    site = foundation.initialize_integer_site(isolated, 41)
    device_id = site.register_device("before", kind="switch")
    site.register_port(device_id, "before-port")
    with closing(site._open("static", writable=True)) as db:
        with closing(db.execute("PRAGMA journal_mode=WAL")) as cursor:
            assert cursor.fetchone() == ("wal",)

    native_child_rows = catalog._child_rows
    writes = 0

    def insert_between_queries(connection, **kwargs):
        nonlocal writes
        if writes == 0:
            assert connection.in_transaction
            writes += 1
            with closing(site._open("static", writable=True)) as db, db:
                db.execute("UPDATE devices SET name = ? WHERE device_id = ?", ("after", device_id))
                db.execute("INSERT INTO ports (device_id, name) VALUES (?, ?)", (device_id, "after-port"))
                db.execute(
                    "INSERT INTO management_addresses (device_id, role, address) VALUES (?, ?, ?)",
                    (device_id, "PRIMARY", "192.0.2.12"),
                )
        return native_child_rows(connection, **kwargs)

    monkeypatch.setattr(catalog, "_child_rows", insert_between_queries)
    reader = catalog.IntegerCatalog(site)
    result = reader.get_device(device_id)
    assert result is not None and writes == 1
    assert result.device.name == "before"
    assert [port.name for port in result.ports.items] == ["before-port"]
    assert not result.addresses.items

    subsequent = reader.get_device(device_id)
    assert subsequent is not None and subsequent.device.name == "after"
    assert [port.name for port in subsequent.ports.items] == ["before-port", "after-port"]
    assert [entry.address for entry in subsequent.addresses.items] == ["192.0.2.12"]
