"""Read back a quiescent, registered site against its per-site preparation receipt."""

import argparse
import json
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

from scripts.maintenance.restore_single_site import (
    candidate_record, checked_path, checked_site_relative, readonly, sqlite_check, verify,
)


def core_facts(path: Path) -> tuple[list[tuple], dict[str, int]]:
    with closing(readonly(path)) as db:
        identities = db.execute(
            "SELECT device_uuid, mac_address, device_type, device_vendor FROM devices ORDER BY device_uuid"
        ).fetchall()
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        business = ("devices", "ac_fit_ap_resources", "ac_fit_ap_radio_details", "fit_ap_lldp_current",
                    "device_lldp_neighbors", "optical_current", "ap_optical_treatment_events",
                    "rail_infra_node", "rail_ap_engineering", "rail_infra_ap_assignment")
        counts = {name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                  for name in business if name in tables}
    return identities, counts


def reconcile(task: Path, root: Path) -> dict:
    receipt = json.loads(checked_path(task / "prepared.json").read_bytes())
    record = receipt["site"]
    registered = candidate_record(root, record["site_id"])
    if registered != record:
        raise ValueError("Registered metadata differs from the verified site record")
    site = root / checked_site_relative(registered)
    verify(site, receipt["rows"])
    databases = archives = 0
    for name in receipt["rows"]:
        path = site / name
        if path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
            sqlite_check(path)
            databases += 1
        elif path.suffix.lower() == ".zip":
            with ZipFile(path) as archive:
                if archive.testzip() is not None:
                    raise ValueError(f"Archive CRC mismatch: {name}")
            archives += 1
    before_ids, before = core_facts(Path(receipt["source"]) / checked_site_relative(record) / "db/devices.db")
    after_ids, after = core_facts(site / "db/devices.db")
    if before_ids != after_ids or any(after.get(key) != count for key, count in before.items()):
        raise ValueError("Device identities or existing business table counts differ from the source")
    return {"site_id": record["site_id"], "registered_root": str(root), "verified_files": len(receipt["rows"]),
            "verified_databases": databases, "verified_zip_crc": archives, "before": before, "after": after,
            "device_identity_differences": 0, "path_relocation": receipt.get("path_relocation", {})}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    options = parser.parse_args()
    print(json.dumps(reconcile(checked_path(options.task), checked_path(options.root)), ensure_ascii=True))
