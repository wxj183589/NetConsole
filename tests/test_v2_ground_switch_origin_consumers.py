from contextlib import closing
import sqlite3

import pytest

from netconsole.backend.v2_product_collector_source_prepare import prepare_first_product_collector_source
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_integer_foundation import (
    _CONFIG_READ_RUNTIME_ORIGINS_DDL, _GROUND_SWITCH_DISPATCH_ORIGINS_DDL, initialize_integer_site,
)
from netconsole.repositories.v2_persistent_collector_source import FirstCollectorSource
from test_v2_integer_catalog import isolated  # noqa: F401
from test_v2_product_collector_source_prepare import source_fixture  # noqa: F401


def _seed_origin_tables(path, schema):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(_CONFIG_READ_RUNTIME_ORIGINS_DDL)
        if schema == "malformed":
            db.execute("CREATE TABLE ground_switch_dispatch_origins(value INTEGER) STRICT")
        else:
            db.execute(_GROUND_SWITCH_DISPATCH_ORIGINS_DDL)
        if schema == "indexed":
            db.execute("CREATE INDEX unexpected_switch_origin_index ON ground_switch_dispatch_origins(launch_id)")
        if schema == "triggered":
            db.execute("""CREATE TRIGGER unexpected_switch_origin_trigger BEFORE INSERT ON ground_switch_dispatch_origins
                          BEGIN SELECT RAISE(IGNORE); END""")
        if schema == "used":
            db.execute("INSERT INTO tasks(task_id,state) VALUES (1,'ADMITTED')")
            db.execute("INSERT INTO sessions(session_id,task_id,source_id,generation_id) VALUES (1,1,1,1)")
            db.execute("""INSERT INTO collection_admissions (
                              task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns
                          ) VALUES (1,1,'SWITCH_LLDP',1,1,11,13,'PRIMARY',1)""")
            db.execute(
                "INSERT INTO ground_switch_dispatch_origins VALUES (1,1,?,?,1,1,?,'SWITCH_LLDP',1,1,11,13,'PRIMARY','192.0.2.1')",
                ("a" * 32, "b" * 32, "c" * 32),
            )
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize(("schema", "error"), [
    ("empty", None),
    ("malformed", "unexpected optional native schema"),
    ("indexed", "unexpected optional native schema"),
    ("triggered", "verified closed V2 store"),
    ("used", "unused site"),
])
def test_first_source_checks_ground_switch_origin_alongside_config_origin(source_fixture, schema, error):
    fixture = source_fixture
    _seed_origin_tables(fixture.directory / "tasks.sqlite3", schema)
    stores = tuple(fixture.directory.glob("*.sqlite3"))
    before = {path: path.read_bytes() for path in stores}
    request = FirstCollectorSource("first source", 11, 4)

    if error is None:
        result = prepare_first_product_collector_source(fixture.operator, request, review=lambda *_: None, confirm=lambda: True)
        assert (result.source_id, result.generation_id) == (1, 1)
        stores = tuple(path for path in stores if path.name != "static.sqlite3")
    else:
        with pytest.raises(ValueError, match=error):
            prepare_first_product_collector_source(
                fixture.operator, request,
                review=lambda *_: pytest.fail("invalid origin storage reached operator confirmation"), confirm=lambda: True,
            )
    assert all(path.read_bytes() == before[path] for path in stores)
    assert not fixture.driver.handles


@pytest.mark.parametrize("schema", ["empty", "malformed", "indexed", "triggered", "used"])
def test_unused_address_correction_checks_ground_switch_origin_alongside_config_origin(isolated, schema):
    site = initialize_integer_site(isolated, 77)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.10")
    catalog = IntegerCatalog(site)
    original = catalog.get_device(device)
    _seed_origin_tables(site.directory / "tasks.sqlite3", schema)
    stores = tuple(site.directory.glob("*.sqlite3"))
    before = {path: path.read_bytes() for path in stores}
    correction = {"device_id": device, "primary_address": "192.0.2.11", "backup_address": None}

    if schema == "empty":
        assert site.save_device("corrected", kind="switch", **correction) == device
        address, = catalog.get_device(device).addresses.items
        assert (address.address_id, address.address) == (original.addresses.items[0].address_id, "192.0.2.11")
        stores = tuple(path for path in stores if path.name != "static.sqlite3")
    else:
        with pytest.raises(ValueError, match="no collection evidence"):
            site.save_device("must not change", kind="switch", **correction)
        assert catalog.get_device(device) == original
    assert all(path.read_bytes() == before[path] for path in stores)
