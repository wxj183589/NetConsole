"""Explicit registered port addition. Existing published port names/IDs unchanged."""
import re
from contextlib import closing
from netconsole.core.v2_integer_identity import require_id,encode_id
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, _name
from netconsole.repositories.v2_persistent_device_batch import BatchScopeChanged
from netconsole.utils.interface_normalize import display_interface_name, normalize_interface_name


_HIGH_SPEED_PORT = re.compile(r"(?P<prefix>(?:25|40|100)ge)\s*(?P<path>[0-9]+(?:[/.:][0-9]+)*)")


def _port_identity(name: str) -> str:
    canonical = normalize_interface_name(name).casefold()
    # The display formatter also recognizes full high-speed Ethernet prefixes.
    # Match the complete port path before using its shortened form for identity.
    shortened = display_interface_name(canonical).casefold()
    high_speed_port = _HIGH_SPEED_PORT.fullmatch(shortened)
    if high_speed_port:
        return high_speed_port.group("prefix") + high_speed_port.group("path")
    return canonical


def _port_name(port_name):
    if type(port_name) is not str:
        raise ValueError("invalid concrete port name")
    name=_name(port_name)
    if any(ord(c)<32 or ord(c)==127 for c in name):
        raise ValueError("invalid concrete port name")
    canonical=_port_identity(name)
    if not canonical:
        raise ValueError("invalid concrete port name")
    return name, canonical


def add_registered_ports(site,device_id,expected_name,expected_kind,expected_org_id,port_names):
    device_id=require_id(device_id)
    if type(port_names) is not list or not 1<=len(port_names)<=100:
        raise ValueError("select 1 to 100 explicit port names")
    names=[_port_name(value) for value in port_names]
    if len({canonical for _,canonical in names})!=len(names):
        raise BatchScopeChanged("duplicate or recognized alias in selected ports")
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT name,kind,org_id,retired FROM devices WHERE device_id=?",(device_id,)).fetchone()!=(expected_name,expected_kind,expected_org_id,0):
            raise BatchScopeChanged("selected device metadata changed or retired")
        rows=db.execute("SELECT name FROM ports WHERE device_id=? ORDER BY port_id LIMIT 10001",(device_id,)).fetchall()
        if len(rows)+len(names)>10000:
            raise ValueError("port registration scope exceeds limit")
        existing={_port_identity(prior) for prior, in rows}
        if any(canonical in existing for _,canonical in names):
            raise BatchScopeChanged("registered port or recognized alias already exists")
        ports = []
        for name, _ in names:
            inserted = db.execute("INSERT INTO ports(device_id,name) VALUES (?,?)", (device_id, name))
            ports.append((require_id(inserted.lastrowid), name))
        if isinstance(site, PersistentIntegerSite):
            site._export_complete_static_snapshot(connection=db)
        return ports


def add_registered_port(site,device_id,expected_name,expected_kind,expected_org_id,port_name):
    return add_registered_ports(site,device_id,expected_name,expected_kind,expected_org_id,[port_name])[0][0]


def readback_registered_ports(site,device_id,ports):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        result=[]
        for port_id,name in ports:
            if db.execute("SELECT device_id,name FROM ports WHERE port_id=?",(port_id,)).fetchone()!=(device_id,name):
                raise BatchScopeChanged("port registration readback mismatch")
            result.append({"port_id":encode_id(port_id),"name":name})
    return {"device_id":encode_id(device_id),"ports":result}


def readback_registered_port(site,device_id,port_id,port_name):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        row=db.execute("SELECT device_id,name FROM ports WHERE port_id=?",(port_id,)).fetchone()
        if row!=(device_id,_name(port_name)):
            raise BatchScopeChanged("port registration readback mismatch")
    return {"device_id":encode_id(device_id),"port_id":encode_id(port_id),"name":row[1]}
