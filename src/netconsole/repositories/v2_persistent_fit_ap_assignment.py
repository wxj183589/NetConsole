"""Explicit new association of existing native AP and AC identities."""
from contextlib import closing
from netconsole.core.v2_integer_identity import require_id,encode_id
from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged


def register_fit_ap_controller(site,ap_id,ap_name,ap_org,ac_id,ac_name,ac_org,ac_primary,ac_backup):
    ap_id,ac_id=require_id(ap_id),require_id(ac_id)
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT name,kind,org_id,retired FROM devices WHERE device_id=?",(ap_id,)).fetchone()!=(ap_name,"fit_ap",ap_org,0):
            raise BatchScopeChanged("selected FIT-AP identity changed or retired")
        if db.execute("""SELECT name,kind,org_id,retired,
            (SELECT address FROM management_addresses WHERE device_id=d.device_id AND role='PRIMARY' ORDER BY address_id LIMIT 1),
            (SELECT address FROM management_addresses WHERE device_id=d.device_id AND role='BACKUP' ORDER BY address_id LIMIT 1)
            FROM devices d WHERE device_id=?""",(ac_id,)).fetchone()!=(ac_name,"ac",ac_org,0,ac_primary,ac_backup):
            raise BatchScopeChanged("selected AC identity changed or retired")
        if db.execute("SELECT 1 FROM fit_ap_ac WHERE fit_ap_id=?",(ap_id,)).fetchone():
            raise BatchScopeChanged("FIT-AP already has a registered controller; no replacement allowed")
        db.execute("INSERT INTO fit_ap_ac(fit_ap_id,ac_id) VALUES (?,?)",(ap_id,ac_id))
        return ac_id


def readback_fit_ap_controller(site,ap_id,ac_id):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        row=db.execute("""SELECT ac.device_id,ac.name FROM fit_ap_ac f JOIN devices ac ON ac.device_id=f.ac_id
        JOIN devices ap ON ap.device_id=f.fit_ap_id
        WHERE f.fit_ap_id=? AND ac.kind='ac' AND ac.retired=0 AND ap.kind='fit_ap' AND ap.retired=0""",(ap_id,)).fetchone()
        if row is None or row[0]!=ac_id:raise BatchScopeChanged("FIT-AP controller readback mismatch")
    return {"device_id":encode_id(ap_id),"ac_id":encode_id(ac_id),"controller_name":row[1]}
