"""Finite synchronous link observation delivery; not wired into Product.

Existing native owner serializes calls under its lock. Reporter verification is
upstream Core's responsibility. This consumer neither issues trust nor controls
Raw durability, receiver stop, workers, authorization or Deep MR readiness.
"""
from hashlib import sha256

from netconsole.application.rail_transit.v2_native_syslog_link_evidence import (
    VerifiedNativeSyslogReporter, _require_projection_source_ip, project_native_syslog_link_evidence,
)
from netconsole.application.rail_transit.v2_native_syslog_link_window import (
    NativeLinkWindowScope, NativeSyslogLinkWindow,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt, IntegerSyslogEnvelope, IntegerSyslogRawAdmission,
)
from netconsole.services.local_network_services.syslog_facts_parser import _payload_fields
from netconsole.services.local_network_services.v2_syslog_radio_event import classify_verified_syslog_radio_event


class NativeSyslogLinkDelivery:
    """One fixed admission to one privately owned link-only memory window.

    Return values are observation outcomes only: ACCEPTED, IGNORED_UNRELATED,
    INVALID or CLOSED. No result confirms Raw/task/receiver completion.
    """
    def __init__(self, *, admission, scope, capacity, max_gap_ns):
        if type(admission) is not IntegerSyslogRawAdmission or type(scope) is not NativeLinkWindowScope:
            raise ValueError("exact current native admission and link scope required")
        if (admission.site_id, admission.run_id, admission.session_id, admission.raw_stream_id) != (
                scope.site_id, scope.run_id, scope.session_id, scope.raw_stream_id):
            raise ValueError("native admission and window scope differ")
        self._admission = admission
        self._scope = scope
        self._window = NativeSyslogLinkWindow(scope, capacity=capacity, max_gap_ns=max_gap_ns)
        self._last_frame_sequence = None

    def close(self):
        """Close observation delivery only; not a receiver drain witness."""
        self._window.close()

    def snapshot(self):
        """Fresh point-in-time view; retained older snapshots are historical."""
        return self._window.snapshot()

    def deliver(self, envelope, receipt, *, reporter, current_admission, current_scope, observed_ns):
        """Never propagate observation errors into the native Raw publisher.

        Legitimate unrelated frames are ignored, not counted as packet loss.
        They do not bridge E217's physical sequence gap or prove continuity.
        No exception text or payload is retained in the bounded failure reason.
        """
        state = self._window.snapshot().state
        if state != "OPEN":
            return "CLOSED" if state == "CLOSED" else "INVALID"
        try:
            if (type(current_admission) is not IntegerSyslogRawAdmission
                    or current_admission != self._admission
                    or type(current_scope) is not NativeLinkWindowScope or current_scope != self._scope):
                raise ValueError("current owner scope changed")
            if (type(envelope) is not IntegerSyslogEnvelope or type(receipt) is not IntegerSyslogDurableReceipt
                    or type(reporter) is not VerifiedNativeSyslogReporter):
                raise ValueError("exact trusted callback inputs required")
            _require_projection_source_ip(envelope)
            _require_projection_source_ip(reporter.envelope)
            if type(reporter.role) is not str or reporter.role not in ("PRIMARY", "BACKUP"):
                raise ValueError("exact reporter role required")
            scope = self._scope
            if ((envelope.site_id, envelope.run_id, envelope.session_id, envelope.raw_stream_id)
                    != (scope.site_id, scope.run_id, scope.session_id, scope.raw_stream_id)
                    or (receipt.site_id, receipt.run_id, receipt.session_id, receipt.raw_stream_id,
                        receipt.sequence, receipt.raw_sha256, receipt.raw_byte_length) != (
                        envelope.site_id, envelope.run_id, envelope.session_id, envelope.raw_stream_id,
                        envelope.sequence, sha256(envelope.payload).hexdigest(), len(envelope.payload))
                    or reporter.envelope != envelope or reporter.receipt != receipt):
                raise ValueError("callback receipt or original frame differs")
            for key, name in (("device_id", "reporter_device_id"), ("address_id", "reporter_address_id"),
                              ("role", "reporter_role"), ("source_id", "source_id"),
                              ("generation_id", "generation_id"), ("local_device_id", "local_device_id")):
                if type(getattr(reporter, key)) is not type(getattr(scope, name)) or getattr(reporter, key) != getattr(scope, name):
                    raise ValueError("reporter differs from current owner scope")
            if (type(envelope.sequence) is not int or envelope.sequence <= 0
                    or self._last_frame_sequence is not None and envelope.sequence != self._last_frame_sequence + 1):
                raise ValueError("physical frame sequence is unproven")
            _payload_fields(envelope.payload)
            event = classify_verified_syslog_radio_event(envelope.payload, parsed=True)
            if event.event_type not in ("MESH_LINKUP", "MESH_LINKDOWN"):
                if event.state in ("MALFORMED", "PARTIAL", "RAW_ONLY"):
                    raise ValueError("unknown or malformed frame")
                self._last_frame_sequence = envelope.sequence
                return "IGNORED_UNRELATED"
            evidence = project_native_syslog_link_evidence(envelope, receipt, admission=current_admission, reporter=reporter)
            self._window.append(evidence, current_scope=current_scope, observed_ns=observed_ns)
            self._last_frame_sequence = envelope.sequence
            return "ACCEPTED"
        except Exception:
            self._window.invalidate("DELIVERY_UNCONFIRMED")
            return "INVALID"
