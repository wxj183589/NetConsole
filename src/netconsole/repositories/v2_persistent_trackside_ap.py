"""Bounded, read-only V2 trackside AP business projection from pinned integer stores.

A FIT-AP inventory is not proof of current network reachability. Report only
explicit Static links and current, independently published observations. No
legacy database, name guessing, planning dependency, or synthetic defaults.
"""
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from ipaddress import ip_address
import json
import math
import re
import sqlite3

from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.core.ap_optical_capability import is_ap_optical_applicable
from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods
from netconsole.repositories.v2_persistent_fit_ap_optical import _qualify as _qualify_optical
from netconsole.repositories.v2_persistent_fit_ap_optical import optical_current_period_projection
from netconsole.repositories.v2_persistent_management_address import (
    active_management_address_filter, management_address_period_schema_present,
)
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
_COLLECTION_FAILURES = frozenset({"failed", "failure", "error", "cancelled", "timeout",
    "auth_failed", "authentication_failed", "tcp_failed", "tcp_connection_failed", "ssh_failed",
    "connection_failed", "unreachable", "device_unreachable", "collection_failed"})


_MAX_FILTER_SCAN = 10_000


class TracksideEvidenceScopeLimit(ValueError):
    """The requested evidence range exceeded bounded inventory traversal."""


def validate_trackside_ap_evidence_filters(optical_state, association_state, planning_state=None):
    if (planning_state is not None and planning_state not in {"segment_recorded", "not_recorded"}
        or optical_state is not None and optical_state not in {"observed", "rx_unavailable", "ambiguous", "not_observed", "unavailable"}
        or association_state is not None and association_state not in {"reported_ip_match", "ambiguous", "not_observed", "unavailable"}):
        raise ValueError("invalid trackside AP evidence filter")


def matches_trackside_ap_evidence(row, optical_state, association_state, planning_state=None, *, optical_anomaly_only=False):
    return ((not optical_anomaly_only or row["optical_abnormal"])
        and (planning_state is None or row["planning_state"] == planning_state)
        and (optical_state is None or row["ap_optical_state"] == optical_state)
        and (association_state is None or row["association_state"] == association_state))


def matches_trackside_ap_query(row, query):
    if query is None or not query.strip():
        return True
    needle = query.strip().casefold()
    return any(needle in str(row.get(field) or "").casefold() for field in (
        "site", "device_name", "interface_name", "ap_mac", "ap_name",
    ))


def _placeholders(values) -> str:
    return ",".join("?" for _ in values)


def _canonical_ip(value):
    if type(value) is not str or not value or "%" in value:
        return None
    try:
        return str(ip_address(value))
    except ValueError:
        return None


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
        devices.update((row[0], (row[1], row[2], row[3])) for row in static.execute(
            f"""SELECT d.device_id,d.name,d.kind,o.org_id FROM devices d
                LEFT JOIN organizations o ON o.org_id=d.org_id AND o.kind IN ('station','depot','parking_yard')
                WHERE d.retired=0 AND d.device_id IN ({_placeholders(part)})""",
            part,
        ))
    return devices


def _approved_addresses(static, ids):
    result = {}
    ids = sorted(ids)
    active = active_management_address_filter(static)
    for start in range(0, len(ids), 128):
        part = ids[start:start + 128]
        result.update(((row[0], row[1]), row[2]) for row in _bounded(static.execute(
            f"""SELECT device_id,address_id,address FROM management_addresses a
                WHERE device_id IN ({_placeholders(part)}){active} LIMIT ?""",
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


def _confirmed_device_models(static, ids):
    """Read only explicitly confirmed optional model metadata for exact IDs."""
    from netconsole.repositories.v2_persistent_device_metadata import _record, _table

    if not ids or not _table(static):
        return {}
    result = {}
    for device_id in sorted(ids):
        try:
            record = _record(static, device_id)
        except (OSError, ValueError, sqlite3.DatabaseError):
            continue
        if record is not None and record.model is not None:
            result[device_id] = record.model
    return result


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
                              port.get("rx_power"),port.get("status"),port.get("module_model"))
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


def _switch_port_evidence(site, dynamic, site_id, candidates, ambiguous, is_current_switch, *,port_index=None,verify_ports=None):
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
    if not targets or site is None:
        return {}

    _qualify_ports(dynamic, site_id, "switch_port_current", _SWITCH_PORT_COLUMNS, "dynamic")
    pairs = sorted(targets)
    rows = _bounded(dynamic.execute(
        f"""SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json
            FROM switch_port_current
            WHERE (device_id,address_id) IN ({','.join('(?,?)' for _ in pairs)})""",
        tuple(value for pair in pairs for value in pair),
    ), len(pairs))
    from netconsole.repositories.v2_persistent_collection_tasks import read_latest_collection_history

    result = {}
    latest_by_target = {}
    for row in rows:
        if not is_current_switch(row):
            continue
        if verify_ports is not None and not verify_ports(row):
            continue  # Unconfirmed ports cannot erase independent LLDP/AP facts.
        # Page-specific admission/provenance still checked above, even if
        # this immutable row was already validated/indexed in this snapshot.
        by_interface=port_index.get(row) if port_index is not None else _index_switch_ports(row[6])[0]
        for ap, interface, mac, lldp_stamp, peer in targets[row[:2]]:
            port=by_interface.get(normalize_interface_name(interface).casefold())
            if port is None or row[4] < lldp_stamp:
                continue
            reported_ip,reported_mac,link,raw_rx,status,module_model=port
            if reported_ip:
                port_ip, lldp_ip = _canonical_ip(reported_ip), _canonical_ip(peer.get("neighbor_ip"))
                if port_ip is None or lldp_ip is None or port_ip != lldp_ip:
                    continue
            if reported_mac and mac and (
                not _MAC.fullmatch(reported_mac) or not _MAC.fullmatch(mac)
                or re.sub(r"[^0-9a-f]", "", reported_mac.lower()) != re.sub(r"[^0-9a-f]", "", mac.lower())
            ):
                continue
            if link not in {"UP", "DOWN", "ADM", "STBY"}:
                link = None
            if verify_ports is not None:
                if row[:2] not in latest_by_target:
                    latest_by_target[row[:2]] = read_latest_collection_history(
                        site, operation="SWITCH_PORT_INVENTORY", device_id=row[0], address_id=row[1],
                    )
                latest = latest_by_target[row[:2]]
                if latest is None:
                    continue
                if latest.outcome != "OBSERVED":
                    result[ap] = row[4], None, None, latest.outcome.casefold(), None, latest.outcome
                    continue
                if latest.observed_at_ns != row[4]:
                    result[ap] = row[4], None, None, "not_collected", None, latest.outcome
                    continue
            else:
                latest = None
            rx = float(raw_rx) if (
                type(raw_rx) is str and _POWER.fullmatch(raw_rx)
                and status != "no_module"
            ) else None
            if rx is not None and not math.isfinite(rx):
                rx = None
            status = status.strip() if isinstance(status, str) and status.strip() else None
            if link is not None or rx is not None or status is not None or module_model is not None:
                result[ap] = row[4], link, rx, status, module_model, (latest.outcome if latest else "unverified")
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


def _read_current(site, static, dynamic, site_id, page, *, page_addresses=None, matching=None, zero=None, qualified=False,
                  port_index=None, include_optical=True, _verify_optical=None, _verify_ports=None, _verify_lldp=None,
                  status_mac_owners=None):
    if not qualified:
        _qualify_lldp(dynamic, site_id)
        if include_optical:
            _qualify_optical(dynamic, site_id)
    ids=tuple(row[0] for row in page)
    if page_addresses is None:page_addresses=_page_addresses(static,page)
    ips = sorted({row[2] for row in page_addresses})
    owners = defaultdict(set)
    address_periods = defaultdict(list)
    if ips:
        has_periods = management_address_period_schema_present(static)
        period_columns = "p.opened_at_ns,p.closed_at_ns" if has_periods else "NULL,NULL"
        period_join = "LEFT JOIN management_address_periods p USING(address_id)" if has_periods else ""
        # A retired identity still owns evidence collected at its former address.
        # LLDP verifies the reporting switch but cannot prove which device used a shared IP.
        for ip, device, address_id, opened, closed in _bounded(static.execute(
            f"""SELECT a.address,d.device_id,a.address_id,{period_columns}
                FROM management_addresses a JOIN devices d USING(device_id) {period_join}
                WHERE a.address IN ({_placeholders(ips)}) LIMIT ?""",
            (*ips, _MAX_EVIDENCE + 1),
        ), _MAX_EVIDENCE):
            owners[ip].add(device)
            address_periods[device, ip].append((address_id, opened, closed))
        if matching is None:
            dynamic.create_function("canonical_ip", 1, _canonical_ip, deterministic=True)
            matching = _bounded(dynamic.execute(
                f"""SELECT l.device_id,l.address_id,l.source_id,l.generation_id,l.observed_at_ns,l.evidence,j.value
                    FROM switch_lldp_current l, json_each(l.neighbors_json) j
                    WHERE canonical_ip(json_extract(j.value,'$.neighbor_ip')) IN ({_placeholders(ips)}) LIMIT ?""",
                (*ips, _MAX_EVIDENCE + 1),
            ), _MAX_EVIDENCE)
    elif matching is None:
        matching=[]
    if zero is None:zero=_zero_switch_rows(dynamic)
    optical = []
    if ids and include_optical:
        periods = read_fit_ap_assignment_periods(static, ids)
        period_columns, period_join = optical_current_period_projection(dynamic)
        observed = _bounded(dynamic.execute(
            f"""SELECT o.fit_ap_id,o.address_id,o.interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,
                       module_status,optical_status,o.evidence,{period_columns}
                FROM fit_ap_optical_current AS o {period_join} WHERE o.fit_ap_id IN ({_placeholders(ids)}) LIMIT ?""",
            (*ids, _MAX_EVIDENCE + 1),
        ), _MAX_EVIDENCE)
        optical = [row[:12] for row in observed if row[12:] == (periods.get(row[0], 0), row[11])]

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
    unavailable_associations = set()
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
        ip = _canonical_ip(peer.get("neighbor_ip"))
        matched = owners.get(ip, set())
        reported_mac = peer.get("neighbor_mac")
        if matched and status_mac_owners is not None:
            # An ambiguous or rejected observation still rules out a unique
            # MAC owner elsewhere, including when a retired address was reused.
            mac = _complete_mac(reported_mac)
            if mac is not None:
                status_mac_owners[mac].update(matched)
        if len(matched) != 1:
            ambiguous.update(matched.intersection(ids))
            continue
        ap = next(iter(matched))
        if ap not in ids:
            continue
        if _verify_lldp is not None and not _verify_lldp(row[:6]):
            unavailable_associations.add(ap)
            continue
        # IP text may return after DHCP. Only the exact currently open address
        # identity may authorize this relation at the verified LLDP instant.
        # Keep the batch in this pinned Static snapshot: no per-neighbor SQL.
        periods = address_periods[ap, ip]
        current = {address for address, _, closed in periods if closed is None}
        observed = {address for address, opened, closed in periods
                    if (opened is None or opened <= row[4]) and (closed is None or row[4] < closed)}
        if (len(current) > 1 or len(observed) > 1
                or len(periods) > 1 and any(opened is None and closed is None for _, opened, closed in periods)):
            ambiguous.add(ap)
            continue
        # A completely closed former IP (the middle B in A -> B -> A)
        # is obsolete, not a competing current relation for this AP.
        if not current:
            continue
        if observed != current:
            continue
        # A unique reported IP cannot choose between conflicting formal stations.
        ap_station, switch_station = devices[ap][2], devices[row[0]][2]
        if ap_station is not None and switch_station is not None and ap_station != switch_station:
            ambiguous.add(ap)
            # Retain reported MAC ownership for site-wide status ambiguity.
            # The ambiguous flag prevents location, port and drill-down use.
        # Multiple management interfaces of the same switch may report the
        # same port. They agree only if the reported MAC also agrees.
        mac_key = re.sub(r"[^0-9a-f]", "", reported_mac.lower()) if (
            reported_mac is not None and _MAC.fullmatch(reported_mac)
        ) else reported_mac
        key = row[0], normalize_interface_name(peer["local_interface"]).casefold(), mac_key
        old = candidates[ap].get(key)
        if old is None or row[4] > old[0]:
            candidates[ap][key] = row[4], peer, row[1]
        elif row[4] == old[0] and old[2] != row[1]:
            # The same port/MAC remains an unambiguous association; equally
            # recent evidence from different management addresses does not
            # identify one exact LLDP snapshot to drill down into.
            candidates[ap][key] = old[0], old[1], None

    reported_optical = defaultdict(list)
    optical_groups = defaultdict(list)
    history_reader = None
    if site is not None and _verify_optical is not None:
        from netconsole.repositories.v2_persistent_collection_tasks import read_latest_collection_history
        history_reader = read_latest_collection_history
    for ap, address, interface, ac, source, generation, stamp, rx, tx, module_status, optical_status, proof in optical:
        qualified_candidate = (
            page_ac[ap] == ac and devices.get(ac, (None, None))[1] == "ac"
            and (ap, address) in addresses and (ap, source, generation) in bindings and (ac, source, generation) in bindings
        )
        if _verify_optical is not None and not qualified_candidate:
            continue
        if (
            type(stamp) is not int or stamp <= 0 or type(proof) is not str or not _PROOF.fullmatch(proof)
            or rx is not None and (type(rx) not in (int, float) or not math.isfinite(rx))
            or tx is not None and (type(tx) not in (int, float) or not math.isfinite(tx))
        ):
            if _verify_optical is None:
                raise ValueError("invalid stored AP optical observation")
            reported_optical[ap] = None
            continue
        if _verify_optical is not None:
            optical_groups[ap, address].append(
                (interface, ac, source, generation, stamp, rx, tx, module_status, optical_status)
            )
        elif qualified_candidate:
            reported_optical[ap].append((stamp, rx, module_status, optical_status))
    for (ap, address), observations in optical_groups.items():
        if ap in reported_optical and reported_optical[ap] is None:
            continue
        if _verify_optical(ap, address, observations):
            if history_reader is not None:
                latest = history_reader(site, operation="FIT_AP_OPTICAL", device_id=ap, address_id=address)
                if latest is None or latest.outcome != "OBSERVED" or latest.observed_at_ns < max(row[4] for row in observations):
                    continue
            reported_optical[ap].extend((row[4], row[5], row[7], row[8]) for row in observations)
        else:
            # Don't let a failed candidate promote a remaining candidate to unique.
            reported_optical[ap] = None
    try:
        switch_ports = _switch_port_evidence(site, dynamic, site_id, candidates, ambiguous | unavailable_associations, is_current_switch,
            port_index=port_index,verify_ports=_verify_ports)
    except (OSError, ValueError, sqlite3.DatabaseError):
        # An unavailable port snapshot does not invalidate separate LLDP and
        # AP optical observations.
        switch_ports = {}
    valid_zero = [row for row in zero if is_current_switch(row) and (_verify_lldp is None or _verify_lldp(row))]
    return devices, candidates, ambiguous, reported_optical, len(valid_zero), switch_ports, unavailable_associations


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
    organization_id: int | None = None, include_descendants: bool = False, _verify_resources=None, _verify_lldp=None,
) -> dict:
    """Filtered inventory and last verified reports, never live reachability."""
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
        states = _last_reported_summary(static, site, total, verify_resources=_verify_resources, verify_lldp=_verify_lldp,
            ap_name=ap_name, station=station, station_id=station_id, organization_id=organization_id,
            include_descendants=include_descendants)
    return {"inventory_count": total, "planned_count": planned, "assigned_station_count": grouped, "linked_ac_count": linked,
            "planning_target_count": None, "completion_rate": None, **states}


def _complete_mac(value):
    if type(value) is not str or not _MAC.fullmatch(value):
        return None
    mac = re.sub(r"[^0-9a-f]", "", value.lower())
    return mac if mac != "000000000000" and not int(mac[:2], 16) & 1 else None


def _reported_category(item):
    from netconsole.parsers.h3c.ac.state_mapper import (
        FIT_AP_RUNNING_STATE_DISPLAYS, FIT_AP_RUNNING_STATE_TOKENS, normalize_fit_ap_state_token,
    )
    categories = set()
    for field in ("state_raw", "state"):
        value = item.get(field)
        if type(value) is not str or not value.strip():
            continue
        token = normalize_fit_ap_state_token(value)
        if token in FIT_AP_RUNNING_STATE_TOKENS or value.strip().casefold() in FIT_AP_RUNNING_STATE_DISPLAYS:
            categories.add("online")
        elif token in {"OFFLINE", "DOWN"} or value.strip() == "离线":
            categories.add("offline")
        else:
            categories.add("unknown")
    return next(iter(categories)) if len(categories) == 1 else "unknown"


def _load_status_reports(static, dynamic, site_id, acs, cache, verify_resources):
    from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import fit_ap_serial_fingerprint
    from netconsole.repositories.v2_integer_foundation import _FIT_AP_RESOURCE_CURRENT_DDL
    from netconsole.repositories.v2_persistent_fit_ap_resources import _qualify, _resources_json

    acs = sorted(set(acs) - cache["reports"].keys())
    if not acs:
        return
    _qualify(dynamic, site_id, "dynamic", "fit_ap_resource_current", _FIT_AP_RESOURCE_CURRENT_DDL)
    addresses = _approved_addresses(static, acs)
    bindings = _latest_bindings(static, acs)
    for ac in acs:
        cache["reports"][ac] = []
    rows = dynamic.execute(
        f"SELECT ac_id,address_id,source_id,generation_id,observed_at_ns,evidence,resources_json "
        f"FROM fit_ap_resource_current WHERE ac_id IN ({_placeholders(acs)})", acs,
    )
    for ac, address, source, generation, stamp, proof, raw in rows:
        cache["rows"] += 1
        if cache["rows"] > _MAX_EVIDENCE:
            raise ValueError("FIT-AP status observation scope exceeds bounded read")
        if (ac, address) not in addresses or (ac, source, generation) not in bindings:
            continue
        require_id(stamp)
        if type(proof) is not str or not _PROOF.fullmatch(proof) or type(raw) is not str:
            raise ValueError("invalid FIT-AP status observation proof")
        cache["bytes"] += len(raw.encode("utf-8"))
        if cache["bytes"] > 16 * 1024 * 1024:
            raise ValueError("FIT-AP status observation bytes exceed bounded read")
        items = json.loads(raw)
        if _resources_json(items) != raw:
            raise ValueError("invalid FIT-AP status observation payload")
        assignments = {} if verify_resources is None else verify_resources({"status": "observed",
            "ac_id": ac, "address_id": address, "source_id": source, "generation_id": generation,
            "observed_at_ns": stamp, "evidence": proof, "items": items})
        if assignments is None:
            raise ValueError("FIT-AP status native evidence is unavailable")
        fingerprints = [fit_ap_serial_fingerprint(item.get("serial_number")) for item in items]
        serial_counts = Counter(fingerprints)
        by_mac = {}
        for item, fingerprint in zip(items, fingerprints, strict=True):
            mac = _complete_mac(item.get("ap_mac"))
            if mac is not None:
                assignment = assignments.get(fingerprint) if serial_counts[fingerprint] == 1 else None
                by_mac[mac] = ("unknown", None) if mac in by_mac else (_reported_category(item), assignment)
        cache["reports"][ac].append((source, generation, stamp, by_mac))


def _last_reported_page(static, dynamic, site_id, page, cache, verify_resources, verify_lldp):
    _, candidates, ambiguous, _, _, _, unavailable = _read_current(None, static, dynamic, site_id, page,
        include_optical=False, zero=[], _verify_lldp=verify_lldp, status_mac_owners=cache["owners"])
    targets = {}
    for ap, _, _, ac, *_ in page:
        matches = candidates.get(ap, {})
        if ac is None or ap in unavailable or ap in ambiguous or len(matches) != 1:
            continue
        (_, _, mac), _ = next(iter(matches.items()))
        mac = _complete_mac(mac)
        if mac is not None:
            targets[ap] = ac, mac
    if not targets:
        return {}
    _load_status_reports(static, dynamic, site_id, (ac for ac, _ in targets.values()), cache, verify_resources)
    bindings = _latest_bindings(static, targets)
    periods = read_fit_ap_assignment_periods(static, tuple(targets))
    reports = defaultdict(list)
    for ap, (ac, mac) in targets.items():
        period = periods.get(ap, 0)
        for source, generation, stamp, by_mac in cache["reports"][ac]:
            if (ap, source, generation) not in bindings:
                continue
            category, assignment = by_mac.get(mac, ("unknown", None))
            if period and assignment != (ap, period):
                category = "unknown"
            reports[ap].append((stamp, category))
    result = {}
    for ap, observations in reports.items():
        newest = max(stamp for stamp, _ in observations)
        categories = {category for stamp, category in observations if stamp == newest}
        category = next(iter(categories)) if len(categories) == 1 else "unknown"
        result[ap] = targets[ap], category, newest
    return result


def _last_reported_summary(static, site, total, *, verify_resources=None, verify_lldp=None, **filters):
    result = {"status_basis": "last_verified_observation", "status_facts": "unavailable",
        "last_reported_online_count": 0, "last_reported_offline_count": 0, "unknown_count": total,
        "oldest_status_observed_at_ns": None, "newest_status_observed_at_ns": None}
    if "dynamic" not in site.domains or total > _MAX_FILTER_SCAN:
        return result
    try:
        selected = {row[0] for row in _inventory_rows(static, after_id=None, limit=_MAX_FILTER_SCAN, selected_ids=(), **filters)}
        # A query filter never establishes uniqueness. Inspect all active AP
        # identities in this pinned site before aggregating the selected range.
        rows = _inventory_rows(static, after_id=None, limit=_MAX_FILTER_SCAN, selected_ids=(),
            ap_name=None, station=None, station_id=None, organization_id=None, include_descendants=False)
        if len(rows) > _MAX_FILTER_SCAN:
            return result
        reports = {}
        cache = {"reports": {}, "bytes": 0, "rows": 0, "owners": defaultdict(set)}
        with closing(site._open("dynamic")) as dynamic:
            _begin_read(dynamic)
            for start in range(0, len(rows), _MAX_PAGE):
                reports.update(_last_reported_page(static, dynamic, site.site_id, rows[start:start + _MAX_PAGE],
                    cache, verify_resources, verify_lldp))
        times = []
        for ap, (identity, category, stamp) in reports.items():
            if ap not in selected or len(cache["owners"][identity[1]]) != 1 or category == "unknown":
                continue
            result[f"last_reported_{category}_count"] += 1
            result["unknown_count"] -= 1
            times.append(stamp)
        if times:
            result["oldest_status_observed_at_ns"] = str(min(times))
            result["newest_status_observed_at_ns"] = str(max(times))
        result["status_facts"] = "available"
    except (OSError, ValueError, sqlite3.DatabaseError):
        pass
    return result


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


def _project_page(rows,limit,evidence=None,*,static=None,optical_threshold_dbm=None):
    page=rows[:limit]
    facts_available=evidence is not None
    devices,candidates,ambiguous,optical,zero_count,switch_ports,unavailable_associations=evidence or ({},{},set(),{},None,{},set())
    vendors=_confirmed_switch_vendors(static,candidates,ambiguous) if evidence is not None and static is not None else {}
    models=_confirmed_device_models(static, (row[0] for row in page)) if evidence is not None and static is not None else {}
    items = []
    for ap, name, org, ac, planned, organization, organization_name, organization_kind in page:
        ll = candidates.get(ap, {})
        optics = optical.get(ap, [])
        association = "unavailable" if not facts_available else (
            "unavailable" if ap in unavailable_associations else "ambiguous" if ap in ambiguous or len(ll) > 1 else "reported_ip_match" if len(ll) == 1 else "not_observed"
        )
        optical_state = "unavailable" if not facts_available or optics is None else (
            "ambiguous" if len(optics) > 1 else "not_observed" if not optics else
            "rx_unavailable" if optics[0][1] is None else "observed"
        )
        switch_name = interface = mac = rx = lldp_time = optical_time = switch_id = switch_address_id = None
        module_status = device_optical_status = None
        if association == "reported_ip_match":
            (switch_id, _, _), (lldp_time, _peer, switch_address_id) = next(iter(ll.items()))
            interface, reported_mac = _peer["local_interface"], _peer.get("neighbor_mac")
            switch_name = devices[switch_id][0]
            mac = reported_mac if reported_mac is not None and _MAC.fullmatch(reported_mac) else None
        vendor, vendor_updated = vendors.get(switch_id, (None, None))
        if optical_state in {"observed", "rx_unavailable"}:
            optical_time, rx, module_status, device_optical_status = optics[0]
        model = models.get(ap)
        business_status, business_reason = "unknown", "optical_evidence_unavailable"
        if not facts_available or optics is None:
            business_reason = "optical_evidence_unverified"
        elif model is None:
            business_reason = "confirmed_model_unavailable"
        elif not is_ap_optical_applicable(model):
            business_status, business_reason = "normal", "model_not_optically_applicable"
        elif not optics:
            business_reason = "optical_current_not_observed"
        elif module_status == "no_module":
            business_status, business_reason = "normal", "no_module"
        elif optical_threshold_dbm is None:
            business_reason = "optical_threshold_unavailable"
        elif rx is None:
            business_reason = "rx_unavailable"
        elif rx < optical_threshold_dbm:
            business_status, business_reason = "abnormal", "rx_below_threshold"
        else:
            business_status, business_reason = "normal", "rx_at_or_above_threshold"
        port = switch_ports.get(ap) if facts_available else None
        port_time, link, switch_rx, switch_port_status, switch_module_model, switch_collection_status = (
            port if port is not None else (None, None, None, None, None, None)
        )
        switch_optical_status = None
        if switch_port_status == "no_module":
            switch_optical_status = "no_module"
        elif switch_port_status == "no_light":
            switch_optical_status = "no_light"
        elif type(optical_threshold_dbm) in (int, float) and switch_rx is not None:
            switch_optical_status = "abnormal" if switch_rx < optical_threshold_dbm else "normal"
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
            "switch_port_status": switch_port_status,
            "switch_optical_status": switch_optical_status,
            "switch_optical_module_model": switch_module_model,
            "switch_optical_collection_status": switch_collection_status,
            "ap_rx_power": rx, "ap_optical_status": None,
            "model": model, "ap_optical_module_status": module_status,
            "ap_device_optical_status": device_optical_status,
            "ap_business_optical_status": business_status, "ap_business_optical_reason": business_reason,
            "optical_abnormal": False,
            "updated_at": str(max(times)) if times else None,
        })
    for item in items:
        item["optical_abnormal"] = is_current_optical_abnormal_row(item)
    return {
        "items": items, "next_cursor": encode_id(page[-1][0]) if len(rows) > limit else None,
        "facts_status": "available" if facts_available else "unavailable",
        "verified_zero_switch_observations": zero_count,
    }


def is_current_optical_abnormal_row(row: dict[str, object | None]) -> bool:
    """Classify only positive current AP/switch optical evidence for one exact binding."""
    if not is_ap_optical_applicable(row.get("model")):
        return False
    if row.get("association_state") != "reported_ip_match" or not _has_ap_business_identity(row):
        return False
    if str(row.get("link_status") or "").strip().casefold() in {"down", "link_down", "链路断开", "断开"}:
        return False
    if any(_is_collection_failure(row.get(field)) for field in (
        "switch_optical_collection_status", "switch_collection_status",
        "switch_optical_status", "switch_device_optical_status", "switch_port_status",
    )):
        return False
    switch_status = str(row.get("switch_optical_status") or "").strip().casefold()
    if _explicit_no_module(row):
        return False
    if switch_status in {"no_light", "无光"} and not _has_ap_business_identity(row):
        return False
    return row.get("ap_business_optical_status") == "abnormal" or switch_status == "abnormal"


def _has_ap_business_identity(row: dict[str, object | None]) -> bool:
    missing = {"", "-", "—", "n/a", "na", "none", "null"}
    return any(
        str(row.get(field) or "").strip().casefold() not in missing
        for field in ("ap_mac", "ap_name")
    )


def _is_collection_failure(value: object | None) -> bool:
    return str(value or "").strip().casefold() in _COLLECTION_FAILURES


def _explicit_no_module(row: dict[str, object | None]) -> bool:
    status_text = " ".join(
        str(row.get(field) or "")
        for field in (
            "ap_optical_module_status", "ap_device_optical_status", "ap_optical_status",
            "switch_port_status", "switch_optical_status", "switch_device_optical_status",
        )
    ).strip().casefold()
    return any(token in status_text for token in (
        "no_module", "no module", "no transceiver", "no-transceiver",
        "无光模块", "未插光模块", "光模块不存在",
    ))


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
    optical_state=None, association_state=None, planning_state=None, query=None,
    optical_anomaly_only: bool = False,
    optical_threshold_dbm=None, optical_settings_version=None,
    _verify_optical=None, _verify_ports=None, _verify_lldp=None,
) -> dict:
    """One exact site page. Static rows remain visible even if Dynamic is unavailable."""
    if (optical_threshold_dbm is not None and (
            type(optical_threshold_dbm) not in (int, float) or not math.isfinite(optical_threshold_dbm)
        ) or (optical_settings_version is not None and (
            type(optical_settings_version) is not str or _PROOF.fullmatch(optical_settings_version) is None
        )) or (optical_threshold_dbm is not None and optical_settings_version is None)):
        raise ValueError("invalid pinned optical Settings snapshot")
    if type(optical_anomaly_only) is not bool:
        raise ValueError("invalid trackside AP optical anomaly filter")
    if optical_anomaly_only and optical_threshold_dbm is None:
        raise ValueError("trackside AP optical threshold unavailable")
    validate_trackside_ap_evidence_filters(optical_state, association_state, planning_state)
    if query is not None and (type(query) is not str or len(query) > 200):
        raise ValueError("invalid trackside AP search query")
    query = query.strip() if query and query.strip() else None
    if optical_state is not None or association_state is not None or planning_state is not None or query is not None or optical_anomaly_only:
        if selected_ids:
            raise ValueError("explicit selected APs cannot be combined with filters")
        page = _read_filtered_trackside_ap_business(site,after_id=after_id,limit=limit,
            ap_name=ap_name,station=station,station_id=station_id,organization_id=organization_id,
            include_descendants=include_descendants,optical_state=optical_state,association_state=association_state,planning_state=planning_state,query=query,
            optical_anomaly_only=optical_anomaly_only,
            optical_threshold_dbm=optical_threshold_dbm,optical_settings_version=optical_settings_version,
            _verify_optical=_verify_optical, _verify_ports=_verify_ports, _verify_lldp=_verify_lldp)
        page["optical_threshold_dbm"] = optical_threshold_dbm
        page["optical_settings_version"] = optical_settings_version
        return page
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
                    evidence=_read_current(site,static,dynamic,site.site_id,rows[:limit],_verify_optical=_verify_optical, _verify_ports=_verify_ports, _verify_lldp=_verify_lldp)
            except (OSError,ValueError,sqlite3.DatabaseError):
                pass # Explicit Static-only; unavailable evidence is not zero.
        page = _project_page(rows,limit,evidence,static=static,optical_threshold_dbm=optical_threshold_dbm)
        page["optical_threshold_dbm"] = optical_threshold_dbm
        page["optical_settings_version"] = optical_settings_version
        return page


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
                                     include_descendants=False,selected_ids=(),after_id=None,max_scan=None,
                                     optical_threshold_dbm=None,optical_settings_version=None,
                                     _verify_optical=None, _verify_ports=None, _verify_lldp=None):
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
                    evidence=_read_current(site,static,dynamic,site.site_id,rows[:limit],
                        page_addresses=page_addresses,matching=matching,zero=zero,qualified=True,port_index=port_index,
                        _verify_optical=_verify_optical, _verify_ports=_verify_ports, _verify_lldp=_verify_lldp)
                    page = _project_page(rows,limit,evidence,static=static,optical_threshold_dbm=optical_threshold_dbm)
                    page["optical_threshold_dbm"] = optical_threshold_dbm
                    page["optical_settings_version"] = optical_settings_version
                    yield page
    except (OSError,ValueError,sqlite3.DatabaseError) as exc:
        if isinstance(exc,(PermissionError,TracksideEvidenceScopeLimit)):raise
        raise ValueError("trackside AP Dynamic facts unavailable; workbook not exported") from exc



def _read_filtered_trackside_ap_business(site, *, after_id, limit, optical_state, association_state, planning_state=None, query=None,
                                         optical_anomaly_only=False,
                                         optical_threshold_dbm=None,optical_settings_version=None,
                                         _verify_optical=None, _verify_ports=None, _verify_lldp=None, **scope):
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
                    if (matches_trackside_ap_evidence(row,optical_state,association_state,planning_state,
                            optical_anomaly_only=optical_anomaly_only)
                        and matches_trackside_ap_query(row,query)):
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
            return collect(iter_trackside_ap_snapshot_pages(site,after_id=after_id,max_scan=_MAX_FILTER_SCAN,
                optical_threshold_dbm=optical_threshold_dbm,optical_settings_version=optical_settings_version,
                _verify_optical=_verify_optical, _verify_ports=_verify_ports, _verify_lldp=_verify_lldp,**scope))
        except TracksideEvidenceScopeLimit:
            raise
        except (OSError,ValueError,sqlite3.DatabaseError):
            pass
    # Do not present unobserved or offline as the outcome of an unavailable
    # read. Only an explicit unavailable-state query can show Static rows.
    if optical_anomaly_only or optical_state not in (None,"unavailable") or association_state not in (None,"unavailable"):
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
                page=_project_page(rows,limit)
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


def trackside_ap_selection_fingerprint(rows) -> str:
    payload = json.dumps(sorted(rows), separators=(",", ":")).encode("utf-8")
    return sha256(payload).hexdigest()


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
        active_address = active_management_address_filter(static)
        rows = static.execute(
            f"""WITH RECURSIVE selected_orgs(org_id) AS (
                   SELECT org_id FROM organizations WHERE org_id=?
                   UNION SELECT child.org_id FROM organizations child
                     JOIN selected_orgs parent ON child.parent_org_id=parent.org_id WHERE ?=1
               )
               SELECT ap.device_id, ap.name, direct.name, ac.device_id,
                      count(a.address_id), min(a.address_id), min(a.address)
               FROM devices ap
               JOIN selected_orgs scope ON scope.org_id=ap.org_id
               JOIN organizations direct ON direct.org_id=ap.org_id
               LEFT JOIN fit_ap_ac rel ON ap.device_id=rel.fit_ap_id
               LEFT JOIN devices ac ON ac.device_id=rel.ac_id AND ac.kind='ac' AND ac.retired=0
               LEFT JOIN management_addresses a ON a.device_id=ap.device_id AND a.role=?{active_address}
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
            "items": items, "target_count": len(items), "ready_count": sum(item["state"] == "ready" for item in items),
            "preview_fingerprint": trackside_ap_selection_fingerprint(
                (device, ac, address_id if count == 1 else None, address if count == 1 else None)
                for device, _name, _group, ac, count, address_id, address in rows
            )}
