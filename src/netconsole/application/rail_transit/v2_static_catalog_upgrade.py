"""Versioned complete native V2 Static upgrade.

Both peers must have the exact preceding canonical Static snapshot. A standard
first-site snapshot is not an upgrade instruction. Existing allocated identities, associations, source bindings, history,
tasks and Raw are retained. Schema 2 permits explicit safe label updates
and monotonic retirement; schema 1 remains strictly additive.
"""
from base64 import urlsafe_b64encode
from contextlib import closing, ExitStack
from hashlib import sha256
import json
import re
from time import time_ns

from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import (
    AC_UNATTENDED_SNAPSHOT_SCHEMA, DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA, MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE, MAX_SNAPSHOT_BYTES,
    MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA,
    SWITCH_UNATTENDED_SNAPSHOT_SCHEMA, preflight_static_snapshot,
)
from netconsole.core.v2_unattended_plan_contract import (
    AC_PLAN_FIELD, DEDICATED_PLAN_TABLE, MR_RADIO_PLAN_FIELD, MR_RADIO_PLAN_TABLE, MR_RADIO_TARGET_FIELDS,
    PLAN_GENERATION_TABLE, SWITCH_PLAN_FIELD, dedicated_plan_targets,
)
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_device_replacement import (
    DEVICE_REPLACEMENTS_DDL, DEVICE_REPLACEMENT_PROJECTIONS, replacement_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_controller_history import (
    FIT_AP_CONTROLLER_TRANSITION_DDL, FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS, FitApControllerHistorySchemaRequired,
)
from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
    FIT_AP_MAC_PERIOD_PROJECTIONS, FIT_AP_MAC_REASSIGNMENT_EVIDENCE, FIT_AP_MAC_RETIREMENT_EVIDENCE,
    close_fit_ap_mac_periods_for_lifecycle,
)
from netconsole.repositories.v2_persistent_unattended_plan import (
    _AC_TARGETS_DDL, _DEDICATED_TARGETS_DDL, _MESH_TARGETS_DDL, _RADIO_TARGETS_DDL, _SWITCH_TARGETS_DDL,
    _STATIC_UNATTENDED_PLAN_PROJECTIONS, _STATIC_UNATTENDED_AC_PROJECTION, _STATIC_UNATTENDED_MESH_PROJECTION,
    _STATIC_UNATTENDED_DEDICATED_PROJECTION, _STATIC_UNATTENDED_GENERATION_PROJECTION, _STATIC_UNATTENDED_SWITCH_PROJECTION,
    _STATIC_UNATTENDED_RADIO_PROJECTION, _ac_plan_schema_present, _dedicated_plan_schema_present,
    _radio_plan_schema_present, _switch_plan_schema_present,
    _create_unattended_plan_schema, _unattended_schema_present, _replace_plan, _read_plan, _validate_target_pairs,
)

MAX_UPGRADE_BYTES=MAX_SNAPSHOT_BYTES+2048
_KIND="netconsole-v2-static-upgrade"
_FIELDS={"kind","schema","site_id","base_snapshot_sha256","target_snapshot_sha256","target"}
_ALLOCATED={"organizations","devices","management_addresses","ports","rail_segments","vehicles","vehicle_device_address_assignments",
            "fit_ap_controller_transitions", "fit_ap_mac_periods", "fit_ap_segment_assignment_periods"}
_FIXED={"site_profile","syslog_settings","organization_retirements"}
_AC_PLAN_TABLE = "unattended_plan_ac_targets"
_SWITCH_PLAN_TABLE = "unattended_plan_switch_targets"
_BASE_PLAN_TABLES = {"unattended_plan_options", "unattended_plan_targets"}
_PLAN_TABLES = _BASE_PLAN_TABLES | {"unattended_plan_mesh_targets", _AC_PLAN_TABLE, _SWITCH_PLAN_TABLE, DEDICATED_PLAN_TABLE, MR_RADIO_PLAN_TABLE}
_ENDPOINT_SCHEMAS = (AC_UNATTENDED_SNAPSHOT_SCHEMA, SWITCH_UNATTENDED_SNAPSHOT_SCHEMA,
                     DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA, MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA)
FIT_AP_CONTROLLER_REASSIGNMENTS = "fit_ap_controller_reassignments"
_FIT_AP_REASSIGNMENT_TABLES = {"fit_ap_assignment_periods", "fit_ap_controller_transitions", "fit_ap_mac_periods"}
_FIT_AP_REPLACEMENT_EVIDENCE = {"fit_ap_controller_transitions", "fit_ap_mac_periods", "fit_ap_segment_assignment_periods"}


def static_upgrade_counts(delta):
    # The existing device replacement review covers these Static rows. The
    # original evidence reference remains opaque to the receiving collector.
    return {table: len(rows) for table, rows in delta.items() if rows and table not in _FIT_AP_REPLACEMENT_EVIDENCE}


def _canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def _projections(snapshot):
    records = snapshot.records
    return (foundation._STATIC_EXPORT_PROJECTIONS+foundation._STATIC_RAIL_PROJECTIONS
            +foundation._STATIC_SITE_PROJECTIONS+foundation._STATIC_COLLECTION_PROJECTIONS
            +foundation._STATIC_METADATA_PROJECTIONS+foundation._STATIC_ORG_RETIREMENT_PROJECTIONS
            +_STATIC_UNATTENDED_PLAN_PROJECTIONS+_STATIC_UNATTENDED_MESH_PROJECTION+_STATIC_UNATTENDED_AC_PROJECTION
            +_STATIC_UNATTENDED_SWITCH_PROJECTION+_STATIC_UNATTENDED_DEDICATED_PROJECTION
            +_STATIC_UNATTENDED_GENERATION_PROJECTION+_STATIC_UNATTENDED_RADIO_PROJECTION+foundation._STATIC_ENGINEERING_PROJECTIONS
            +foundation._STATIC_VEHICLE_ASSIGNMENT_PROJECTIONS+DEVICE_REPLACEMENT_PROJECTIONS
            +foundation._STATIC_FIT_AP_ASSIGNMENT_PROJECTION
            +foundation._STATIC_FIT_AP_SEGMENT_PERIOD_PROJECTION
            +foundation.MANAGEMENT_ADDRESS_PERIOD_PROJECTIONS
            +foundation.MANAGEMENT_ADDRESS_ROLE_SWAP_PROJECTIONS
            +foundation.fit_ap_point_metadata_projections(snapshot.base_schema)
            +foundation.VEHICLE_OPERATING_SCOPE_PROJECTIONS
            +foundation.DEVICE_ORGANIZATION_PERIOD_PROJECTIONS
            +FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS
            +FIT_AP_MAC_PERIOD_PROJECTIONS
            +(foundation._STATIC_ENGINEERING_REASON_PROJECTIONS
              if {"device_replacements", _AC_PLAN_TABLE, _SWITCH_PLAN_TABLE, "fit_ap_assignment_periods",
                  "fit_ap_segment_assignment_periods", "management_address_periods", "fit_ap_point_metadata"} & records.keys() else ()))


def _row_key(table,row,columns):
    return tuple(row[column] for column in columns[:2]) if table in {"fit_ap_segments", *foundation.VEHICLE_OPERATING_SCOPE_FIELDS} else (row[columns[0]],)


def _fit_ap_reassignments(previous, following, *, allow_existing):
    if all(previous.get(table) == following.get(table) for table in _FIT_AP_REASSIGNMENT_TABLES):
        return ()
    old_history = previous.get("fit_ap_controller_transitions", ())
    new_history = following.get("fit_ap_controller_transitions", ())
    changes = new_history[len(old_history):]
    if not changes or not allow_existing:
        if previous.get("fit_ap_assignment_periods") != following.get("fit_ap_assignment_periods"):
            raise ValueError("Static upgrade cannot change an existing FIT-AP assignment period")
        if new_history != old_history:
            raise ValueError("Static upgrade cannot change witnessed FIT-AP controller history")
        raise ValueError("Static upgrade cannot change verified FIT-AP physical MAC evidence")
    if new_history[:len(old_history)] != old_history:
        raise ValueError("Static upgrade requires an appended witnessed FIT-AP reassignment")

    devices = {row["device_id"]: row for row in previous["devices"]}
    target_devices = {row["device_id"]: row for row in following["devices"]}
    assigned = {row["fit_ap_id"]: row["ac_id"] for row in previous["fit_ap_ac"]}
    periods = {row["fit_ap_id"]: row["assignment_period"] for row in previous.get("fit_ap_assignment_periods", ())}
    first_change = {}
    involved = set()
    last_id = old_history[-1]["transition_id"] if old_history else 0
    for row in changes:
        ap, old_ac, new_ac, period = (row[field] for field in ("fit_ap_id", "previous_ac_id", "ac_id", "assignment_period"))
        if (ap not in assigned or old_ac != assigned[ap] or period != periods.get(ap, 0) + 1
                or row["transition_id"] <= last_id):
            raise ValueError("Static upgrade FIT-AP reassignment does not continue the exact base")
        last_id = row["transition_id"]
        first_change.setdefault(ap, row["effective_from_ns"])
        involved.update((ap, old_ac, new_ac))
        assigned[ap], periods[ap] = new_ac, period

    if any(identity not in devices or devices[identity]["retired"] or devices[identity] != target_devices.get(identity)
           for identity in involved):
        raise ValueError("Static upgrade FIT-AP reassignment requires unchanged active AP and AC identities")
    if ([row for row in previous["management_addresses"] if row["device_id"] in involved]
            != [row for row in following["management_addresses"] if row["device_id"] in involved]):
        raise ValueError("Static upgrade FIT-AP reassignment requires unchanged management addresses")
    if ([row for row in previous.get("device_metadata", ()) if row["device_id"] in involved]
            != [row for row in following.get("device_metadata", ()) if row["device_id"] in involved]):
        raise ValueError("Static upgrade FIT-AP reassignment requires unchanged device archives")
    if periods != {row["fit_ap_id"]: row["assignment_period"] for row in following.get("fit_ap_assignment_periods", ())}:
        raise ValueError("Static upgrade FIT-AP assignment periods differ from the witnessed chain")

    expected_mac = []
    for row in previous.get("fit_ap_mac_periods", ()):
        boundary = first_change.get(row["fit_ap_id"])
        end = row["effective_until_ns"]
        if boundary is not None and (end is None or end > boundary):
            row = {**row, "effective_until_ns": boundary, "closed_at_ns": boundary,
                   "close_evidence_reference": FIT_AP_MAC_REASSIGNMENT_EVIDENCE}
        expected_mac.append(row)
    if tuple(expected_mac) != following.get("fit_ap_mac_periods", ()):
        raise ValueError("Static upgrade can only close FIT-AP MAC evidence at its witnessed reassignment")
    return changes


def _fit_ap_replacement_delta(previous, following, *, allow_existing):
    old_edges = previous.get("device_replacements", ())
    old_predecessors = {row["old_device_id"] for row in old_edges}
    new_edges = tuple(row for row in following.get("device_replacements", ()) if row["old_device_id"] not in old_predecessors)
    if not new_edges:
        return None
    devices = {row["device_id"]: row for row in following["devices"]}
    if not any(devices[row["new_device_id"]]["kind"] == "fit_ap" for row in new_edges):
        return None
    if not allow_existing or len(new_edges) != 1 or not previous.get("site_profile"):
        raise ValueError("Static upgrade requires one FIT-AP replacement against a complete exact base")
    edge, = new_edges
    predecessor, successor = edge["old_device_id"], edge["new_device_id"]
    old = next((row for row in previous["devices"] if row["device_id"] == predecessor), None)
    new = devices[successor]
    if (old is None or not old["retired"] or old["name"] != new["name"] or new["retired"]
            or old["org_id"] != new["org_id"]):
        raise ValueError("Static upgrade FIT-AP replacement requires its already-retired installation in the base")
    if tuple(row for row in following["device_replacements"] if row["old_device_id"] != predecessor) != old_edges:
        raise ValueError("Static upgrade cannot rewrite existing replacement relationships")
    evidence_tables = {"devices", "management_addresses", "fit_ap_ac", "device_metadata",
                       "fit_ap_controller_transitions", "fit_ap_mac_periods"}
    if not evidence_tables <= previous.keys() or set(following) != set(previous) | {"device_replacements"}:
        raise ValueError("Static upgrade FIT-AP replacement requires the existing controller and MAC history tables")

    delta = {"device_replacements": new_edges}
    for table in sorted(evidence_tables):
        before, after = previous[table], following[table]
        owner = "fit_ap_id" if table.startswith("fit_ap_") else "device_id"
        if len(after) != len(before) + 1 or after[:-1] != before or after[-1][owner] != successor:
            raise ValueError("Static upgrade FIT-AP replacement requires append-only installation evidence")
        delta[table] = (after[-1],)
    for table in ("fit_ap_segments", "fit_ap_point_metadata"):
        before = previous.get(table, ())
        inherited = tuple({**row, "fit_ap_id": successor} for row in before if row["fit_ap_id"] == predecessor)
        if following.get(table, ()) != before + inherited:
            raise ValueError("Static upgrade FIT-AP replacement requires exact inherited placement")
        if inherited:
            delta[table] = inherited
    if "fit_ap_segment_assignment_periods" in previous:
        before = previous["fit_ap_segment_assignment_periods"]
        after = following["fit_ap_segment_assignment_periods"]
        added = after[len(before):]
        if (after[:len(before)] != before or any(row["fit_ap_id"] != successor or row["effective_until"] is not None
                                                for row in added)
                or [row["segment_id"] for row in added] != [row["segment_id"] for row in delta.get("fit_ap_segments", ())]):
            raise ValueError("Static upgrade FIT-AP replacement requires new open periods for inherited segments")
        if added:
            delta["fit_ap_segment_assignment_periods"] = added
    if any(previous[table] != following[table] for table in previous.keys() - delta.keys()):
        raise ValueError("Static upgrade FIT-AP replacement cannot carry other Static changes")
    _validate_fit_ap_replacement_witness(previous, delta, predecessor)
    return delta


def _validate_fit_ap_replacement_witness(previous, delta, predecessor):
    address, = delta["management_addresses"]
    association, = delta["fit_ap_ac"]
    transition, = delta["fit_ap_controller_transitions"]
    installed, = delta["fit_ap_mac_periods"]
    identity, = delta["device_metadata"]
    ac = association["ac_id"]
    if (address["role"] != "PRIMARY" or transition["assignment_period"] != 0 or installed["assignment_period"] != 0
            or installed["effective_until_ns"] is not None or installed["vendor"] != "H3C"
            or not any(row["device_id"] == ac and not row["retired"] for row in previous["devices"])):
        raise ValueError("Static upgrade requires an initial FIT-AP installation with a live AC and physical MAC")

    # The complete snapshot preflight verifies the terminal PRIMARY and AC on this edge.
    old_periods = [row for row in previous["fit_ap_mac_periods"] if row["fit_ap_id"] == predecessor]
    terminal = max(old_periods, key=lambda row: row["effective_from_ns"])
    if (terminal["close_evidence_reference"] != FIT_AP_MAC_RETIREMENT_EVIDENCE
            or any(row["mac"] == installed["mac"] or row["mac"] == terminal["mac"] and row["fit_ap_id"] != predecessor
                   for row in previous["fit_ap_mac_periods"])):
        raise ValueError("Static upgrade requires the exact retirement and an unused FIT-AP MAC")
    serial_rows = {row["device_id"]: row for row in previous["device_metadata"] if row["source"] == "USER_CONFIRMED"}
    old_identity = serial_rows.get(predecessor, {})
    fit_aps = {row["device_id"] for row in previous["devices"] if row["kind"] == "fit_ap"}
    old_serial = fit_ap_serial_identity_key(old_identity.get("serial"))
    new_serial = fit_ap_serial_identity_key(identity["serial"])
    if (not old_serial or not new_serial or old_serial == new_serial or old_identity.get("vendor") != "H3C"
            or identity["vendor"] != "H3C" or any(fit_ap_serial_identity_key(row["serial"]) in {old_serial, new_serial}
                                                for device, row in serial_rows.items() if device in fit_aps and device != predecessor)):
        raise ValueError("Static upgrade requires distinct confirmed FIT-AP serial identities")
    closed = {row["address_id"] for row in previous.get("management_address_periods", ()) if row["closed_at_ns"] is not None}
    old_address, = (row["address_id"] for row in previous["management_addresses"]
                    if row["device_id"] == predecessor and row["role"] == "PRIMARY" and row["address_id"] not in closed)
    # Match the native exporter witness without resolving its machine-local
    # Task/Session IDs against the receiving machine's evidence stores.
    identity_bytes = json.dumps((terminal["mac"], old_identity["serial"])).encode("ascii")
    proof = urlsafe_b64encode(sha256(identity_bytes).digest()).decode("ascii").rstrip("=")
    reference_pattern = (r"AC_FIT_AP_RESOURCES task=[1-9][0-9]{0,18} session=[1-9][0-9]{0,18} receipt=[0-9a-f]{64}"
                         rf" replaces={predecessor}/{old_address}/{proof}")
    if re.fullmatch(reference_pattern, installed["evidence_reference"]) is None:
        raise ValueError("Static upgrade FIT-AP replacement lacks the matching native discovery reference")

    # The selected edge authorizes the installation. Remaining claimants can block it.
    new_device, = delta["devices"]
    claimants = {row["device_id"] for row in previous["management_addresses"]
                 if row["address"] == address["address"] and row["address_id"] not in closed}
    same_ac = {row["fit_ap_id"] for row in previous["fit_ap_ac"] if row["ac_id"] == ac}
    claimants.update(row["device_id"] for row in previous["devices"]
                     if row["name"] == new_device["name"] and row["device_id"] in same_ac)
    incoming = {row["new_device_id"]: row["old_device_id"] for row in previous.get("device_replacements", ())}
    chain = {predecessor}
    tail = predecessor
    while tail in incoming:
        tail = incoming[tail]
        chain.add(tail)
    if claimants - chain:
        raise ValueError("Static upgrade FIT-AP replacement conflicts with another registered installation")


def compare_static_upgrade(base:bytes,target:bytes,*,site_id:int,allow_existing:bool):
    previous=preflight_static_snapshot(base,expected_site_id=site_id)
    following=preflight_static_snapshot(target,expected_site_id=site_id)
    if previous.records.get(PLAN_GENERATION_TABLE) != following.records.get(PLAN_GENERATION_TABLE):
        raise ValueError("Static upgrade cannot change the local unattended plan generation")
    replacement = _fit_ap_replacement_delta(previous.records, following.records, allow_existing=allow_existing)
    if replacement is not None:
        return previous, following, replacement
    reassignments = _fit_ap_reassignments(previous.records, following.records, allow_existing=allow_existing)
    reassigned = {row["fit_ap_id"] for row in reassignments}
    if previous.records.get("fit_ap_segment_assignment_periods") != following.records.get("fit_ap_segment_assignment_periods"):
        raise ValueError("Static upgrade cannot change FIT-AP segment periods")
    if previous.records.get("device_organization_periods") != following.records.get("device_organization_periods"):
        raise ValueError("Static upgrade cannot change device organization periods")
    if previous.records.get("management_address_periods") != following.records.get("management_address_periods"):
        raise ValueError("Static upgrade cannot change management address periods")
    if previous.records.get(MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE) != following.records.get(MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE):
        raise ValueError("Static upgrade cannot change management address role swap history")
    if previous.records.get("fit_ap_point_metadata") != following.records.get("fit_ap_point_metadata"):
        raise ValueError("Static upgrade cannot change FIT-AP point metadata")
    if any(previous.records.get(table) != following.records.get(table) for table in foundation.VEHICLE_OPERATING_SCOPE_FIELDS):
        raise ValueError("edit vehicle operating scope through the native vehicle workspace")
    previous_tables,following_tables=set(previous.records),set(following.records)
    assignment_tables={"vehicle_device_address_assignments"}
    added_tables = following_tables - previous_tables
    new_plan_extension = (_PLAN_TABLES.isdisjoint(previous_tables) and previous_tables <= following_tables
                          and _BASE_PLAN_TABLES < added_tables <= _PLAN_TABLES)
    new_mesh_extension=("unattended_plan_mesh_targets" not in previous_tables and "unattended_plan_options" in previous_tables
                        and following_tables==previous_tables|{"unattended_plan_mesh_targets"})
    new_ac_extension = (_AC_PLAN_TABLE not in previous_tables and "unattended_plan_options" in previous_tables
                        and previous_tables <= following_tables and _AC_PLAN_TABLE in following_tables
                        and following_tables - previous_tables <= {_AC_PLAN_TABLE, "unattended_plan_mesh_targets"})
    new_switch_extension = (_SWITCH_PLAN_TABLE not in previous_tables and "unattended_plan_options" in previous_tables
                            and previous_tables <= following_tables and _SWITCH_PLAN_TABLE in added_tables
                            and added_tables <= _PLAN_TABLES - _BASE_PLAN_TABLES)
    new_dedicated_extension = ("unattended_plan_options" in previous_tables and previous_tables <= following_tables
                               and DEDICATED_PLAN_TABLE in added_tables and added_tables <= _PLAN_TABLES - _BASE_PLAN_TABLES)
    new_radio_extension = ("unattended_plan_options" in previous_tables and previous_tables <= following_tables
                           and MR_RADIO_PLAN_TABLE in added_tables and added_tables <= _PLAN_TABLES - _BASE_PLAN_TABLES)
    new_assignment_extension=(assignment_tables.isdisjoint(previous_tables) and following_tables==previous_tables|assignment_tables
                              and "vehicles" in previous_tables)
    new_replacement_extension = ("device_replacements" not in previous_tables
                                 and following_tables == previous_tables | {"device_replacements"})
    new_reassignment_extension = (bool(reassignments) and previous_tables < following_tables
                                  and added_tables <= {"fit_ap_assignment_periods", "fit_ap_controller_transitions"})
    if (not previous.records.get("site_profile") or previous_tables!=following_tables
            and not (allow_existing and (new_plan_extension or new_assignment_extension or new_mesh_extension
                                         or new_ac_extension or new_switch_extension or new_dedicated_extension
                                         or new_radio_extension or new_replacement_extension or new_reassignment_extension))):
        raise ValueError("Static upgrade requires identical complete schema; explicit extension activation is separate")
    delta={}
    if reassignments:
        delta[FIT_AP_CONTROLLER_REASSIGNMENTS] = reassignments
    plan_changed=(new_plan_extension or new_mesh_extension or new_ac_extension or new_switch_extension or new_dedicated_extension or new_radio_extension or any(previous.records.get(table,())!=following.records.get(table,())
                                          for table in _PLAN_TABLES))
    if plan_changed:
        if not allow_existing or not following.records.get("unattended_plan_options"):
            raise ValueError("Static upgrade cannot remove or silently clear the unattended plan")
        # The full saved plan is replaced atomically; no per-row merge or
        # guesses about omitted targets, and never starts collection.
        delta["unattended_plan_changes"]=[following.records["unattended_plan_options"][0]]
    retired_previous_orgs={row["org_id"] for row in previous.records.get("organization_retirements",())}
    for table,columns,_ in _projections(following):
        if table in _PLAN_TABLES or table in _FIT_AP_REASSIGNMENT_TABLES:
            continue
        if table not in previous.records:
            if table in following.records:
                delta[table]=list(following.records[table])
            continue
        old={_row_key(table,row,columns):row for row in previous.records[table]}
        new={_row_key(table,row,columns):row for row in following.records[table]}
        if any(key not in new for key in old):
            raise ValueError("Static upgrade cannot omit an existing resource")
        for key,row in old.items():
            after=new[key]
            if after==row:
                continue
            if table == "fit_ap_ac" and row["fit_ap_id"] in reassigned:
                continue
            if allow_existing and table=="site_profile" and {**row,"display_name":after["display_name"]}==after:
                label=after["display_name"]
                if label!=label.strip() or not 1<=len(label)<=255 or any(ord(c)<32 or ord(c)==127 for c in label):
                    raise ValueError("invalid new site display name")
                delta.setdefault("site_renames",[]).append(after)
            elif (allow_existing and table=="device_metadata" and row["source"]==after["source"]=="USER_CONFIRMED"
                  and after["device_id"]==row["device_id"] and after["updated_at_ns"]>row["updated_at_ns"]):
                # Only an exact common canonical base can reach here; local
                # independently confirmed differences must never be won by
                # comparing timestamps. Revision is monotonic within source.
                delta.setdefault("device_metadata_updates",[]).append(after)
            elif (allow_existing and table=="device_engineering_attributes"
                  and after["device_id"]==row["device_id"]
                  and after["updated_at_ns"]>row["updated_at_ns"]):
                # Engineering attributes are user-confirmed Static facts with
                # the same monotonic revision contract as device metadata.
                delta.setdefault("device_engineering_updates",[]).append(after)
            elif allow_existing and table=="organizations" and {**row,"name":after["name"]}==after:
                if row["org_id"] in retired_previous_orgs:
                    raise ValueError("retired organization cannot be renamed")
                delta.setdefault("organization_renames",[]).append(after)
            elif (allow_existing and table=="devices" and not row["retired"]
                  and {**row,"name":after["name"],"retired":after["retired"]}==after):
                # An active source device may be renamed and then retired
                # between two exported versions. Review and apply both
                # existing safe operations; never edit a previously retired
                # identity or change kind, organization, address or relation.
                if after["name"]!=row["name"]:
                    delta.setdefault("device_renames",[]).append(after)
                if after["retired"]:
                    delta.setdefault("device_retirements",[]).append(after)
            else:
                raise ValueError("Static upgrade cannot modify an existing identity, association or protected resource")
        delta[table]=[row for key,row in new.items() if key not in old]
        if table in _FIXED and delta[table] and not (allow_existing and table=="organization_retirements"):
            raise ValueError("Static upgrade cannot alter existing site configuration or retirement history")
        if table in _ALLOCATED and delta[table]:
            # The previous implementation rescanned every old ID for every
            # added row. The once-computed exact old maximum gives identical
            # gap/high-water semantics with linear work in both snapshots.
            highest=max((key[0] for key in old),default=0)
            if any(row[columns[0]]<=highest for row in delta[table]):
                raise ValueError("Static upgrade cannot fill historical integer ID gaps")
    new_devices={row["device_id"] for row in delta.get("devices",())}
    if any(not allow_existing or row["new_device_id"] not in new_devices
           for row in delta.get("device_replacements", ())):
        raise ValueError("Static upgrade replacement requires a newly allocated successor")
    seen_orgs=set()
    renamed_orgs={row["org_id"] for row in delta.get("organization_renames",())}
    for row in previous.records["organizations"]:
        if row["org_id"] not in renamed_orgs:
            seen_orgs.add((row["parent_org_id"],row["kind"],row["name"]))
    for row in [*delta.get("organizations",()),*delta.get("organization_renames",())]:
        key=(row["parent_org_id"],row["kind"],row["name"])
        if key in seen_orgs:
            raise ValueError("Static upgrade new organization duplicates an existing business identity")
        seen_orgs.add(key)
    addresses={row["device_id"]:{} for row in following.records["devices"]}
    for row in following.records["management_addresses"]:
        addresses[row["device_id"]][row["role"]]=row["address"]
    def device_key(row):
        return (row["kind"],row["org_id"],row["name"],
                addresses[row["device_id"]].get("PRIMARY"),addresses[row["device_id"]].get("BACKUP"))
    renamed_devices={row["device_id"] for row in delta.get("device_renames",())}
    identities={device_key(row) for row in previous.records["devices"] if row["device_id"] not in renamed_devices}
    existing_devices={row["device_id"]:row for row in previous.records["devices"]}
    final_devices={row["device_id"]:row for row in following.records["devices"]}
    predecessors = {row["new_device_id"]: final_devices[row["old_device_id"]]
                    for row in delta.get("device_replacements", ())}
    active_installations = ({device_key(final_devices[identity])[:4] for identity in existing_devices
                             if not final_devices[identity]["retired"]} if predecessors else set())
    for row in [*delta.get("devices",()),*delta.get("device_renames",())]:
        key=device_key(row)
        predecessor = predecessors.get(row["device_id"])
        if (key in identities and (predecessor is None or device_key(predecessor) != key)
                or predecessor is not None and key[:4] in active_installations):
            raise ValueError("Static upgrade new device duplicates an existing business identity")
        identities.add(key)
        if predecessors and not row["retired"]:
            active_installations.add(key[:4])
    if any(row["retired"] for row in delta.get("devices",())):
        raise ValueError("new device upgrade rows must be active")
    # First confirmations use separate delta keys from witnessed reassignments.
    for table,confirmation in (("fit_ap_ac","fit_ap_ac_confirmations"),("fit_ap_segments","fit_ap_segment_confirmations")):
        additions=[row for row in delta.get(table,()) if row["fit_ap_id"] not in new_devices]
        prior_associated={row["fit_ap_id"] for row in previous.records.get(table,())}
        if additions:
            if not allow_existing or any(row["fit_ap_id"] in prior_associated
                    or existing_devices[row["fit_ap_id"]]["retired"]
                    or final_devices[row["fit_ap_id"]]["retired"] for row in additions):
                raise ValueError("Static upgrade requires an active existing FIT-AP with no preceding association")
            delta[confirmation]=additions
            delta[table]=[row for row in delta[table] if row["fit_ap_id"] in new_devices]
    confirmations=[row for row in delta.get("device_metadata",()) if row["device_id"] not in new_devices]
    if confirmations and not allow_existing:
        raise ValueError("Static upgrade cannot add or rewrite an independent existing device confirmation")
    if confirmations:
        delta["device_metadata_confirmations"]=confirmations
        delta["device_metadata"]=[row for row in delta["device_metadata"] if row["device_id"] in new_devices]
        if any(all(row[key] is None for key in ("vendor","model","serial")) for row in confirmations):
            raise ValueError("new existing device archive requires confirmed metadata")
    if any(row["source"]!="USER_CONFIRMED" or row["device_id"] not in existing_devices
           or existing_devices[row["device_id"]]["retired"] or final_devices[row["device_id"]]["retired"]
           for row in [*confirmations,*delta.get("device_metadata_updates",())]):
        raise ValueError("only active exact existing devices permit confirmed archive updates")
    if any(row["device_id"] not in existing_devices
           or existing_devices[row["device_id"]]["retired"] or final_devices[row["device_id"]]["retired"]
           for row in delta.get("device_engineering_updates",())):
        raise ValueError("only active exact existing devices permit engineering updates")
    roles=set()
    for row in following.records["management_addresses"]:
        key=(row["device_id"],row["role"])
        if key in roles:
            raise ValueError("Static upgrade requires unique management address roles")
        roles.add(key)
    retired_devices={row["device_id"] for row in delta.get("device_retirements",())}
    if retired_devices and "fit_ap_mac_periods" in previous.records:
        now = time_ns()
        if any(retired_devices.intersection((row["fit_ap_id"], row["ac_id"]))
               and (row["effective_until_ns"] is None or row["effective_until_ns"] > now)
               for row in previous.records["fit_ap_mac_periods"]):
            raise ValueError("retire devices with active FIT-AP MAC evidence through native device management")
    if (any(final_devices[row["ac_id"]]["retired"] for row in [*delta.get("fit_ap_ac",()),*delta.get("fit_ap_ac_confirmations",())])
        or any(final_devices[row["device_id"]]["retired"] for table in ("management_addresses","ports")
               for row in delta.get(table,()))):
        raise ValueError("Static upgrade cannot attach new resources to retired devices")
    if any(row["ac_id"] in retired_devices and not final_devices[row["fit_ap_id"]]["retired"]
           for row in following.records["fit_ap_ac"]):
        raise ValueError("current FIT-AP association must be reconciled before retiring AC")
    retired_orgs={row["org_id"] for row in delta.get("organization_retirements",())}
    old_orgs={row["org_id"]:row for row in previous.records["organizations"]}
    if any(org not in old_orgs or old_orgs[org]["kind"]=="line" or old_orgs[org]["parent_org_id"] is None
           or org in renamed_orgs for org in retired_orgs):
        raise ValueError("organization retirement must retain existing non-line identity and label")
    if retired_orgs and (any(row["parent_org_id"] in retired_orgs for row in following.records["organizations"])
        or any(row["org_id"] in retired_orgs for row in following.records["devices"])
        or any(row["home_org_id"] in retired_orgs for row in following.records.get("vehicles",()))
        or any(row["from_org_id"] in retired_orgs or row["to_org_id"] in retired_orgs for row in following.records.get("rail_segments",()))):
        raise ValueError("organization is referenced and must be retained")
    if not any(delta.values()):
        raise ValueError("Static upgrade contains no new resources")
    return previous,following,delta


def compare_additive_static(base:bytes,target:bytes,*,site_id:int):
    return compare_static_upgrade(base,target,site_id=site_id,allow_existing=False)


def create_static_upgrade(base:bytes,target:bytes,*,site_id:int)->bytes:
    # Both forms require exactly the same full snapshot preflight. A
    # successful Schema-2 comparison is also additive when it contains only
    # ordinary new table rows. Avoid parsing both snapshots again merely
    # because an existing confirmed resource or retirement changed.
    previous,following,delta=compare_static_upgrade(base,target,site_id=site_id,allow_existing=True)
    schema=MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA if MR_RADIO_PLAN_TABLE in following.records else DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA if DEDICATED_PLAN_TABLE in following.records else SWITCH_UNATTENDED_SNAPSHOT_SCHEMA if _SWITCH_PLAN_TABLE in following.records else AC_UNATTENDED_SNAPSHOT_SCHEMA if _AC_PLAN_TABLE in following.records else 12 if "device_replacements" in following.records else 10 if "unattended_plan_mesh_targets" in delta else 9 if "vehicle_device_address_assignments" in delta else 2 if any(
        rows and (key not in previous.records or key in {"organization_retirements", "device_engineering_updates"})
        for key,rows in delta.items()) else 1
    raw=_canonical({"kind":_KIND,"schema":schema,"site_id":encode_id(site_id),
        "base_snapshot_sha256":sha256(base).hexdigest(),"target_snapshot_sha256":sha256(target).hexdigest(),
        "target":json.loads(target)})
    if len(raw)>MAX_UPGRADE_BYTES:
        raise ValueError("Static upgrade exceeds bounded package size")
    return raw


def read_static_upgrade(raw:bytes,*,site_id:int):
    if type(raw) is not bytes or not 0<len(raw)<=MAX_UPGRADE_BYTES:
        raise ValueError("Static upgrade bytes exceed bound")
    try:
        value=json.loads(raw)
        if _canonical(value)!=raw:
            raise ValueError("noncanonical upgrade")
    except (ValueError,TypeError,UnicodeError,RecursionError) as exc:
        raise ValueError("invalid Static version upgrade package") from exc
    if (type(value) is not dict or set(value)!=_FIELDS or value["kind"]!=_KIND
        or type(value["schema"]) is not int or value["schema"] not in (1,2,9,10,12,*_ENDPOINT_SCHEMAS) or decode_id(value["site_id"])!=site_id
        or any(type(value[key]) is not str or not re.fullmatch(r"[0-9a-f]{64}",value[key])
               for key in ("base_snapshot_sha256","target_snapshot_sha256"))):
        raise ValueError("exact versioned Static upgrade for selected site required")
    target=_canonical(value["target"])
    if sha256(target).hexdigest()!=value["target_snapshot_sha256"]:
        raise ValueError("Static upgrade target digest differs")
    snapshot = preflight_static_snapshot(target, expected_site_id=site_id)
    schema = value["schema"]
    if (schema == MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA) != (MR_RADIO_PLAN_TABLE in snapshot.records):
        raise ValueError("Static upgrade MR radio plan schema differs from its target")
    if schema != MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA and (schema == DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA) != (DEDICATED_PLAN_TABLE in snapshot.records):
        raise ValueError("Static upgrade dedicated plan schema differs from its target")
    if schema not in (MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA, DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA) and (schema == SWITCH_UNATTENDED_SNAPSHOT_SCHEMA) != (_SWITCH_PLAN_TABLE in snapshot.records):
        raise ValueError("Static upgrade switch plan schema differs from its target")
    if schema not in _ENDPOINT_SCHEMAS[1:] and (schema == AC_UNATTENDED_SNAPSHOT_SCHEMA) != (_AC_PLAN_TABLE in snapshot.records):
        raise ValueError("Static upgrade AC plan schema differs from its target")
    if schema not in _ENDPOINT_SCHEMAS and (schema == 12) != ("device_replacements" in snapshot.records):
        raise ValueError("Static upgrade replacement schema differs from its target")
    return value["base_snapshot_sha256"],value["target_snapshot_sha256"],target


def _verify_rows(db,snapshot):
    records = snapshot.records
    for table,columns,_ in _projections(snapshot):
        if table not in records:
            continue
        order=",".join(columns[:2]) if table in {"fit_ap_segments", "unattended_plan_targets", DEDICATED_PLAN_TABLE,
                                               *foundation.VEHICLE_OPERATING_SCOPE_FIELDS} else columns[0]
        expected=[tuple(row[col] for col in columns) for row in records[table]]
        if db.execute(f"SELECT {','.join(columns)} FROM {table} ORDER BY {order}").fetchall()!=expected:
            raise ValueError("Static upgrade exact transactional resource readback differs")


def _static_snapshot(site):
    return site._export_complete_static_snapshot()


def _apply_fit_ap_reassignments(db, rows):
    _, columns, _ = FIT_AP_CONTROLLER_TRANSITION_PROJECTIONS[0]
    for row in rows:
        ap, old_ac, new_ac, period = (row[field] for field in ("fit_ap_id", "previous_ac_id", "ac_id", "assignment_period"))
        if db.execute("UPDATE fit_ap_ac SET ac_id=? WHERE fit_ap_id=? AND ac_id=?", (new_ac, ap, old_ac)).rowcount != 1:
            raise ValueError("Static upgrade FIT-AP controller changed before application")
        db.execute("""INSERT INTO fit_ap_assignment_periods(fit_ap_id,assignment_period) VALUES (?,?)
                      ON CONFLICT(fit_ap_id) DO UPDATE SET assignment_period=excluded.assignment_period""", (ap, period))
        db.execute(f"INSERT INTO fit_ap_controller_transitions({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                   tuple(row[column] for column in columns))
        close_fit_ap_mac_periods_for_lifecycle(db, fit_ap_id=ap, at_ns=row["effective_from_ns"])


def apply_static_upgrade(site,raw:bytes,*,expected_base:str,site_label_guard=None,allow_history_schema=False,
                         allow_mac_period_schema=False,before_commit=None):
    """Apply an exact-base upgrade in the caller's native Static writer."""
    site_id=require_id(site.site_id)
    base_digest,target_digest,target=read_static_upgrade(raw,site_id=site_id)
    base=_static_snapshot(site)
    if sha256(base).hexdigest()!=base_digest or base_digest!=expected_base:
        raise ValueError("Static upgrade requires the exact preceding enrolled snapshot")
    previous,following,delta=compare_static_upgrade(base,target,site_id=site_id,allow_existing=json.loads(raw)["schema"] in (2,9,10,12,*_ENDPOINT_SCHEMAS))
    reassignments = delta.get(FIT_AP_CONTROLLER_REASSIGNMENTS, ())
    replaces_fit_ap = bool(delta.get("fit_ap_mac_periods"))
    if allow_mac_period_schema:
        raise ValueError("Static upgrade FIT-AP replacement requires the existing MAC history table")
    if replaces_fit_ap and isinstance(site, foundation.PersistentIntegerSite) and not callable(before_commit):
        raise PermissionError("persistent FIT-AP replacement requires a confirmed Static publication")
    new_history = reassignments and "fit_ap_controller_transitions" not in previous.records
    if new_history and not allow_history_schema:
        raise FitApControllerHistorySchemaRequired()
    with ExitStack() as held,closing(site._open("static",writable=True)) as db,db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("PRAGMA defer_foreign_keys=ON")
        if "vehicle_device_address_assignments" in delta:
            foundation._create_vehicle_assignment_schema(db)
        if "device_replacements" in delta and not replacement_schema_present(db):
            db.execute(DEVICE_REPLACEMENTS_DDL)
        _verify_rows(db,previous)
        if reassignments:
            if new_history:
                db.execute(FIT_AP_CONTROLLER_TRANSITION_DDL)
            if "fit_ap_assignment_periods" not in previous.records:
                db.execute(foundation._FIT_AP_ASSIGNMENT_PERIOD_DDL)
            highwater = db.execute("SELECT seq FROM sqlite_sequence WHERE name='fit_ap_controller_transitions'").fetchone()
            if highwater and reassignments[0]["transition_id"] <= highwater[0]:
                raise ValueError("Static upgrade would reuse a consumed FIT-AP controller transition ID")
            _apply_fit_ap_reassignments(db, reassignments)
        if delta.get("site_renames"):
            if not callable(site_label_guard) or len(delta["site_renames"])!=1:
                raise PermissionError("site label version upgrade requires the registered sibling name guard")
            revision=delta["site_renames"][0]
            held.enter_context(site_label_guard(revision["display_name"]))
            db.execute("UPDATE site_profile SET display_name=? WHERE site_id=?",(revision["display_name"],site_id))
        if delta.get("organization_retirements"):
            # Same exact conservative native evidence rule as ordinary
            # retirement. Hold the rollback readers until Static commits.
            site._hold_no_collection_evidence(held)
        for row in delta.get("organization_renames",()):
            db.execute("UPDATE organizations SET name=? WHERE org_id=?",(row["name"],row["org_id"]))
        for row in delta.get("device_renames",()):
            db.execute("UPDATE devices SET name=? WHERE device_id=?",(row["name"],row["device_id"]))
        for row in delta.get("device_retirements",()):
            db.execute("UPDATE devices SET retired=1 WHERE device_id=? AND retired=0",(row["device_id"],))
        for row in delta.get("device_metadata_updates",()):
            db.execute("UPDATE device_metadata SET vendor=?,model=?,serial=?,source=?,updated_at_ns=? WHERE device_id=?",
                       tuple(row[key] for key in ("vendor","model","serial","source","updated_at_ns","device_id")))
        for row in delta.get("device_engineering_updates",()):
            db.execute("""UPDATE device_engineering_attributes
                       SET project_phase=?,debugging_status=?,work_scope_status=?,updated_at_ns=?
                       WHERE device_id=?""",
                       tuple(row[key] for key in ("project_phase","debugging_status","work_scope_status","updated_at_ns","device_id")))
        highwater=dict(db.execute("SELECT name,seq FROM sqlite_sequence"))
        for table,columns,_ in _projections(following):
            if table in _PLAN_TABLES:
                continue
            rows=delta.get(table,())
            confirmations={"device_metadata":"device_metadata_confirmations",
                           "fit_ap_ac":"fit_ap_ac_confirmations","fit_ap_segments":"fit_ap_segment_confirmations"}
            if table in confirmations:
                rows=[*rows,*delta.get(confirmations[table],())]
            if table in _ALLOCATED and any(row[columns[0]]<=highwater.get(table,0) for row in rows):
                raise ValueError("Static upgrade would reuse a consumed integer ID")
            if rows:
                db.executemany(f"INSERT INTO {table}({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                               [tuple(row[col] for col in columns) for row in rows])
        if delta.get("unattended_plan_changes"):
            if not _unattended_schema_present(db):
                _create_unattended_plan_schema(db, include_mesh="unattended_plan_mesh_targets" in following.records,
                                               include_ac=_AC_PLAN_TABLE in following.records,
                                               include_switch=_SWITCH_PLAN_TABLE in following.records,
                                               include_dedicated=DEDICATED_PLAN_TABLE in following.records,
                                               include_radio=MR_RADIO_PLAN_TABLE in following.records)
            elif "unattended_plan_mesh_targets" in following.records and "unattended_plan_mesh_targets" not in previous.records:
                db.execute(_MESH_TARGETS_DDL)
            if _AC_PLAN_TABLE in following.records and not _ac_plan_schema_present(db):
                db.execute(_AC_TARGETS_DDL)
            if _SWITCH_PLAN_TABLE in following.records and not _switch_plan_schema_present(db):
                db.execute(_SWITCH_TARGETS_DDL)
            if DEDICATED_PLAN_TABLE in following.records and not _dedicated_plan_schema_present(db):
                db.execute(_DEDICATED_TARGETS_DDL)
            if MR_RADIO_PLAN_TABLE in following.records and not _radio_plan_schema_present(db):
                db.execute(_RADIO_TARGETS_DDL)
            plan={**following.records["unattended_plan_options"][0],"quick_ping":[],"heartbeat":[],"mr_mesh_link":[]}
            for row in following.records["unattended_plan_targets"]:
                plan[row["operation"].lower()].append({"device_id":row["device_id"],"address_id":row["address_id"]})
            for row in following.records.get("unattended_plan_mesh_targets",()):plan["mr_mesh_link"].append({"device_id":row["device_id"],"address_id":row["address_id"]})
            if following.records.get(_AC_PLAN_TABLE):
                plan[AC_PLAN_FIELD] = [{key: row[key] for key in ("device_id", "address_id", "role", "address")}
                                       for row in following.records[_AC_PLAN_TABLE]]
            if following.records.get(_SWITCH_PLAN_TABLE):
                plan[SWITCH_PLAN_FIELD] = [{key: row[key] for key in ("operation", "device_id", "address_id", "role", "address")}
                                           for row in following.records[_SWITCH_PLAN_TABLE]]
            plan.update(dedicated_plan_targets(following.records.get(DEDICATED_PLAN_TABLE, ())))
            if following.records.get(MR_RADIO_PLAN_TABLE):
                plan[MR_RADIO_PLAN_FIELD] = [{key: row[key] for key in MR_RADIO_TARGET_FIELDS}
                                             for row in following.records[MR_RADIO_PLAN_TABLE]]
            _validate_target_pairs(db,plan,active=False)
            _replace_plan(db,plan)
            if _read_plan(db,site_id,present=True)!=plan:
                raise ValueError("Static upgrade saved unattended plan readback differs")
        _verify_rows(db,following)
        if (reassignments or replaces_fit_ap) and site._export_complete_static_snapshot(connection=db) != target:
            raise ValueError("upgraded Static canonical snapshot differs before commit")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None or db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
            raise ValueError("upgraded Static database integrity check failed")
        if replaces_fit_ap and before_commit is not None:
            before_commit(target)
    if sha256(_static_snapshot(site)).hexdigest()!=target_digest:
        raise ValueError("upgraded Static canonical snapshot differs")
    return static_upgrade_counts(delta)
