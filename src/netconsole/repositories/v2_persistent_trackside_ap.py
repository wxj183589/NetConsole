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

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_fit_ap_optical import _qualify as _qualify_optical
from netconsole.repositories.v2_persistent_switch_lldp import _qualify as _qualify_lldp

_MAX_PAGE = 40
_MAX_EVIDENCE = 1000
_MAX_ADDRESSES = 512
_PROOF = re.compile(r"[a-f0-9]{64}")
_MAC = re.compile(r"(?:[a-fA-F0-9]{2}[:-]){5}[a-fA-F0-9]{2}|(?:[a-fA-F0-9]{4}[-.]){2}[a-fA-F0-9]{4}|[a-fA-F0-9]{12}")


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


def _read_current(static, dynamic, site_id, page):
    _qualify_lldp(dynamic, site_id)
    _qualify_optical(dynamic, site_id)
    ids = tuple(row[0] for row in page)
    page_addresses = _bounded(static.execute(
        f"""SELECT device_id,address_id,address FROM management_addresses
            WHERE device_id IN ({_placeholders(ids)}) LIMIT ?""", (*ids, _MAX_ADDRESSES + 1),
    ), _MAX_ADDRESSES) if ids else []
    ips = sorted({row[2] for row in page_addresses})
    owners = defaultdict(set)
    if ips:
        for ip, device in _bounded(static.execute(
            f"""SELECT DISTINCT a.address,d.device_id FROM management_addresses a JOIN devices d USING(device_id)
                WHERE d.retired=0 AND a.address IN ({_placeholders(ips)}) LIMIT ?""",
            (*ips, _MAX_EVIDENCE + 1),
        ), _MAX_EVIDENCE):
            owners[ip].add(device)
        matching = _bounded(dynamic.execute(
            f"""SELECT l.device_id,l.address_id,l.source_id,l.generation_id,l.observed_at_ns,l.evidence,j.value
                FROM switch_lldp_current l, json_each(l.neighbors_json) j
                WHERE json_extract(j.value,'$.neighbor_ip') IN ({_placeholders(ips)}) LIMIT ?""",
            (*ips, _MAX_EVIDENCE + 1),
        ), _MAX_EVIDENCE)
    else:
        matching = []
    zero = _bounded(dynamic.execute(
        """SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence
           FROM switch_lldp_current WHERE neighbors_json='[]' LIMIT ?""", (_MAX_EVIDENCE + 1,),
    ), _MAX_EVIDENCE)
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
    return devices, candidates, ambiguous, reported_optical, len([row for row in zero if is_current_switch(row)])


def _validate_inventory_filters(ap_name: str | None, station: str | None, station_id: int | None) -> None:
    if station_id is not None:
        require_id(station_id)
        if station is not None:
            raise ValueError("station name and identity cannot both filter inventory")
    for value in (ap_name, station):
        if value is not None and (
            type(value) is not str or not value or len(value) > 200
            or value != value.strip() or any(ord(char) < 32 for char in value)
        ):
            raise ValueError("invalid trackside AP inventory filter")


def read_trackside_ap_inventory_summary(
    site, *, ap_name: str | None = None, station: str | None = None, station_id: int | None = None,
) -> dict:
    """Filtered Static resource counts, not online status or inferred reachability."""
    if not site.active():
        raise ValueError("invalid active trackside AP summary scope")
    _validate_inventory_filters(ap_name, station, station_id)
    with closing(site._open("static")) as static:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        total, planned, grouped, linked = static.execute(
            """SELECT COUNT(*),
                      COUNT(CASE WHEN EXISTS(SELECT 1 FROM fit_ap_segments s WHERE s.fit_ap_id=ap.device_id) THEN 1 END),
                      COUNT(org.org_id), COUNT(ac.device_id)
               FROM devices ap
               LEFT JOIN organizations org ON org.org_id=ap.org_id AND org.kind IN ('station','depot','parking_yard')
               LEFT JOIN fit_ap_ac rel ON rel.fit_ap_id=ap.device_id
               LEFT JOIN devices ac ON ac.device_id=rel.ac_id AND ac.kind='ac' AND ac.retired=0
               WHERE ap.kind='fit_ap' AND ap.retired=0
                 AND (? IS NULL OR instr(lower(ap.name),lower(?))>0)
                 AND (? IS NULL OR org.name=?) AND (? IS NULL OR org.org_id=?)""",
            (ap_name, ap_name, station, station, station_id, station_id),
        ).fetchone()
    return {"inventory_count": total, "planned_count": planned, "assigned_station_count": grouped, "linked_ac_count": linked}


def read_trackside_ap_business(
    site, *, after_id: int | None = None, limit: int = _MAX_PAGE,
    ap_name: str | None = None, station: str | None = None, station_id: int | None = None,
) -> dict:
    """One exact site page. Static rows remain visible even if Dynamic is unavailable."""
    if after_id is not None:
        require_id(after_id)
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE or not site.active():
        raise ValueError("invalid active trackside AP page scope")
    _validate_inventory_filters(ap_name, station, station_id)
    with closing(site._open("static")) as static:
        static.execute("PRAGMA trusted_schema=OFF")
        static.execute("PRAGMA query_only=ON")
        static.execute("BEGIN")
        rows = static.execute(
            """SELECT ap.device_id,ap.name,org.name,ac.device_id,
                      EXISTS(SELECT 1 FROM fit_ap_segments s WHERE s.fit_ap_id=ap.device_id)
               FROM devices ap
               LEFT JOIN organizations org ON org.org_id=ap.org_id AND org.kind IN ('station','depot','parking_yard')
               LEFT JOIN fit_ap_ac rel ON rel.fit_ap_id=ap.device_id
               LEFT JOIN devices ac ON ac.device_id=rel.ac_id AND ac.kind='ac' AND ac.retired=0
               WHERE ap.kind='fit_ap' AND ap.retired=0 AND ap.device_id>?
                 AND (? IS NULL OR instr(lower(ap.name),lower(?))>0)
                 AND (? IS NULL OR org.name=?) AND (? IS NULL OR org.org_id=?)
               ORDER BY ap.device_id LIMIT ?""",
            (after_id or 0, ap_name, ap_name, station, station, station_id, station_id, limit + 1),
        ).fetchall()
        page = rows[:limit]
        facts_available = "dynamic" in site.domains
        devices, candidates, ambiguous, optical, zero_count = {}, {}, set(), {}, None
        if facts_available:
            try:
                with closing(site._open("dynamic")) as dynamic:
                    dynamic.execute("PRAGMA trusted_schema=OFF")
                    dynamic.execute("PRAGMA query_only=ON")
                    dynamic.execute("BEGIN")
                    devices, candidates, ambiguous, optical, zero_count = _read_current(static, dynamic, site.site_id, page)
            except (OSError, ValueError, sqlite3.DatabaseError):
                # A failed or unverified Dynamic read is not evidence of zero.
                # Preserve the available Static inventory without claiming facts.
                facts_available = False
        items = []
        for ap, name, org, ac, planned in page:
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
            if optical_state in {"observed", "rx_unavailable"}:
                optical_time, rx = optics[0]
            times = [stamp for stamp in (lldp_time, optical_time) if stamp is not None]
            # The mature 12 visible fields retain their exact semantics. The
            # current V2 facts do not prove vendor, link state, switch power or
            # either optical threshold verdict; those fields are explicitly null.
            items.append({
                "fit_ap_id": encode_id(ap), "ac_id": None if ac is None else encode_id(ac),
                "switch_device_id": None if switch_id is None else encode_id(switch_id),
                "switch_address_id": None if switch_address_id is None else encode_id(switch_address_id),
                "planning_state": "segment_recorded" if planned else "not_recorded",
                "association_state": association, "ap_optical_state": optical_state,
                "lldp_observed_at_ns": None if lldp_time is None else str(lldp_time),
                "ap_optical_observed_at_ns": None if optical_time is None else str(optical_time),
                "site": org, "device_name": switch_name, "switch_vendor": None, "interface_name": interface,
                "link_status": None, "ap_mac": mac, "ap_name": name, "switch_rx_power": None,
                "switch_optical_status": None, "ap_rx_power": rx, "ap_optical_status": None,
                "updated_at": str(max(times)) if times else None,
            })
    return {
        "items": items, "next_cursor": encode_id(page[-1][0]) if len(rows) > limit else None,
        "facts_status": "available" if facts_available else "unavailable",
        "verified_zero_switch_observations": zero_count,
    }
