import json
from pathlib import Path

from netconsole.adapters.h3c.h3c_parser import H3CParser
from netconsole.core.database import Database
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.services.h3c_collect_service import _confirmed_lldp_inventory


def test_lldp_device_identity_and_replacement_across_reopen(tmp_path):
    db = Database(tmp_path / "devices.db")
    db.initialize()
    repo = DeviceFactRepository(db)
    with db.connect() as conn:
        for index in (1, 2):
            conn.execute(
                "INSERT INTO devices(device_uuid,name,primary_address,mac_address,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (f"peer-{index}", "duplicate", f"192.0.2.{index}", f"0011-2233-510{index}", "t", "t"),
            )
        conn.commit()
    for i in (1, 2):
        repo.upsert_device_fact({"device_uuid": f"peer-{i}", "serial_number": f"Serial-{i}"})
    fixtures = Path(__file__).parent / "fixtures" / "h3c"
    raw = [(fixtures / f"display_lldp_neighbor_information_{kind}.txt").read_text(encoding="utf-8")
           for kind in ("list", "verbose")]
    sample, = H3CParser().parse_lldp(*raw)
    repo.replace_lldp_neighbors("local", [sample], complete_snapshot=True)
    item, = repo.list_lldp_neighbors("local")
    assert item["neighbor_device_uuid"] == "peer-1"
    changed = dict(sample, neighbor_serial_number="SERIAL-1", chassis_type="local", chassis_id="new-local-id",
                   neighbor_mac="0011-2233-9900", neighbor_sysname="renamed", neighbor_ip="192.0.2.90",
                   neighbor_interface="GE1/0/4", system_description="new firmware")
    repo.replace_lldp_neighbors("local", [changed], complete_snapshot=True)
    repo = DeviceFactRepository(Database(db.path))
    item, = repo.list_lldp_neighbors("local")
    assert item["neighbor_present"] and item["neighbor_device_uuid"] == "peer-1"
    assert json.loads(item["previous_state_json"])["neighbor_sysname"] == sample["neighbor_sysname"]
    # Typed chassis binding survives restart with no serial in the next advertisement.
    changed.pop("neighbor_serial_number")
    repo.replace_lldp_neighbors("local", [changed], complete_snapshot=True)
    assert repo.list_lldp_neighbors("local")[0]["neighbor_device_uuid"] == "peer-1"
    conflict = dict(changed, neighbor_mac="0011-2233-5102")
    repo.replace_lldp_neighbors("local", [conflict], complete_snapshot=True)
    item, = repo.list_lldp_neighbors("local")
    assert item["neighbor_device_uuid"] is None
    with db.connect() as conn:
        assert [tuple(row) for row in conn.execute(
            "SELECT chassis_type, chassis_value, device_uuid FROM device_lldp_chassis_bindings "
            "WHERE chassis_type='local'"
        )] == [("local", "new-local-id", "peer-1")]
    repo = DeviceFactRepository(Database(db.path))
    repo.replace_lldp_neighbors("local", [conflict], complete_snapshot=True)
    assert repo.list_lldp_neighbors("local")[0]["neighbor_device_uuid"] is None
    repo.replace_lldp_neighbors("local", [changed], complete_snapshot=True)
    assert repo.list_lldp_neighbors("local")[0]["neighbor_device_uuid"] == "peer-1"
    other = dict(changed, chassis_type="mac", chassis_id="0011-2233-5102", neighbor_mac="0011-2233-5102")
    repo.replace_lldp_neighbors("local", [other], complete_snapshot=True)
    item, = repo.list_lldp_neighbors("local")
    assert item["neighbor_device_uuid"] == "peer-2" and item["neighbor_present"]
    peer_port2 = dict(other, neighbor_interface="GE1/0/7")
    repo.replace_lldp_neighbors("local", [other, peer_port2], complete_snapshot=True)
    repo.replace_lldp_neighbors("local", [peer_port2, other], complete_snapshot=True)
    assert {row["neighbor_interface"] for row in repo.list_lldp_neighbors("local") if row["neighbor_present"]} == {"GE1/0/4", "GE1/0/7"}


def test_only_counted_complete_lldp_output_authorizes_loss():
    row = {"local_interface": "GE1/0/3", "neighbor_mac": "0011-2233-5101"}
    assert _confirmed_lldp_inventory("Total neighbors: 1", [row])
    assert _confirmed_lldp_inventory("Total neighbors: 0", [])
    for raw in ("", "--More--\nTotal neighbors: 0", "Total neighbors: 2", "total neighbors: 1"):
        assert not _confirmed_lldp_inventory(raw, [])


def test_countless_comware_inventory_requires_a_complete_global_frame():
    samples = Path(__file__).parent / "fixtures" / "h3c" / "ac"
    for model in ("wa6522", "wa6624x"):
        capture = (samples / f"real_fit_ap_lldp_neighbor_{model}.txt").read_text(encoding="utf-8").strip()
        prompt = capture.split(">", 1)[0] + ">"
        framed = capture + "\n" + prompt
        rows = H3CParser().parse_lldp(capture)
        assert len(rows) == 1
        assert _confirmed_lldp_inventory(framed, rows)
        assert not _confirmed_lldp_inventory(framed, [dict(rows[0], local_interface="uncovered")])
        assert not _confirmed_lldp_inventory(framed.replace("Chassis ID :", "Read failed\nChassis ID :"), rows)
        assert not _confirmed_lldp_inventory(capture, rows)
        assert not _confirmed_lldp_inventory(capture + "\ntruncated row\n" + prompt, rows)
        assert not _confirmed_lldp_inventory(framed.replace("list", "list interface GE1/0/1"), rows)
        empty = capture.rsplit("\n", 1)[0] + "\n" + prompt
        assert _confirmed_lldp_inventory(empty, [])
