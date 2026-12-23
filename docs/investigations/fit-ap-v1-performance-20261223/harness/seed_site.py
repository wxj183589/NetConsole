"""Build a synthetic line-side site using the application's own persistence paths.

Usage: seed_site.py --root DIR --aps N [--acs 1] [--ports 20]

The seeded state is what one previous "trackside AP update" leaves behind:
switch facts come from the real switch collector + _persist_result, FIT-AP
resources from the real AC resource collector. FIT-AP optical is not seeded.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from threading import Event, Semaphore

HARNESS = Path(__file__).resolve().parent


def build_model(ap_count: int, ac_count: int, ports: int) -> dict:
    random.seed(20261222)
    switch_count = math.ceil(ap_count / ports)
    acs = {f"10.250.0.{k + 1}": {"name": f"AC-{k + 1}", "aps": []} for k in range(ac_count)}
    ac_ips = list(acs)
    switches, aps = {}, {}
    for s in range(switch_count):
        ip = f"10.200.{s // 200}.{s % 200 + 1}"
        switches[ip] = {
            "name": f"SW-S{s // 2 + 1:02d}-{s % 2 + 1}",
            "sysname": f"SW-S{s // 2 + 1:02d}-{s % 2 + 1}",
            "station": f"S{s // 2 + 1:02d}",
            "mac": f"bc5a-{s >> 8:04x}-{(s & 0xff) << 8 | 0x10:04x}",
            "ports": [],
        }
    sw_ips = list(switches)
    for i in range(ap_count):
        sw_ip = sw_ips[i // ports]
        port_no = i % ports + 1
        ap_ip = f"10.{100 + (i >> 16)}.{(i >> 8) & 0xff}.{i & 0xff}"
        ap = {
            "index": i,
            "name": f"AP-{switches[sw_ip]['station']}-{i + 1:05d}",
            "mac": f"4c6f-{(i >> 16) & 0xffff:04x}-{i & 0xffff:04x}",
            "ip": ap_ip,
            "serial": f"SN{i:010d}",
            "apid": i + 1,
            "switch_ip": sw_ip,
            "port_no": port_no,
            "rx": round(random.uniform(-14.0, -6.0), 2),
            "tx": round(random.uniform(-7.0, -5.0), 2),
        }
        aps[ap_ip] = ap
        switches[sw_ip]["ports"].append({
            "port_no": port_no, "ap_name": ap["name"], "ap_mac": ap["mac"],
            "sw_rx": round(random.uniform(-14.0, -6.0), 2),
            "sw_tx": round(random.uniform(-7.0, -5.0), 2),
        })
        acs[ac_ips[i % ac_count]]["aps"].append(ap)
    return {"acs": acs, "switches": switches, "aps": aps}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--aps", type=int, required=True)
    parser.add_argument("--acs", type=int, default=1)
    parser.add_argument("--ports", type=int, default=20)
    args = parser.parse_args()

    root = Path(args.root).resolve()
    data_root = root / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    model = build_model(args.aps, args.acs, args.ports)
    model_path = root / "site_model.json"
    model_path.write_text(json.dumps(model), encoding="utf-8")

    os.environ["NETCONSOLE_DATA_ROOT"] = str(data_root)
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
    os.environ["NC_FAKE_SITE"] = str(model_path)
    sys.path.insert(0, str(HARNESS))
    import nc_fake_hook  # noqa: F401  (installs the fake transport)

    from netconsole.core.database import Database
    from netconsole.core.paths import PathResolver
    from netconsole.models.device import Device
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.repositories.device_fact_repository import DeviceFactRepository
    from netconsole.repositories.device_group_repository import DeviceGroupRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.h3c_ac_collect_service import collect_h3c_ac_resources
    from netconsole.services.rail_transit import trackside_optical_collection as toc

    started = time.perf_counter()
    paths = PathResolver()
    database = Database(paths.site_db_path("demo"))
    database.initialize()
    repository = DeviceRepository(database)
    group = DeviceGroupRepository(database, "demo").create("车站")
    ac_repository = AcRepository(database)
    facts = DeviceFactRepository(database)

    ac_devices = []
    for ip, ac in model["acs"].items():
        ac_devices.append(repository.create(Device(
            name=ac["name"], device_type="AC", device_vendor="H3C", ip_address=ip,
            ssh_username="admin", ssh_password="fake-pass")))
    for ip, sw in model["switches"].items():
        device = repository.create(Device(
            name=sw["name"], system_name=sw["sysname"], device_type="SW", device_vendor="H3C",
            ip_address=ip, group_id=group.id, station=sw["station"],
            ssh_username="admin", ssh_password="fake-pass", mac_address=sw["mac"]))
        sw["device_uuid"] = str(device.device_uuid)
        facts.upsert_device_fact({"device_uuid": str(device.device_uuid), "sysname": sw["sysname"],
                                  "mac_address": sw["mac"], "serial_number": f"SWSN{ip}"})
    print(f"devices: {time.perf_counter() - started:.1f}s", flush=True)

    targets, _skipped = toc.build_station_switch_targets(repository, "demo", None)
    semaphore = Semaphore(1)
    for target in targets:
        result = toc._collect_one_target(
            target, paths.data_root / "seed_artifacts" / str(target.device_uuid), Event(),
            repository, paths, "demo", semaphore)
        assert result.success, result.error_message
        toc._persist_result(repository, ac_repository, result, site_name="demo")
    print(f"switch facts ({len(targets)}): {time.perf_counter() - started:.1f}s", flush=True)

    for ac_device in ac_devices:
        result = collect_h3c_ac_resources(ac_device, "demo", repository=ac_repository,
                                          paths=paths, refresh_ac_overview=False)
        assert result.success, result.error_message
    print(f"fit-ap resources: {time.perf_counter() - started:.1f}s", flush=True)
    from netconsole.core.settings import SettingsStore
    # Sandbox has < 20 GB free; keep the FIT-AP raw capture path active (default floor is 20 GB).
    SettingsStore(paths).set_value("diagnostic/raw_capture_min_free_gb", 1)
    print(json.dumps({"aps": args.aps, "switches": len(model["switches"]),
                      "resources": len(ac_repository.list_all_fit_ap_resources_with_metadata()),
                      "seed_seconds": round(time.perf_counter() - started, 1),
                      "db_bytes": database.path.stat().st_size}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
