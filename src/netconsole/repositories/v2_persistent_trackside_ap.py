"""Bounded, read-only V2 trackside AP business projection from pinned integer stores.

A FIT-AP inventory is not proof of current network reachability. Report only
explicit Static links and current, independently published observations. No
legacy database, name guessing, planning dependency, or synthetic defaults.
"""
from collections import defaultdict
from contextlib import closing
import json
import math
import re
import sqlite3

from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.core.optical_rx_threshold import evaluate_optical_rx
from netconsole.repositories.v2_persistent_fit_ap_optical import _qualify as _qualify_optical
from netconsole.repositories.v2_persistent_switch_lldp import _qualify as _qualify_lldp
from netconsole.repositories.v2_persistent_switch_ports import (
    _CURRENT_COLUMNS as _SWITCH_PORT_COLUMNS, _qualify as _qualify_ports, _read_ports,
)
from netconsole.utils.interface_normalize import normalize_interface_name

_MAX_PAGE = 40
_MAX_EVIDENCE = 1000
_MAX_ADDRESSES = 512
_PROOF = re.compile(r"[a-f0-9]{64}")
_POWER = re.compile(r"[-+]?\d+(?:\.\d+)?")
_MAC = re.compile(r"(?:[a-fA-F0-9]{2}[:-]){5}[a-fA-F0-9]{2}|(?:[a-fA-F0-9]{4}[-.]){2}[a-fA-F0-9]{4}|[a-fA-F0-9]{12}")


_MAX_FILTER_SCAN = 10_000


class TracksideEvidenceScopeLimit(ValueError):
    """The requested evidence range exceeded bounded inventory traversal."""


def validate_trackside_ap_evidence_filters(optical_state, association_state, reported_query=None):
    if (optical_state is not None and optical_state not in {"observed", "rx_unavailable", "ambiguous", "not_observed", "unavailable"}
        or association_state is not None and association_state not in {"reported_ip_match", "ambiguous", "not_observed", "unavailable"}):
        raise ValueError("invalid trackside AP evidence filter")
    if reported_query is not None and (type(reported_query) is not str or not 1 <= len(reported_query) <= 200
            or reported_query.strip() != reported_query or any(ord(char) < 32 for char in reported_query)):
        raise ValueError("invalid trackside AP reported query")


def validate_trackside_ap_rx_evaluation(rx_threshold_dbm, optical_anomaly_only):
    if (type(optical_anomaly_only) is not bool
            or optical_anomaly_only and rx_threshold_dbm is None
            or rx_threshold_dbm is not None and (type(rx_threshold_dbm) not in (int,float)
                or not math.isfinite(rx_threshold_dbm))):
        raise ValueError("invalid explicit AP optical threshold")


def matches_trackside_ap_evidence(row, optical_state, association_state, reported_query=None, optical_anomaly_only=False):
    if not ((optical_state is None or row["ap_optical_state"] == optical_state)
            and (association_state is None or row["association_state"] == association_state)):
        return False
    if optical_anomaly_only and "abnormal" not in (row["switch_optical_status"],row["ap_optical_status"]):
        return False
    if reported_query is None:
        return True
    if row["association_state"] != "reported_ip_match":
        return False
    if _MAC.fullmatch(reported_query):
        mac = row["ap_mac"]
        return isinstance(mac, str) and re.sub(r"[-:.]", "", mac).lower() == re.sub(r"[-:.]", "", reported_query).lower()
    return any(isinstance(row[key], str) and reported_query.lower() in row[key].lower()
               for key in ("device_name", "interface_name", "ap_mac"))



def _placeholders(values) -> str:
    return ",".join("?" for _ in values)


def _bounded(cursor, limit):
    rows = cursor.fetchmany(limit + 1)
    if len(rows) > limit:
        raise ValueError("trackside AP observation scope exceeds bounded read")
    return rows


def _latest_bindings(static, ids):
    bindings = set()
    ids = sorted(ids)
    for start in range(0, len(ids), 128):
        part = ids[start:start + 128]
        bindings.update(_bounded(static.execute(
            f"""SELECT DISTINCT b.device_id,b.source_id,b.generation_id
                FROM source_device_bindings b JOIN sources USING(source_id)
                WHERE b.device_id IN ({_placeholders(part)})
                  AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
                LIMIT ?""", (*part, _MAX_EVIDENCE + 1),
        ), _MAX_EVIDENCE))
        if len(bindings) > _MAX_EVIDENCE:
            raise ValueError("trackside AP binding scope exceeds bounded read")
    return bindings


def _current_devices(static, ids):
    devices = {}
    ids = sorted(ids)
    for start in range(0, len(ids), 128):
        part = ids[start:start + 128]
        devices.update((row[0], (row[1], row[2])) for row in static.execute(
            f"""SELECT device_id,name,kind FROM devices WHERE retired=0 AND device_id IN ({_placeholders(part)})""",
            part,
        ))
    return devices


def _approved_addresses(static, ids):
    result = {}
    ids = sorted(ids)
    for start in range(0, len(ids), 128):
        part = ids[start:start + 128]
        result.update(((row[0], row[1]), row[2]) for row in _bounded(static.execute(
            f"""SELECT device_id,address_id,address FROM management_addresses
                WHERE device_id IN ({_placeholders(part)}) LIMIT ?""",
            (*part, _MAX_EVIDENCE + 1),
        ), _MAX_EVIDENCE))
        if len(result) > _MAX_EVIDENCE:
            raise ValueError("trackside AP address scope exceeds bounded read")
    return result


def _confirmed_switch_vendors(static, candidates, ambiguous):
    """Read one Static batch for the exact observed switches only.

    Metadata is independent of Dynamic evidence. Invalid optional metadata is
    not allowed to erase otherwise valid LLDP/optical observations.
    """
    from netconsole.repositories.v2_persistent_device_metadata import _table, _text
    ids = sorted({next(iter(matches))[0] for ap,matches in candidates.items()
                  if ap not in ambiguous and len(matches)==1})
    if not ids:
        return {}
    try:
        if not _table(static):
            return {}
        result = {}
        for switch, vendor, source, updated in static.execute(
            f"SELECT device_id,vendor,source,updated_at_ns FROM device_metadata WHERE device_id IN ({_placeholders(ids)})",
            ids,
        ):
            try:
                vendor = _text(vendor)
                if vendor is not None and source == "USER_CONFIRMED":
                    result[switch] = vendor, str(require_id(updated))
            except ValueError:
                continue
        return result
    except (OSError, ValueError, sqlite3.DatabaseError):
        return {}


_PORT_INDEX_MAX_ENTRIES=128
_PORT_INDEX_MAX_PORTS=4096
_PORT_INDEX_MAX_BYTES=2*1024*1024


def _index_switch_ports(raw):
    # Always run full existing canonical JSON/size validation, then retain
    # only the fields used in the actual trackside projection. Alias collisions
    # remain ambiguous, exactly as multiple normalized matches were before.
    ports=_read_ports(raw)
    index={}
    for port in ports:
        interface=normalize_interface_name(port["interface_name"]).casefold()
        if interface in index:
            index[interface]=None
        else:
            index[interface]=(port.get("neighbor_ip"),port.get("neighbor_mac"),port.get("link_status"),
                              port.get("rx_power"),port.get("status"))
    return index,len(ports)


class _SwitchPortProjectionIndex:
    """Bounded transient index, private to one pinned Dynamic read snapshot.

    Same (device,address) uniquely identifies one row throughout its read
    transaction. Retain exact source/generation/time/digest as part of its
    key, never share across requests, and fall back to per-page parsing if
    indexing more observations would exceed any limit.
    """
    def __init__(self):
        self.entries={}
        self.raw_bytes=0
        self.port_count=0

    def get(self,row):
        identity=row[:6]
        if identity in self.entries:
            return self.entries[identity]
        index,count=_index_switch_ports(row[6])
        raw=row[6]
        raw_bytes=len(raw.encode("utf-8")) if isinstance(raw,str) else len(raw)
        if (len(self.entries)<_PORT_INDEX_MAX_ENTRIES and self.raw_bytes+raw_bytes<=_PORT_INDEX_MAX_BYTES
            and self.port_count+count<=_PORT_INDEX_MAX_PORTS):
            self.entries[identity]=index
            self.raw_bytes+=raw_bytes
            self.port_count+=count
        return index


def _switch_port_evidence(dynamic, site_id, candidates, ambiguous, is_current_switch, *,port_index=None):
    """Read only the exact LLDP-selected switch addresses, never a site-wide port scan.

    Port Current is independent of LLDP. Do not attach an older observation to
    a newer neighbor relation, or an observation that explicitly reports a
    different peer. The port's physical link and Rx are not AP reachability.
    """
    targets = {}
    for ap, matches in candidates.items():
        if ap in ambiguous or len(matches) != 1:
            continue
        (switch, interface, mac), (stamp, peer, address) = next(iter(matches.items()))
        if address is not None:
            targets.setdefault((switch, address), []).append((ap, interface, mac, stamp, peer))
    if not targets:
        return {}

    _qualify_ports(dynamic, site_id, "switch_port_current", _SWITCH_PORT_COLUMNS, "dynamic")
    pairs = sorted(targets)
    rows = _bounded(dynamic.execute(
        f"""SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json
            FROM switch_port_current
            WHERE (device_id,address_id) IN ({','.join('(?,?)' for _ in pairs)})""",
        tuple(value for pair in pairs for value in pair),
    ), len(pairs))
    result = {}
    for row in rows:
        if not is_current_switch(row):
            continue
        # Page-specific admission/provenance still checked above, even if
        # this immutable row was already validated/indexed in this snapshot.
        by_interface=port_index.get(row) if port_index is not None else _index_switch_ports(row[6])[0]
        for ap, interface, mac, lldp_stamp, peer in targets[row[:2]]:
            port=by_interface.get(normalize_interface_name(interface).casefold())
            if port is None or row[4] < lldp_stamp:
                continue
            reported_ip,reported_mac,link,raw_rx,status=port
            if reported_ip and reported_ip != peer.get("neighbor_ip"):
                continue
            if reported_mac and mac and (
                not _MAC.fullmatch(reported_mac) or not _MAC.fullmatch(mac)
                or re.sub(r"[^0-9a-f]", "", reported_mac.lower()) != re.sub(r"[^0-9a-f]", "", mac.lower())
            ):
                continue
            if link not in {"UP", "DOWN", "ADM", "STBY"}:
                link = None
            rx = float(raw_rx) if (
                type(raw_rx) is str and _POWER.fullmatch(raw_rx)
                and status != "no_module"
            ) else None
            if rx is not None and not math.isfinite(rx):
                rx = None
            if link is not None or rx is not None:
                result[ap] = row[4], link, rx
    return result


def _page_addresses(static,page):
    ids=tuple(row[0] for row in page)
    return _bounded(static.execute(
        f"""SELECT device_id,address_id,address FROM management_addresses
            WHERE device_id IN ({_placeholders(ids)}) LIMIT ?""", (*ids, _MAX_ADDRESSES + 1),
    ), _MAX_ADDRESSES) if ids else []


def _zero_switch_rows(dynamic):
    return _bounded(dynamic.execute(
        """SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence
           FROM switch_lldp_current WHERE neighbors_json='[]' LIMIT ?""", (_MAX_EVIDENCE + 1,),
    ), _MAX_EVIDENCE)


def _read_current(static, dynamic, site_id, page, *, page_addresses=None, matching=None, zero=None,qualified=False,port_index=None):
    if not qualified:
        _qualify_lldp(dynamic, site_id)
        _qualify_optical(dynamic, site_id)
    ids=tuple(row[0] for row in page)
    if page_addresses is None:page_addresses=_page_addresses(static,page)
    ips = sorted({row[2] for row in page_addresses})
    owners = defaultdict(set)
    if ips:
        for ip, device in _bounded(static.execute(
            f"""SELECT DISTINCT a.address,d.device_id FROM management_addresses a JOIN devices d USING(device_id)
                WHERE d.retired=0 AND a.address IN ({_placeholders(ips)}) LIMIT ?""",
            (*ips, _MAX_EVIDENCE + 1),
        ), _MAX_EVIDENCE):
            owners[ip].add(device)
        if matching is None:
            matching = _bounded(dynamic.execute(
                f"""SELECT l.device_id,l.address_id,l.source_id,l.generation_id,l.observed_at_ns,l.evidence,j.value
                    FROM switch_lldp_current l, json_each(l.neighbors_json) j
                    WHERE json_extract(j.value,'$.neighbor_ip') IN ({_placeholders(ips)}) LIMIT ?""",
                (*ips, _MAX_EVIDENCE + 1),
            ), _MAX_EVIDENCE)
    elif matching is None:
        matching=[]
    if zero is None:zero=_zero_switch_rows(dynamic)
    optical = _bounded(dynamic.execute(
        f"""SELECT fit_ap_id,address_id,interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,evidence
            FROM fit_ap_optical_current WHERE fit_ap_id IN ({_placeholders(ids)}) LIMIT ?""",
        (*ids, _MAX_EVIDENCE + 1),
    ), _MAX_EVIDENCE) if ids else []

    switch_ids = {r[0] for r in matching + zero}
    ac_ids = {row[3] for row in optical}
    devices = _current_devices(static, {*ids, *switch_ids, *ac_ids})
    addresses = _approved_addresses(static, set(ids) | switch_ids)
    bindings = _latest_bindings(static, {*ids, *switch_ids, *ac_ids})
    page_ac = {row[0]: row[3] for row in page}

    def is_current_switch(row):
        switch, address, source, generation, stamp, proof = row[:6]
        require_id(stamp)
        if type(proof) is not str or not _PROOF.fullmatch(proof):
            raise ValueError("invalid stored LLDP observation proof")
        return (
            devices.get(switch, (None, None))[1] == "switch"
            and (switch, address) in addresses and (switch, source, generation) in bindings
        )

    candidates = defaultdict(dict)
    ambiguous = set()
    for row in matching:
        if not is_current_switch(row):
            continue
        peer = json.loads(row[6])
        if (
            type(peer) is not dict or set(peer) - {"neighbor_ip", "neighbor_mac", "neighbor_interface", "neighbor_sysname", "local_interface"}
            or any(value is not None and type(value) is not str for value in peer.values())
            or not peer.get("local_interface")
        ):
            raise ValueError("invalid stored LLDP neighbor evidence")
        ip = peer.get("neighbor_ip")
        matched = owners.get(ip, set())
        if len(matched) != 1:
            ambiguous.update(matched.intersection(ids))
            continue
        ap = next(iter(matched))
        if ap not in ids:
            continue
        # Multiple management interfaces of the same switch may report the
        # same port. They agree only if the reported MAC also agrees.
        key = row[0], peer["local_interface"], peer.get("neighbor_mac")
        old = candidates[ap].get(key)
        if old is None or row[4] > old[0]:
            candidates[ap][key] = row[4], peer, row[1]
        elif row[4] == old[0] and old[2] != row[1]:
            # The same port/MAC remains an unambiguous association; equally
            # recent evidence from different management addresses does not
            # identify one exact LLDP snapshot to drill down into.
            candidates[ap][key] = old[0], old[1], None

    reported_optical = defaultdict(list)
    for ap, address, interface, ac, source, generation, stamp, rx, tx, proof in optical:
        require_id(stamp)
        if (
            type(proof) is not str or not _PROOF.fullmatch(proof)
            or rx is not None and (type(rx) not in (int, float) or not math.isfinite(rx))
            or tx is not None and (type(tx) not in (int, float) or not math.isfinite(tx))
        ):
            raise ValueError("invalid stored AP optical observation")
        if (
            page_ac[ap] == ac and devices.get(ac, (None, None))[1] == "ac"
            and (ap, address) in addresses and (ap, source, generation) in bindings and (ac, source, generation) in bindings
        ):
            reported_optical[ap].append((stamp, rx))
    try:
        switch_ports = _switch_port_evidence(dynamic, site_id, candidates, ambiguous, is_current_switch,port_index=port_index)
    except (OSError, ValueError, sqlite3.DatabaseError):
        # An unavailable port snapshot does not invalidate separate LLDP and
        # AP optical observations.
        switch_ports = {}
    return devices, candidates, ambiguous, reported_optical, len([row for row in zero if is_current_switch(row)]), switch_ports


def _validate_inventory_filters(ap_name: str | None, station: str | None, station_id: int | None,
                                organization_id: int | None = None, include_descendants: bool = False) -> None:
    if station_id is not None:
        require_id(station_id)
        if station is not None:
            raise ValueError("station name and identity cannot both filter inventory")
    if type(include_descendants) is not bool or include_descendants and organization_id is None:
        raise ValueError("trackside AP descendants require exact organization")
    if organization_id is not None:
        require_id(organization_id)
        if station is not None or station_id is not None:
            raise ValueError("organization and station filters cannot both apply")
    for value in (ap_name, station):
        if value is not None and (
            type(value) is not str or not value or len(value) > 200
            or value != value.strip() or any(ord(char) < 32 for char in value)
        ):
            raise ValueError("invalid trackside AP inventory filter")


def read_trackside_ap_inventory_summary(
    site, *, ap_name: str | None = None, station: str | None = None, station_id: int | None = None,
    organization_id: int | None = None, include_descendants: bool = False,
) -> dict:
    """Filtered Static resource counts, not online status or inferred reachability."""
    if not site.active():
        raise ValueError("invalid active trackside AP summary scope")
    _validate_inventory_filters(ap_name, station, station_id, organization_id, include_descendants)
    with closing(site._open("static")) as static:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        total, planned, grouped, linked = static.execute(
            """WITH RECURSIVE selected_orgs(org_id) AS (
                   SELECT org_id FROM organizations WHERE org_id=?
                   UNION
                   SELECT child.org_id FROM organizations child JOIN selected_orgs parent ON child.parent_org_id=parent.org_id
                   WHERE ?=1
               )
               SELECT COUNT(*),
                      COUNT(CASE WHEN EXISTS(SELECT 1 FROM fit_ap_segments s WHERE s.fit_ap_id=ap.device_id) THEN 1 END),
                      COUNT(org.org_id), COUNT(ac.device_id)
               FROM devices ap
               LEFT JOIN organizations org ON org.org_id=ap.org_id AND org.kind IN ('station','depot','parking_yard')
               LEFT JOIN fit_ap_ac rel ON rel.fit_ap_id=ap.device_id
               LEFT JOIN devices ac ON ac.device_id=rel.ac_id AND ac.kind='ac' AND ac.retired=0
               WHERE ap.kind='fit_ap' AND ap.retired=0
                 AND (? IS NULL OR instr(lower(ap.name),lower(?))>0)
                 AND (? IS NULL OR org.name=?) AND (? IS NULL OR org.org_id=?)
                 AND (? IS NULL OR ap.org_id IN (SELECT org_id FROM selected_orgs))""",
            (organization_id, int(include_descendants), ap_name, ap_name, station, station, station_id, station_id, organization_id),
        ).fetchone()
    return {"inventory_count": total, "planned_count": planned, "assigned_station_count": grouped, "linked_ac_count": linked}


def _inventory_rows(static,*,after_id,limit,ap_name,station,station_id,organization_id,include_descendants,selected_ids):
    selection_clause=" AND ap.device_id IN ("+",".join("?" for _ in selected_ids)+")" if selected_ids else ""
    rows = static.execute(
        """WITH RECURSIVE selected_orgs(org_id) AS (
               SELECT org_id FROM organizations WHERE org_id=?
               UNION
               SELECT child.org_id FROM organizations child JOIN selected_orgs parent ON child.parent_org_id=parent.org_id
               WHERE ?=1
           )
           SELECT ap.device_id,ap.name,org.name,ac.device_id,
                  (SELECT COUNT(*) FROM fit_ap_segments s WHERE s.fit_ap_id=ap.device_id),
                  direct.org_id,direct.name,direct.kind
           FROM devices ap
           LEFT JOIN organizations org ON org.org_id=ap.org_id AND org.kind IN ('station','depot','parking_yard')
           LEFT JOIN organizations direct ON direct.org_id=ap.org_id
           LEFT JOIN fit_ap_ac rel ON rel.fit_ap_id=ap.device_id
           LEFT JOIN devices ac ON ac.device_id=rel.ac_id AND ac.kind='ac' AND ac.retired=0
           WHERE ap.kind='fit_ap' AND ap.retired=0 AND ap.device_id>?
             AND (? IS NULL OR instr(lower(ap.name),lower(?))>0)
             AND (? IS NULL OR org.name=?) AND (? IS NULL OR org.org_id=?)
             AND (? IS NULL OR ap.org_id IN (SELECT org_id FROM selected_orgs))
           """+selection_clause+" ORDER BY ap.device_id LIMIT ?",
        (organization_id, int(include_descendants), after_id or 0, ap_name, ap_name, station, station, station_id, station_id,
         organization_id, *selected_ids, limit + 1),
    ).fetchall()
    return rows


def _project_page(rows,limit,evidence=None,*,static=None,rx_threshold_dbm=None):
    page=rows[:limit]
    facts_available=evidence is not None
    devices,candidates,ambiguous,optical,zero_count,switch_ports=evidence or ({},{},set(),{},None,{})
    vendors=_confirmed_switch_vendors(static,candidates,ambiguous) if evidence is not None and static is not None else {}
    items = []
    for ap, name, org, ac, planned, organization, organization_name, organization_kind in page:
        ll = candidates.get(ap, {})
        optics = optical.get(ap, [])
        association = "unavailable" if not facts_available else (
            "ambiguous" if ap in ambiguous or len(ll) > 1 else "reported_ip_match" if len(ll) == 1 else "not_observed"
        )
        optical_state = "unavailable" if not facts_available else (
            "ambiguous" if len(optics) > 1 else "not_observed" if not optics else
            "rx_unavailable" if optics[0][1] is None else "observed"
        )
        switch_name = interface = mac = rx = lldp_time = optical_time = switch_id = switch_address_id = None
        if association == "reported_ip_match":
            (switch_id, interface, reported_mac), (lldp_time, _peer, switch_address_id) = next(iter(ll.items()))
            switch_name = devices[switch_id][0]
            mac = reported_mac if reported_mac is not None and _MAC.fullmatch(reported_mac) else None
        vendor, vendor_updated = vendors.get(switch_id, (None, None))
        if optical_state in {"observed", "rx_unavailable"}:
            optical_time, rx = optics[0]
        port_time, link, switch_rx = switch_ports.get(ap, (None, None, None)) if facts_available else (None, None, None)
        # A per-query business judgment is not collector/device alarm state.
        ap_status=evaluate_optical_rx(rx,threshold_dbm=rx_threshold_dbm).status if rx is not None and rx_threshold_dbm is not None else None
        switch_status=evaluate_optical_rx(switch_rx,threshold_dbm=rx_threshold_dbm).status if switch_rx is not None and rx_threshold_dbm is not None else None
        times = [stamp for stamp in (lldp_time, optical_time, port_time) if stamp is not None]
        # Keep independent observation timestamps: physical port status
        # does not prove AP reachability or threshold alarm state.
        items.append({
            "fit_ap_id": encode_id(ap), "ac_id": None if ac is None else encode_id(ac),
            "switch_device_id": None if switch_id is None else encode_id(switch_id),
            "switch_address_id": None if switch_address_id is None else encode_id(switch_address_id),
            "planning_state": "segment_recorded" if planned else "not_recorded",
            "planning_count": planned,
            "organization": None if organization is None else {
                "org_id": encode_id(organization), "name": organization_name, "kind": organization_kind,
            },
            "association_state": association, "ap_optical_state": optical_state,
            "lldp_observed_at_ns": None if lldp_time is None else str(lldp_time),
            "ap_optical_observed_at_ns": None if optical_time is None else str(optical_time),
            "switch_port_observed_at_ns": None if port_time is None else str(port_time),
            "site": org, "device_name": switch_name, "switch_vendor": vendor,
            "switch_vendor_source": "USER_CONFIRMED" if vendor is not None else None,
            "switch_vendor_updated_at_ns": vendor_updated, "interface_name": interface,
            "link_status": link, "ap_mac": mac, "ap_name": name, "switch_rx_power": switch_rx,
            "switch_optical_status": switch_status, "ap_rx_power": rx, "ap_optical_status": ap_status,
            "updated_at": str(max(times)) if times else None,
        })
    return {
        "items": items, "next_cursor": encode_id(page[-1][0]) if len(rows) > limit else None,
        "facts_status": "available" if facts_available else "unavailable",
        "verified_zero_switch_observations": zero_count,
    }


def read_trackside_ap_reported_states(site, *, after_id=None, limit=_MAX_PAGE, ap_name=None,
                                      station=None, station_id=None, organization_id=None,
                                      include_descendants=False):
    """Read one bounded AC-reported state snapshot for the selected Static AP scope.

    Only a unique active management IP linked to the reporting AC is admitted.
    AP names, radio state, missing rows and switch port/link are never used as
    online evidence. Multiple conflicting current reports remain unknown.
    """
    from ipaddress import ip_address
    from netconsole.parsers.h3c.ac.state_mapper import classify_reported_fit_ap_state
    from netconsole.repositories.v2_persistent_fit_ap_resources import _qualify, _MAX_RESOURCES_BYTES
    from netconsole.repositories.v2_integer_foundation import _FIT_AP_RESOURCE_CURRENT_DDL
    _read_options(site,after_id=after_id,limit=limit,ap_name=ap_name,station=station,station_id=station_id,
        organization_id=organization_id,include_descendants=include_descendants,selected_ids=())
    if "dynamic" not in site.domains:
        raise PermissionError("AC report requires native Dynamic scope")
    with closing(site._open("static")) as static, closing(site._open("dynamic")) as dynamic:
        _begin_read(static); _begin_read(dynamic)
        _qualify(dynamic,site.site_id,"dynamic","fit_ap_resource_current",_FIT_AP_RESOURCE_CURRENT_DDL)
        inventory=_inventory_rows(static,after_id=None,limit=_MAX_FILTER_SCAN,ap_name=ap_name,station=station,
            station_id=station_id,organization_id=organization_id,include_descendants=include_descendants,selected_ids=())
        if len(inventory)>_MAX_FILTER_SCAN:
            raise TracksideEvidenceScopeLimit("AC report requires a narrower AP inventory scope")
        by_id={row[0]:row for row in inventory}
        ac_ids=sorted({row[3] for row in inventory if row[3] is not None})
        ip_candidates={}
        # Per-request temporary identity index only. Reject an IP shared by
        # another active device or independently registered address role.
        for start in range(0,len(inventory),128):
            ids=tuple(row[0] for row in inventory[start:start+128])
            for ap,address in static.execute(
                f"""SELECT a.device_id,a.address FROM management_addresses a
                    WHERE a.device_id IN ({_placeholders(ids)})
                      AND (SELECT count(*) FROM management_addresses b JOIN devices d ON d.device_id=b.device_id
                           WHERE b.address=a.address AND d.retired=0)=1""",ids):
                ip_candidates[address]=ap
                if len(ip_candidates)>2*_MAX_FILTER_SCAN:
                    raise TracksideEvidenceScopeLimit("AC report address scope exceeds bound")
        bindings=_latest_bindings(static,ac_ids)
        ac_addresses={}
        for start in range(0,len(ac_ids),128):
            part=ac_ids[start:start+128]
            for ac,address_id,role,address in static.execute(
                f"SELECT device_id,address_id,role,address FROM management_addresses WHERE device_id IN ({_placeholders(part)})",part):
                if role not in ("PRIMARY","BACKUP"):
                    raise ValueError("invalid AC report address role")
                ac_addresses[ac,address_id]=(role,address)
                if len(ac_addresses)>_MAX_FILTER_SCAN:
                    raise TracksideEvidenceScopeLimit("AC report endpoint scope exceeds bound")
        observations=defaultdict(list)
        duplicates=set()
        bytes_scanned=rows_scanned=0
        for start in range(0,len(ac_ids),128):
            part=ac_ids[start:start+128]
            for ac,address_id,source,generation,stamp,proof,payload in dynamic.execute(
                f"""SELECT ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json
                    FROM fit_ap_resource_current WHERE ac_id IN ({_placeholders(part)})""",part):
                if not site.active():
                    raise PermissionError("AC report lease ended")
                if (ac,address_id) not in ac_addresses or (ac,source,generation) not in bindings:
                    continue
                require_id(stamp)
                if type(proof) is not str or not _PROOF.fullmatch(proof) or type(payload) is not str:
                    raise ValueError("invalid stored AC report evidence")
                size=len(payload.encode("utf-8"))
                if not 2<=size<=_MAX_RESOURCES_BYTES:
                    raise ValueError("AC report snapshot outside byte bound")
                bytes_scanned+=size
                if bytes_scanned>64*1024*1024:
                    raise TracksideEvidenceScopeLimit("AC report exceeds bounded snapshot bytes")
                items=json.loads(payload)
                if type(items) is not list or any(type(item) is not dict for item in items):
                    raise ValueError("AC report JSON is invalid")
                rows_scanned+=len(items)
                if rows_scanned>40_000:
                    raise TracksideEvidenceScopeLimit("AC report exceeds bounded observation rows")
                seen=set()
                role,address=ac_addresses[ac,address_id]
                for item in items:
                    ip=item.get("ap_ip")
                    if type(ip) is not str:
                        continue
                    try:
                        key=str(ip_address(ip))
                    except ValueError:
                        continue
                    ap=ip_candidates.get(key)
                    if ap is None or by_id[ap][3]!=ac:
                        continue
                    if ap in seen:
                        duplicates.add(ap)
                        continue
                    seen.add(ap)
                    observations[ap].append((stamp,classify_reported_fit_ap_state(item),address_id,role,address,source,generation,proof))
        counts={"running":0,"offline":0,"other_known":0,"unknown":0}
        stamps=[]
        result=[]
        reported_count=0
        for row in inventory:
            ap,name,station_name,ac=row[:4]
            seen=observations.get(ap,[])
            evidence=None
            if ac is None:
                reason="unlinked"
            elif ap in duplicates or len({item[1] for item in seen})>1:
                reason="ambiguous"
            elif not seen:
                reason="not_observed"
            else:
                latest=max(item[0] for item in seen)
                newest=[item for item in seen if item[0]==latest]
                if len(newest)!=1:
                    reason="ambiguous"
                else:
                    evidence=newest[0]
                    reason="reported"
            state=evidence[1] if evidence else "unknown"
            counts[state]+=1
            if evidence:
                reported_count+=1
                stamps.append(evidence[0])
            if after_id is None or ap>after_id:
                if len(result)<=limit:
                    result.append({"fit_ap_id":encode_id(ap),"ap_name":name,"station":station_name,
                        "ac_id":encode_id(ac) if ac is not None else None,"state":state,"reason":reason,
                        "observed_at_ns":str(evidence[0]) if evidence else None,
                        "ac_address_id":encode_id(evidence[2]) if evidence else None,
                        "ac_role":evidence[3] if evidence else None,"ac_address":evidence[4] if evidence else None})
        if not site.active():
            raise PermissionError("AC report lease ended")
        return {"inventory_count":len(inventory),"reported_count":reported_count,"counts":counts,
            "first_observed_at_ns":str(min(stamps)) if stamps else None,
            "last_observed_at_ns":str(max(stamps)) if stamps else None,
            "items":result[:limit],"next_cursor":result[limit-1]["fit_ap_id"] if len(result)>limit else None}


def _read_options(site,*,after_id,limit,ap_name,station,station_id,organization_id,include_descendants,selected_ids):
    if after_id is not None:
        require_id(after_id)
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE or not site.active():
        raise ValueError("invalid active trackside AP page scope")
    _validate_inventory_filters(ap_name, station, station_id, organization_id, include_descendants)
    if type(selected_ids) is not tuple or len(selected_ids)>64 or len(set(selected_ids))!=len(selected_ids):
        raise ValueError("invalid exact trackside AP selection")
    for identity in selected_ids:require_id(identity)
    return dict(after_id=after_id,limit=limit,ap_name=ap_name,station=station,station_id=station_id,
        organization_id=organization_id,include_descendants=include_descendants,selected_ids=selected_ids)


def _begin_read(connection):
    connection.execute("PRAGMA trusted_schema=OFF")
    connection.execute("PRAGMA query_only=ON")
    connection.execute("BEGIN")


def read_trackside_ap_business(
    site, *, after_id: int | None = None, limit: int = _MAX_PAGE,
    ap_name: str | None = None, station: str | None = None, station_id: int | None = None,
    organization_id: int | None = None, include_descendants: bool = False, selected_ids: tuple[int,...] = (),
    optical_state=None, association_state=None, reported_query=None,
    rx_threshold_dbm=None, optical_anomaly_only=False,
) -> dict:
    """One exact site page. Static rows remain visible even if Dynamic is unavailable."""
    validate_trackside_ap_evidence_filters(optical_state, association_state, reported_query)
    validate_trackside_ap_rx_evaluation(rx_threshold_dbm,optical_anomaly_only)
    if optical_state is not None or association_state is not None or reported_query is not None or optical_anomaly_only:
        if selected_ids:
            raise ValueError("explicit selected APs cannot be combined with evidence filters")
        return _read_filtered_trackside_ap_business(site,after_id=after_id,limit=limit,
            ap_name=ap_name,station=station,station_id=station_id,organization_id=organization_id,
            include_descendants=include_descendants,optical_state=optical_state,association_state=association_state,reported_query=reported_query,rx_threshold_dbm=rx_threshold_dbm,optical_anomaly_only=optical_anomaly_only)
    options=_read_options(site,after_id=after_id,limit=limit,ap_name=ap_name,station=station,station_id=station_id,
        organization_id=organization_id,include_descendants=include_descendants,selected_ids=selected_ids)
    with closing(site._open("static")) as static:
        _begin_read(static)
        rows=_inventory_rows(static,**options)
        evidence=None
        if "dynamic" in site.domains:
            try:
                with closing(site._open("dynamic")) as dynamic:
                    _begin_read(dynamic)
                    evidence=_read_current(static,dynamic,site.site_id,rows[:limit])
            except (OSError,ValueError,sqlite3.DatabaseError):
                pass # Explicit Static-only; unavailable evidence is not zero.
        return _project_page(rows,limit,evidence,static=static,rx_threshold_dbm=rx_threshold_dbm)


_EXPORT_WINDOW_PAGES=10
_EXPORT_WINDOW_BYTES=16*1024*1024

class _WindowEvidenceTooLarge(ValueError):
    pass


def _window_matches(dynamic,addresses):
    """One SQLite JSON scan per bounded window, then exact per-page partitions."""
    pages_by_ip=defaultdict(set)
    for index,rows in enumerate(addresses):
        for _,__,ip in rows:pages_by_ip[ip].add(index)
    matching=[[] for _ in addresses]
    if pages_by_ip:
        # The union can contain more IPs than SQLite's bind-variable limit;
        # a bound JSON array is only a query parameter, not a new stored cache.
        ips=json.dumps(sorted(pages_by_ip),separators=(",",":"))
        limit=_MAX_EVIDENCE*len(addresses)
        cursor=dynamic.execute(
            """SELECT l.device_id,l.address_id,l.source_id,l.generation_id,l.observed_at_ns,l.evidence,j.value,
                      json_extract(j.value,'$.neighbor_ip')
               FROM switch_lldp_current l, json_each(l.neighbors_json) j
               WHERE json_extract(j.value,'$.neighbor_ip') IN (SELECT value FROM json_each(?)) LIMIT ?""",
            (ips,limit+1))
        count=0;size=0
        for row in cursor:
            count+=1
            size+=len(row[6].encode("utf-8"))
            if size>_EXPORT_WINDOW_BYTES:
                cursor.close()
                raise _WindowEvidenceTooLarge("bounded window evidence bytes exceeded")
            if count>limit:raise ValueError("trackside AP observation scope exceeds bounded read")
            for index in pages_by_ip[row[-1]]:
                matching[index].append(row[:-1])
                if len(matching[index])>_MAX_EVIDENCE:
                    raise ValueError("trackside AP observation scope exceeds bounded read")
    return matching


def iter_trackside_ap_snapshot_pages(site,*,ap_name=None,station=None,station_id=None,organization_id=None,
                                     include_descendants=False,selected_ids=(),after_id=None,max_scan=None,rx_threshold_dbm=None):
    """Bounded projection iterator under the caller's held native site scope.

    Export requires an exclusive closed scope; live evidence filtering
    uses the active read scope. Both retain a single pair of SQLite read
    transactions for that invocation, never claim a cross-request snapshot.
    Keep only ten pages of Static rows/addresses/matching LLDP evidence.
    """
    options=_read_options(site,after_id=after_id,limit=_MAX_PAGE,ap_name=ap_name,station=station,station_id=station_id,
        organization_id=organization_id,include_descendants=include_descendants,selected_ids=selected_ids)
    if "dynamic" not in site.domains:raise PermissionError("trackside AP snapshot requires Dynamic")
    try:
        with closing(site._open("static")) as static,closing(site._open("dynamic")) as dynamic:
            _begin_read(static);_begin_read(dynamic)
            _qualify_lldp(dynamic,site.site_id);_qualify_optical(dynamic,site.site_id)
            zero=_zero_switch_rows(dynamic)
            port_index=_SwitchPortProjectionIndex()
            more=True
            prepared=0
            while more:
                if not site.active():raise PermissionError("trackside AP snapshot lease ended")
                window=[]
                for _ in range(_EXPORT_WINDOW_PAGES):
                    limit=_MAX_PAGE if max_scan is None else min(_MAX_PAGE,max_scan-prepared)
                    if limit<=0:
                        if window:
                            break
                        raise TracksideEvidenceScopeLimit("AP evidence filtering exceeds bounded scan; narrow inventory scope")
                    options["limit"]=limit
                    rows=_inventory_rows(static,**options)
                    window.append((rows,limit))
                    prepared+=min(len(rows),limit)
                    more=len(rows)>limit
                    if not more:break
                    options["after_id"]=rows[limit-1][0]
                addresses=[_page_addresses(static,rows[:limit]) for rows,limit in window]
                try:matches=_window_matches(dynamic,addresses)
                except _WindowEvidenceTooLarge:
                    # Preserve previous per-page bounds for extreme but valid
                    # large responses instead of retaining ten pages in memory.
                    matches=[None]*len(window)
                for (rows,limit),page_addresses,matching in zip(window,addresses,matches,strict=True):
                    if not site.active():raise PermissionError("trackside AP snapshot lease ended")
                    evidence=_read_current(static,dynamic,site.site_id,rows[:limit],
                        page_addresses=page_addresses,matching=matching,zero=zero,qualified=True,port_index=port_index)
                    yield _project_page(rows,limit,evidence,static=static,rx_threshold_dbm=rx_threshold_dbm)
    except (OSError,ValueError,sqlite3.DatabaseError) as exc:
        if isinstance(exc,(PermissionError,TracksideEvidenceScopeLimit)):raise
        raise ValueError("trackside AP Dynamic facts unavailable; workbook not exported") from exc



def _read_filtered_trackside_ap_business(site, *, after_id, limit, optical_state, association_state, reported_query, rx_threshold_dbm, optical_anomaly_only, **scope):
    """Keyset paging of the same native projection as scoped workbook export.

    Within one request, all examined observations come from one bounded read
    transaction, not independently changing per-page snapshots. Stop after
    finding the next actual match. Across requests Current can change: the
    exclusive lower integer cursor prevents repeating earlier identities.
    """
    _read_options(site,after_id=after_id,limit=limit,selected_ids=(),**scope)

    def collect(pages):
        scanned=0
        items=[]
        zero_count=None
        facts_status=None
        with closing(pages):
            for page in pages:
                if facts_status is None:
                    facts_status=page["facts_status"]
                    zero_count=page["verified_zero_switch_observations"]
                for row in page["items"]:
                    scanned+=1
                    if scanned>_MAX_FILTER_SCAN:
                        raise TracksideEvidenceScopeLimit("AP evidence filtering exceeds bounded scan; narrow inventory scope")
                    if matches_trackside_ap_evidence(row,optical_state,association_state,reported_query,optical_anomaly_only):
                        items.append(row)
                        if len(items)>limit:
                            return {"items":items[:limit],"next_cursor":items[limit-1]["fit_ap_id"],
                                "facts_status":facts_status,"verified_zero_switch_observations":zero_count,
                                "scanned_count":scanned}
        if not site.active():
            raise PermissionError("trackside AP filter lease ended")
        return {"items":items,"next_cursor":None,"facts_status":facts_status,
            "verified_zero_switch_observations":zero_count,"scanned_count":scanned}

    if "dynamic" in site.domains:
        try:
            return collect(iter_trackside_ap_snapshot_pages(site,after_id=after_id,max_scan=_MAX_FILTER_SCAN,rx_threshold_dbm=rx_threshold_dbm,**scope))
        except TracksideEvidenceScopeLimit:
            raise
        except (OSError,ValueError,sqlite3.DatabaseError):
            pass
    # Do not present unobserved or offline as the outcome of an unavailable
    # read. Only an explicit unavailable-state query can show Static rows.
    if optical_anomaly_only or reported_query is not None or optical_state not in (None,"unavailable") or association_state not in (None,"unavailable"):
        raise ValueError("trackside AP evidence unavailable; selected observations cannot be verified")

    def static_pages():
        options=_read_options(site,after_id=after_id,limit=_MAX_PAGE,selected_ids=(),**scope)
        with closing(site._open("static")) as static:
            _begin_read(static)
            prepared=0
            while True:
                if not site.active():
                    raise PermissionError("trackside AP filter lease ended")
                limit=min(_MAX_PAGE,_MAX_FILTER_SCAN-prepared)
                if limit<=0:
                    raise TracksideEvidenceScopeLimit("AP evidence filtering exceeds bounded scan; narrow inventory scope")
                options["limit"]=limit
                rows=_inventory_rows(static,**options)
                prepared+=min(len(rows),limit)
                page=_project_page(rows,limit,rx_threshold_dbm=rx_threshold_dbm)
                yield page
                if page["next_cursor"] is None:
                    break
                options["after_id"]=decode_id(page["next_cursor"])
    return collect(static_pages())


def read_trackside_ap_placement(site, *, fit_ap_id: int, after_id: int | None = None, limit: int = _MAX_PAGE) -> dict:
    """Exact enrolled AP and persisted rail assignment, no inferred placement."""
    require_id(fit_ap_id)
    if after_id is not None:
        require_id(after_id)
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE or not site.active():
        raise ValueError("invalid active trackside AP placement scope")
    with closing(site._open("static")) as static:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        row = static.execute(
            """SELECT ap.name,ap.org_id,o.name,o.kind FROM devices ap
               LEFT JOIN organizations o ON o.org_id=ap.org_id
               WHERE ap.device_id=? AND ap.kind='fit_ap' AND ap.retired=0""", (fit_ap_id,),
        ).fetchone()
        if row is None:
            raise LookupError("AP is not an active registered FIT-AP")
        name, organization_id, organization_name, organization_kind = row
        if organization_id is not None and (organization_name is None or organization_kind is None):
            raise ValueError("stored AP organization reference cannot be verified")
        organization = None if organization_id is None else {
            "org_id": encode_id(organization_id), "name": organization_name, "kind": organization_kind,
        }
        count = static.execute("SELECT COUNT(*) FROM fit_ap_segments WHERE fit_ap_id=?", (fit_ap_id,)).fetchone()[0]
        rows = static.execute(
            """SELECT a.segment_id,s.from_org_id,org1.name,org1.kind,s.to_org_id,org2.name,org2.kind,s.direction
               FROM fit_ap_segments a LEFT JOIN rail_segments s USING(segment_id)
               LEFT JOIN organizations org1 ON org1.org_id=s.from_org_id
               LEFT JOIN organizations org2 ON org2.org_id=s.to_org_id
               WHERE a.fit_ap_id=? AND a.segment_id>? ORDER BY a.segment_id LIMIT ?""",
            (fit_ap_id, after_id or 0, limit + 1),
        ).fetchall()
        items = []
        for segment, start, start_name, start_kind, end, end_name, end_kind, direction in rows[:limit]:
            if None in (start, start_name, start_kind, end, end_name, end_kind, direction):
                raise ValueError("stored rail placement references cannot be verified")
            items.append({
                "segment_id": encode_id(segment),
                "from_organization": {"org_id": encode_id(start), "name": start_name, "kind": start_kind},
                "to_organization": {"org_id": encode_id(end), "name": end_name, "kind": end_kind},
                "direction": direction,
                "organization_relation": "unassigned" if organization_id is None else (
                    "endpoint" if organization_id in (start, end) else "not_endpoint"
                ),
            })
    if not site.active():
        raise ValueError("trackside AP placement lease ended")
    return {
        "fit_ap_id": encode_id(fit_ap_id), "ap_name": name, "organization": organization,
        "planning_count": count, "items": items,
        "next_cursor": encode_id(rows[limit - 1][0]) if len(rows) > limit else None,
    }


def read_trackside_ap_selection(site, *, role: str, station_id: int | None = None,
                                organization_id: int | None = None, include_descendants: bool = False,
                                ap_name: str | None = None) -> dict:
    """Preview one explicit registered organization scope from a single Static snapshot.

    This is not an execution grant or proof of reachability. No Dynamic scan,
    credentials, source allocation, or network collection during selection.
    """
    _validate_inventory_filters(ap_name, None, station_id, organization_id, include_descendants)
    if not site.active() or role not in ("PRIMARY", "BACKUP") or (station_id is None and organization_id is None):
        raise ValueError("invalid exact AP selection scope")
    selected = station_id if station_id is not None else organization_id
    with closing(site._open("static")) as static:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        org = static.execute("SELECT kind,name FROM organizations WHERE org_id=?", (selected,)).fetchone()
        if org is None or (station_id is not None and org[0] not in ("station", "depot", "parking_yard")):
            raise LookupError("selected AP organization not enrolled")
        rows = static.execute(
            """WITH RECURSIVE selected_orgs(org_id) AS (
                   SELECT org_id FROM organizations WHERE org_id=?
                   UNION SELECT child.org_id FROM organizations child
                     JOIN selected_orgs parent ON child.parent_org_id=parent.org_id WHERE ?=1
               )
               SELECT ap.device_id, ap.name, direct.name, ac.device_id,
                      count(addr.address_id), min(addr.address_id), min(addr.address)
               FROM devices ap
               JOIN selected_orgs scope ON scope.org_id=ap.org_id
               JOIN organizations direct ON direct.org_id=ap.org_id
               LEFT JOIN fit_ap_ac rel ON ap.device_id=rel.fit_ap_id
               LEFT JOIN devices ac ON ac.device_id=rel.ac_id AND ac.kind='ac' AND ac.retired=0
               LEFT JOIN management_addresses addr ON addr.device_id=ap.device_id AND addr.role=?
               WHERE ap.kind='fit_ap' AND ap.retired=0
                  AND (? IS NULL OR instr(lower(ap.name),lower(?))>0)
               GROUP BY ap.device_id ORDER BY ap.device_id LIMIT 5001""",
            (selected, int(include_descendants), role, ap_name, ap_name),
        ).fetchall()
    if len(rows) > 5000:
        raise OverflowError("AP selection exceeds bounded preview")
    if not site.active():
        raise ValueError("AP selection lease ended")
    items = []
    for device, name, group, ac, count, address_id, address in rows:
        state = "ready" if ac is not None and count == 1 else (
            "missing_ac" if ac is None else "missing_address" if count == 0 else "ambiguous_address")
        items.append({"device_id": encode_id(device), "name": name, "organization_name": group,
                      "ac_id": None if ac is None else encode_id(ac),
                      "address_id": encode_id(address_id) if count == 1 else None,
                      "address": address if count == 1 else None, "state": state})
    return {"organization_id": encode_id(selected), "organization_name": org[1],
            "include_descendants": include_descendants, "role": role,
            "items": items, "target_count": len(items), "ready_count": sum(item["state"] == "ready" for item in items)}
