"""Bounded port lookups in actual machine-transfer Static reconciliation."""
from contextlib import closing
import os
from statistics import median, quantiles
from time import perf_counter

from netconsole.application.rail_transit import v2_machine_transfer as transfer
from netconsole.repositories import v2_integer_foundation as foundation
from test_v2_machine_transfer import isolated, _resource  # noqa: F401


def test_multi_device_port_return_reconciliation(isolated):
    (isolated / "host").mkdir()
    receiver = foundation.initialize_integer_site(isolated / "host", 527)
    source = receiver.register_source("peer")
    generation = receiver.enroll_source_generation(source)
    bench = os.environ.get("NETCONSOLE_RETURN_PORT_BENCH") == "1"
    count, port_count = (16, 192) if bench else (3, 5)
    # Names intentionally repeat across devices. A port belonging to another
    # device must never be allowed to satisfy this device's existence check.
    resources = [_resource(device, f"Switch-{device}", "switch", f"192.0.2.{device}",
                 ports=[f"GigabitEthernet1/0/{port}" for port in range(port_count)])
                 for device in range(1, count + 1)]
    package = isolated / "return.zip"
    transfer.export_machine_return(package, site_id=527, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=resources, facts=[], raw={})
    first = transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
    assert first.imported
    assert len(first.device_bindings) == count

    def snapshot():
        body = []
        for domain in ("static", "dynamic", "tasks", "history"):
            with closing(receiver._open(domain)) as db:
                body.append(tuple(db.iterdump()))
        return body

    before = snapshot()
    ledger = transfer._ledger_path(receiver)
    ledger_before = ledger.read_bytes()
    with closing(receiver._open("static")) as db:
        assert db.execute("SELECT count(*) FROM ports").fetchone() == (count * port_count,)
    timings = []
    for _ in range(11 if bench else 1):
        start = perf_counter()
        replay = transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
        timings.append((perf_counter() - start) * 1000)
        assert not replay.imported and replay.device_bindings == first.device_bindings
        assert snapshot() == before and ledger.read_bytes() == ledger_before
    if bench:
        measured = timings[1:]
        print(f"PORT_RETURN_REPLAY count={count * port_count} P50={median(measured):.2f}ms "
              f"P95={quantiles(measured, n=100, method='inclusive')[94]:.2f}ms raw={measured}")

    else:
        first_host = dict(first.device_bindings)[1]
        second_host = dict(first.device_bindings)[2]
        missing_name = resources[0]["ports"][0]
        with closing(receiver._open("static", writable=True)) as db, db:
            db.execute("DELETE FROM ports WHERE device_id=? AND name=?", (first_host, missing_name))
        # A missing name for one device is still present on another device.
        # Only the missing edge is recreated; its counterpart is untouched.
        with closing(receiver._open("static")) as db:
            second_id = db.execute("SELECT port_id FROM ports WHERE device_id=? AND name=?",
                                   (second_host, missing_name)).fetchone()
        restored = transfer.import_machine_return(receiver, package, source_id=source, generation_id=generation)
        assert not restored.imported and restored.device_bindings == first.device_bindings
        with closing(receiver._open("static")) as db:
            assert db.execute("SELECT count(*) FROM ports").fetchone() == (count * port_count,)
            assert db.execute("SELECT port_id FROM ports WHERE device_id=? AND name=?",
                              (second_host, missing_name)).fetchone() == second_id
            assert db.execute("SELECT 1 FROM ports WHERE device_id=? AND name=?",
                              (first_host, missing_name)).fetchone() == (1,)
        assert ledger.read_bytes() == ledger_before
