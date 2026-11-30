"""Create synthetic Phase 5.8.7 device archive data in a fresh test-run root."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import RuntimeMode, test_data_root_base, validate_data_root, write_data_environment
from netconsole.core.runtime_mode import DataEnvironmentInfo, DataEnvironmentMode
from netconsole.models.device import Device
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.site_manager import SiteManager

REPO = Path(__file__).resolve().parents[2]


def seed(test_root: Path, active: str, *, development_candidate: bool = False) -> dict[str, object]:
    base = test_data_root_base(REPO)
    root = validate_data_root(test_root, mode=RuntimeMode.TEST)
    if root.parent != base or root != test_root or root.exists():
        raise ValueError(f"Expected a fresh absolute run directory directly under {base}")
    root.mkdir(exist_ok=False)
    if development_candidate:
        write_data_environment(root, DataEnvironmentInfo(DataEnvironmentMode.DEVELOPMENT, created_from="phase587-device-archive-fixture"))
    paths = PathResolver(app_root=REPO, data_root=root)
    sites = SiteManager(paths)
    for suffix, total, selected, address in (("a", 33, 31, "192.0.2"), ("b", 4, 3, "198.51.100")):
        site = f"phase587-archive-{suffix}"
        label = suffix.upper()
        sites.create_site(site, display_name=f"Phase 5.8.7 Archive {label}", line_name="TEST")
        database = Database(paths.site_db_path(site))
        groups = DeviceGroupRepository(database, site)
        primary = groups.create(f"{label}-Primary")
        spare = groups.create(f"{label}-Spare")
        devices = DeviceRepository(database)
        for index in range(1, total + 1):
            devices.create(Device(
                name=f"{label}-Archive-{index:02}",
                primary_address=f"{address}.{index}",
                device_type="SW",
                group_id=primary.id if index <= selected else (spare.id if index < total else None),
            ))
    sites.switch_site(f"phase587-archive-{active}")
    return {"root": str(root), "active": f"phase587-archive-{active}", "sites": 2}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("test_root", type=Path)
    parser.add_argument("--active", choices=("a", "b"), default="a")
    parser.add_argument("--development-candidate", action="store_true", help="Seed a DEVELOPMENT marker for source Electron Site activation")
    args = parser.parse_args()
    print(json.dumps(seed(args.test_root, args.active, development_candidate=args.development_candidate)))


if __name__ == "__main__":
    main()
