from contextlib import closing
import sqlite3

import pytest

from netconsole.backend.v2_product_collector_source_prepare import prepare_first_product_collector_source
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_integer_foundation import (
    _CONFIG_READ_RUNTIME_ORIGINS_DDL, _GROUND_SWITCH_AC_ROUND_BATCHES_DDL,
    _GROUND_SWITCH_CYCLE_ORIGINS_DDL, _GROUND_SWITCH_DISPATCH_ORIGINS_DDL, _GROUND_SWITCH_ROUND_MEMBERS_DDL,
    initialize_integer_site,
)
from netconsole.repositories.v2_persistent_collector_source import FirstCollectorSource
from test_v2_integer_catalog import isolated  # noqa: F401
from test_v2_product_collector_source_prepare import source_fixture  # noqa: F401


@pytest.fixture(params=["dispatch", "cycle", "ac-round", "round-members"])
def ground_origin(request):
    return request.param


def _seed_origin_tables(path, schema, ground_origin):
    table, ddl = {
        "dispatch": ("ground_switch_dispatch_origins", _GROUND_SWITCH_DISPATCH_ORIGINS_DDL),
        "cycle": ("ground_switch_cycle_origins", _GROUND_SWITCH_CYCLE_ORIGINS_DDL),
        "ac-round": ("ground_switch_ac_round_batches", _GROUND_SWITCH_AC_ROUND_BATCHES_DDL),
        "round-members": ("ground_switch_round_members", _GROUND_SWITCH_ROUND_MEMBERS_DDL),
    }[ground_origin]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(_CONFIG_READ_RUNTIME_ORIGINS_DDL)
        if ground_origin in {"ac-round", "round-members"}:
            db.execute(_GROUND_SWITCH_CYCLE_ORIGINS_DDL)
        if schema == "malformed":
            db.execute(f"CREATE TABLE {table}(value INTEGER) STRICT")
        else:
            db.execute(ddl)
        if schema == "indexed":
            db.execute(f"CREATE INDEX unexpected_switch_origin_index ON {table}(launch_id)")
        if schema == "triggered":
            db.execute(f"""CREATE TRIGGER unexpected_switch_origin_trigger BEFORE INSERT ON {table}
                           BEGIN SELECT RAISE(IGNORE); END""")
        if schema == "used" and ground_origin in {"cycle", "ac-round", "round-members"}:
            db.execute(
                "INSERT INTO ground_switch_cycle_origins VALUES(?,?,1,1,?,1,0,1,2)",
                ("a" * 32, "b" * 32, '[{"address":"192.0.2.1","address_id":13,"device_id":11,'
                 '"operation":"SWITCH_LLDP","role":"PRIMARY"}]'),
            )
            if ground_origin == "ac-round":
                db.execute("INSERT INTO ground_switch_ac_round_batches VALUES(?,?,1,?,?)",
                           ("a" * 32, "b" * 32, "c" * 64, "d" * 32))
            if ground_origin == "round-members":
                db.execute("INSERT INTO ground_switch_round_members VALUES(?,?,1,'[]')", ("a" * 32, "b" * 32))
        elif schema == "used":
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
def test_first_source_checks_ground_switch_origin_alongside_config_origin(source_fixture, schema, error, ground_origin):  # noqa: F811
    fixture = source_fixture
    _seed_origin_tables(fixture.directory / "tasks.sqlite3", schema, ground_origin)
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
def test_unused_address_correction_checks_ground_switch_origin_alongside_config_origin(isolated, schema, ground_origin):  # noqa: F811
    site = initialize_integer_site(isolated, 77)
    device = site.save_device("switch", kind="switch", primary_address="192.0.2.10")
    catalog = IntegerCatalog(site)
    original = catalog.get_device(device)
    _seed_origin_tables(site.directory / "tasks.sqlite3", schema, ground_origin)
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
