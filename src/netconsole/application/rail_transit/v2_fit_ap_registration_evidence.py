"""Physical identity checks after the shared original AC row verifier.

This pure boundary neither allocates an AP nor grants write authority. The
caller must hold the unified Product lease and writer gate while obtaining the
current observation and invoking the independently owned Static transaction.
"""

from dataclasses import dataclass
from hashlib import sha256
import json

from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.core.v2_integer_identity import require_id
from netconsole.parsers.h3c.ac.wlan_ap_address_parser import parse_wlan_ap_addresses
from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list
from netconsole.repositories.v2_persistent_fit_ap_subjects import VerifiedAcInventoryRow


@dataclass(frozen=True, slots=True)
class VerifiedFitApRegistrationIdentity:
    observation: VerifiedAcInventoryRow
    apid: int
    name: str
    mac: str
    serial: str


def verify_fit_ap_registration_identity(evidence, payload, *, site_id, ac_id, current):
    """Require same original/current observation and unique same-round MAC/SN.

    ``current`` is a server-owned VerifiedAcInventoryRow freshly reread under
    the same writer gate, never a client freshness claim. No guessed TTL, IP
    identity, AP address entity or cross-command name fallback is introduced.
    """
    require_id(site_id)
    require_id(ac_id)
    if type(evidence) is not VerifiedAcInventoryRow or type(current) is not VerifiedAcInventoryRow:
        raise ValueError("verified original and current AC rows required")
    if (evidence.site_id, evidence.ac_id) != (site_id, ac_id) or current != evidence:
        raise ValueError("AC registration observation is stale or belongs to another scope")
    if type(payload) is not bytes or sha256(payload).hexdigest() != evidence.raw_sha256:
        raise ValueError("AC registration original body differs")
    outputs = json.loads(payload)
    text = outputs.get("display wlan ap all")
    if (evidence.observation_kind != "INVENTORY" or type(text) is not str
            or not 1 <= evidence.observation_ordinal <= len(text.splitlines())
            or sha256(text.encode()).hexdigest() != evidence.command_sha256
            or text.splitlines()[evidence.observation_ordinal - 1] != evidence.original_line
            or sha256(evidence.original_line.encode()).hexdigest() != evidence.line_sha256):
        raise ValueError("AC registration original row differs")
    chosen = parse_wlan_ap_list(evidence.original_line)
    if len(chosen) != 1:
        raise ValueError("AC registration inventory row is unproven")
    row = chosen[0]
    name, serial = row.get("ap_name"), fit_ap_serial_identity_key(row.get("serial_number"))
    apid_text = row.get("apid")
    if not name or not serial or type(apid_text) is not str or not apid_text.isascii() or not apid_text.isdecimal():
        raise ValueError("AC registration APID and serial are required")
    apid = require_id(int(apid_text))
    inventory = parse_wlan_ap_list(text)
    if (sum(item.get("ap_name") == name for item in inventory) != 1
            or sum(item.get("apid") == apid_text for item in inventory) != 1
            or sum(fit_ap_serial_identity_key(item.get("serial_number")) == serial for item in inventory) != 1):
        raise ValueError("AC registration inventory identity is ambiguous")
    address_text = outputs.get("display wlan ap all address")
    if type(address_text) is not str:
        raise ValueError("AC registration MAC evidence is unavailable")
    addresses = [item for line in address_text.splitlines() for item in parse_wlan_ap_addresses(line).values()]
    matches = [item for item in addresses if item.get("ap_name") == name]
    if len(matches) != 1:
        raise ValueError("AC registration MAC evidence is ambiguous")
    mac = normalize_mac_key(matches[0].get("ap_mac"))
    if (not mac or mac == "000000000000" or int(mac[:2], 16) & 1
            or sum(normalize_mac_key(item.get("ap_mac")) == mac for item in addresses) != 1):
        raise ValueError("AC registration physical MAC is unproven")
    return VerifiedFitApRegistrationIdentity(evidence, apid, name, mac, serial)


def registration_observation(identity):
    """Adapt already verified identity to A's transaction input, without writing.

    The writer must still provide A's verifier callback; constructing this value
    does not authorize registration or replace re-verification under its gate.
    """
    from netconsole.repositories.v2_fit_ap_static_registration import FitApRegistrationObservation

    if type(identity) is not VerifiedFitApRegistrationIdentity:
        raise ValueError("verified FIT-AP registration identity required")
    row = identity.observation
    return FitApRegistrationObservation(
        row.site_id, row.task_id, row.session_id, row.source_id, row.generation_id, row.ac_id,
        row.observation_kind, row.observation_ordinal, row.observed_at_ns, row.receipt_sha256,
        row.raw_sha256, row.command_sha256, row.line_sha256, identity.name, "H3C", identity.serial, identity.mac,
    )
