"""Pure single-link projection for a validated native Syslog callback; not installed.

The native owner supplies the exact current admission and an independently
verified reporter binding. These DTO checks do not authenticate arbitrary
callers. No history, storage, network, MR-online state or authorization here.
"""
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import ip_address

from netconsole.core.v2_integer_identity import require_id
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt, IntegerSyslogEnvelope, IntegerSyslogRawAdmission,
)
from netconsole.services.local_network_services.syslog_facts_parser import _payload_fields
from netconsole.services.local_network_services.v2_syslog_radio_event import classify_verified_syslog_radio_event


def _require_projection_source_ip(envelope):
    """Projection domain: exact, bounded canonical IP without an IPv6 zone.

    Ingress validates an exact string but preserves its spelling and can accept
    scoped IPv6. Do not normalize its original frame here. This not-installed
    projection deliberately declines zone-qualified/noncanonical spellings;
    their Raw remains valid under the separate ingress contract.
    """
    value = envelope.source_ip
    if type(value) is not str or not 1 <= len(value) <= 45 or "%" in value:
        raise ValueError("canonical unscoped source IP string required")
    try:
        canonical = str(ip_address(value))
    except ValueError:
        raise ValueError("canonical unscoped source IP string required") from None
    if value != canonical:
        raise ValueError("canonical unscoped source IP string required")


@dataclass(frozen=True, slots=True)
class VerifiedNativeSyslogReporter:
    """Trusted Core readback bound to one original frame, not an identity issuer.

    Construct only after independent exact reporter endpoint verification.
    Keeping the full immutable envelope binds transport, source and receive time
    as well as payload. A matching IP alone does not grant this binding.
    """
    envelope: IntegerSyslogEnvelope
    receipt: IntegerSyslogDurableReceipt
    device_id: int
    address_id: int
    role: str
    source_id: int
    generation_id: int
    local_device_id: int

    def __post_init__(self):
        if type(self.envelope) is not IntegerSyslogEnvelope or type(self.receipt) is not IntegerSyslogDurableReceipt:
            raise ValueError("exact native frame and receipt required")
        _require_projection_source_ip(self.envelope)
        for value in (self.device_id, self.address_id, self.source_id, self.generation_id, self.local_device_id):
            require_id(value)
        if type(self.role) is not str or self.role not in ("PRIMARY", "BACKUP"):
            raise ValueError("exact reporter role required")


@dataclass(frozen=True, slots=True)
class NativeSyslogLinkEvidence:
    site_id: int
    run_id: int
    session_id: int
    raw_stream_id: int
    sequence: int
    raw_sha256: str
    raw_byte_length: int
    received_ns: int
    reporter_device_id: int
    reporter_address_id: int
    reporter_role: str
    source_id: int
    generation_id: int
    local_device_id: int
    event_type: str
    link_state: str
    interface_name: str
    peer_mac: str
    reported_rssi: int
    semantics: str = "REPORTED_SINGLE_LINK_ONLY"


def _project_native_syslog_link_once(envelope, receipt, *, admission, reporter):
    """Project one complete reported WMESH link event, never MR online/READY.

    Invalid, unrelated, partial or unbound evidence raises ValueError. The
    caller retains its native receipt and decides how to handle rejection;
    this function cannot mark a task successful or change receiver lifecycle.
    """
    if (type(envelope) is not IntegerSyslogEnvelope or type(receipt) is not IntegerSyslogDurableReceipt
            or type(admission) is not IntegerSyslogRawAdmission
            or type(reporter) is not VerifiedNativeSyslogReporter):
        raise ValueError("exact native admission, frame, receipt and reporter required")
    _require_projection_source_ip(envelope)
    _require_projection_source_ip(reporter.envelope)
    if type(reporter.role) is not str or reporter.role not in ("PRIMARY", "BACKUP"):
        raise ValueError("exact reporter role required")
    scope = (envelope.site_id, envelope.run_id, envelope.session_id, envelope.raw_stream_id)
    if scope != (admission.site_id, admission.run_id, admission.session_id, admission.raw_stream_id):
        raise ValueError("frame differs from current native admission")
    if ((receipt.site_id, receipt.run_id, receipt.session_id, receipt.raw_stream_id, receipt.sequence,
         receipt.raw_sha256, receipt.raw_byte_length) !=
            (*scope, envelope.sequence, sha256(envelope.payload).hexdigest(), len(envelope.payload))):
        raise ValueError("durable receipt differs from original frame")
    if reporter.envelope != envelope or reporter.receipt != receipt:
        raise ValueError("reporter binding differs from original frame")
    # Reuse the same bounded strict parser as the native Facts publisher. Raw
    # remains unchanged; do not use a stripped message or preview as evidence.
    _payload_fields(envelope.payload)
    event = classify_verified_syslog_radio_event(envelope.payload, parsed=True)
    if event.event_type not in ("MESH_LINKUP", "MESH_LINKDOWN"):
        if event.state in ("MALFORMED", "PARTIAL", "RAW_ONLY"):
            raise ValueError("unknown or malformed frame")
        return None  # Valid unrelated frame; not evidence of packet loss.
    if (event.state != "PARSED" or event.family != "WMESH"
            or event.event_type not in ("MESH_LINKUP", "MESH_LINKDOWN")
            or not event.interface_name or len(event.interface_name) > 128
            or not event.peer_mac or len(event.peer_mac) > 32
            or type(event.reported_rssi) is not int):
        raise ValueError("complete single-link UP/DOWN evidence required")
    return NativeSyslogLinkEvidence(
        *scope, envelope.sequence, receipt.raw_sha256, receipt.raw_byte_length, envelope.received_ns,
        reporter.device_id, reporter.address_id, reporter.role, reporter.source_id,
        reporter.generation_id, reporter.local_device_id, event.event_type,
        "UP" if event.event_type == "MESH_LINKUP" else "DOWN", event.interface_name,
        event.peer_mac, event.reported_rssi,
    )


def project_native_syslog_link_evidence(envelope, receipt, *, admission, reporter):
    """Strict public E216 projection; unrelated frames still raise ValueError.

    All entry points run the same checks from original callback inputs. No
    prevalidated flag, caller-supplied classification or trust DTO is accepted.
    """
    result = _project_native_syslog_link_once(envelope, receipt, admission=admission, reporter=reporter)
    if result is None:
        raise ValueError("complete single-link UP/DOWN evidence required")
    return result
