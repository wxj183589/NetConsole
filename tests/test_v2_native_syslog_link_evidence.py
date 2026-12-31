"""Pure in-memory frame/receipt projection tests; never bind a listener."""
from dataclasses import fields, replace
from hashlib import sha256
import unittest

from netconsole.application.rail_transit.v2_native_syslog_link_evidence import (
    VerifiedNativeSyslogReporter, project_native_syslog_link_evidence,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt, IntegerSyslogEnvelope, IntegerSyslogRawAdmission, IntegerSyslogTransport,
)

UP = b"WMESH/6/MESH_LINKUP: mesh link on the interface WLAN-Mesh1 is up: peer MAC = 0011-2233-4455, peer radio mode = 1, RSSI = -51"
DOWN = b"WMESH/6/MESH_LINKDOWN: mesh link on the interface WLAN-Mesh1 is down: peer MAC = 0011-2233-4455, RSSI = -65, reason: link timeout."


class NativeSyslogLinkEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.admission = IntegerSyslogRawAdmission(1, 2, 3, 4)
        self.frame = IntegerSyslogEnvelope(1, 2, 3, 4, 5, UP, "192.0.2.1", 514,
                                           IntegerSyslogTransport.UDP, 100)
        self.receipt = self.seal(self.frame)
        self.reporter = VerifiedNativeSyslogReporter(self.frame, self.receipt, 6, 7, "PRIMARY", 8, 9, 10)

    @staticmethod
    def seal(frame):
        return IntegerSyslogDurableReceipt(frame.site_id, frame.run_id, frame.session_id,
                                            frame.raw_stream_id, frame.sequence,
                                            sha256(frame.payload).hexdigest(), len(frame.payload))

    def project(self, frame=None, receipt=None, **options):
        return project_native_syslog_link_evidence(
            self.frame if frame is None else frame, self.receipt if receipt is None else receipt,
            **(dict(admission=self.admission, reporter=self.reporter) | options))

    def test_up_and_down_are_single_link_only_with_exact_lineage(self):
        for payload, state in ((UP, "UP"), (DOWN, "DOWN")):
            frame = replace(self.frame, payload=payload)
            receipt = self.seal(frame)
            reporter = replace(self.reporter, envelope=frame, receipt=receipt)
            result = self.project(frame, receipt, reporter=reporter)
            self.assertEqual((result.site_id, result.run_id, result.session_id, result.raw_stream_id,
                              result.sequence, result.raw_sha256, result.raw_byte_length),
                             (1, 2, 3, 4, 5, sha256(payload).hexdigest(), len(payload)))
            self.assertEqual((result.link_state, result.peer_mac, result.interface_name),
                             (state, "0011-2233-4455", "WLAN-Mesh1"))
            self.assertEqual(result.semantics, "REPORTED_SINGLE_LINK_ONLY")
            self.assertFalse({"online", "ready", "eligible", "vehicle_id"} & {f.name for f in fields(result)})

    def test_every_receipt_binding_mismatch_rejected(self):
        for field in ("site_id", "run_id", "session_id", "raw_stream_id", "sequence", "raw_byte_length"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.project(receipt=replace(self.receipt, **{field: getattr(self.receipt, field) + 1}))
        with self.assertRaises(ValueError):
            self.project(receipt=replace(self.receipt, raw_sha256="0" * 64))

    def test_foreign_current_admission_rejected_even_with_matching_receipt(self):
        for field in ("site_id", "run_id", "session_id", "raw_stream_id"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.project(admission=replace(self.admission, **{field: getattr(self.admission, field) + 1}))

    def test_resigned_changed_content_cannot_borrow_reporter_binding(self):
        frame = replace(self.frame, payload=UP.replace(b"-51", b"-52"))
        with self.assertRaises(ValueError):
            self.project(frame, self.seal(frame))

    def test_reporter_bound_to_other_source_time_transport_or_sequence_rejected(self):
        for change in (dict(source_ip="192.0.2.2"), dict(source_port=515), dict(received_ns=101),
                       dict(transport=IntegerSyslogTransport.TCP), dict(sequence=6)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.project(reporter=replace(self.reporter, envelope=replace(self.frame, **change)))

    def test_missing_untyped_or_invalid_reporter_rejected(self):
        for reporter in (None, {}, self.reporter.__dict__ if hasattr(self.reporter, "__dict__") else object()):
            with self.subTest(reporter=reporter), self.assertRaises(ValueError):
                self.project(reporter=reporter)
        for change in (dict(device_id=0), dict(address_id=True), dict(role="UNKNOWN"), dict(source_id=0)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(self.reporter, **change)

    def test_unrelated_ap_state_switch_and_malformed_events_rejected(self):
        for payload in (b"plain unrelated log", b"APMGR/6/APMGR_AP_ONLINE: AP example went online. State changed to Run.",
                        b"WMESH/6/MESH_LINKDOWN: truncated", b"IFNET/3/PHY_UPDOWN: Physical state on the interface X changed to down."):
            frame = replace(self.frame, payload=payload)
            receipt = self.seal(frame)
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.project(frame, receipt, reporter=replace(self.reporter, envelope=frame, receipt=receipt))

    def test_invalid_utf8_and_parser_bound_rejected_without_changing_raw(self):
        for payload in (b"\xff", b"x" * 65000):
            frame = replace(self.frame, payload=payload)
            receipt = self.seal(frame)
            with self.subTest(size=len(payload)), self.assertRaises(ValueError):
                self.project(frame, receipt, reporter=replace(self.reporter, envelope=frame, receipt=receipt))
            self.assertEqual(frame.payload, payload)

    def test_repeated_projection_is_identical_not_new_evidence(self):
        self.assertEqual(self.project(), self.project())
        self.assertEqual(self.frame.payload, UP)


if __name__ == "__main__":
    unittest.main()
