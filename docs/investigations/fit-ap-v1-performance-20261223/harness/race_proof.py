"""Deterministic reproduction: one switch LLDP commit during AC identity build => AC resource run fails."""
import os, sys, shutil, json
from pathlib import Path

root = Path(sys.argv[1]).resolve()
work = root / "race"
shutil.rmtree(work, ignore_errors=True)
shutil.copytree(root / "data", work / "data")
os.environ.update(NETCONSOLE_DATA_ROOT=str(work / "data"), NETCONSOLE_RUNTIME_MODE="test",
                  NC_FAKE_SITE=str(root / "site_model.json"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nc_fake_hook  # noqa: F401

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.ap_identity import query_service
from netconsole.services.h3c_ac_collect_service import collect_h3c_ac_resources

paths = PathResolver()
database = Database(paths.site_db_path("demo"))
database.initialize()
devices = DeviceRepository(database).list(vendor="H3C")
ac = next(d for d in devices if d.device_type == "AC")
switch = next(d for d in devices if d.device_type == "SW")
facts = DeviceFactRepository(database)
neighbors = facts.list_lldp_neighbors(str(switch.device_uuid))
original = query_service.build_ap_identity_index

def run(inject: bool):
    def builder(*args, **kwargs):
        if inject:  # what a concurrent switch persist does while the AC branch builds the index
            facts.replace_lldp_neighbors(str(switch.device_uuid), [dict(n) for n in neighbors])
        return original(*args, **kwargs)
    query_service.build_ap_identity_index = builder
    result = collect_h3c_ac_resources(ac, "demo", repository=AcRepository(database),
                                      paths=paths, refresh_ac_overview=False)
    return {"concurrent_lldp_commit": inject, "success": result.success, "error": result.error_message,
            "fit_ap_rows_in_db": len(AcRepository(database).list_fit_ap_resources_with_metadata(str(ac.device_uuid))),
            "neighbors_rewritten": len(neighbors) if inject else 0}

for inject in (False, True):
    print(json.dumps(run(inject), ensure_ascii=False))
