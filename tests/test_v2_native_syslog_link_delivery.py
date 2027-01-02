"""In-memory delivery boundaries; no Raw writer, DB, listener or worker."""
from dataclasses import replace
from hashlib import sha256
import unittest
from unittest.mock import patch

from netconsole.application.rail_transit.v2_native_syslog_link_delivery import NativeSyslogLinkDelivery
from netconsole.application.rail_transit.v2_native_syslog_link_evidence import VerifiedNativeSyslogReporter
from netconsole.application.rail_transit.v2_native_syslog_link_window import NativeLinkWindowScope
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt, IntegerSyslogEnvelope, IntegerSyslogRawAdmission, IntegerSyslogTransport,
)

UP = b"WMESH/6/MESH_LINKUP: mesh link on the interface WLAN-Mesh1 is up: peer MAC = 0011-2233-4455, peer radio mode = 1, RSSI = -51"


class NativeLinkDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.scope = NativeLinkWindowScope("a" * 32, 1, 2, 3, 4, 5, 6, "PRIMARY", 7, 8, 9,
                                           "WLAN-Mesh1", "0011-2233-4455")
        self.admission = IntegerSyslogRawAdmission(1, 2, 3, 4)
        self.delivery = NativeSyslogLinkDelivery(admission=self.admission, scope=self.scope, capacity=2, max_gap_ns=10)

    def inputs(self, sequence=10, payload=UP):
        frame = IntegerSyslogEnvelope(1, 2, 3, 4, sequence, payload, "192.0.2.1", 514, IntegerSyslogTransport.UDP, 100)
        receipt = IntegerSyslogDurableReceipt(1, 2, 3, 4, sequence, sha256(payload).hexdigest(), len(payload))
        reporter = VerifiedNativeSyslogReporter(frame, receipt, 5, 6, "PRIMARY", 7, 8, 9)
        return frame, receipt, reporter

    def send(self, sequence=10, payload=UP, **changes):
        frame, receipt, reporter = self.inputs(sequence, payload)
        args = dict(reporter=reporter, current_admission=self.admission, current_scope=self.scope, observed_ns=sequence)
        args.update(changes)
        return self.delivery.deliver(frame, receipt, **args)

    def test_exact_delivery_uses_one_window_and_fixed_scope(self):
        self.assertEqual(self.send(), "ACCEPTED")
        self.assertEqual(self.send(sequence=11), "ACCEPTED")
        snapshot = self.delivery.snapshot()
        self.assertEqual((snapshot.high_water_sequence, len(snapshot.observations)), (2, 2))
        self.assertEqual(snapshot.semantics, "LINK_ONLY_NOT_WHOLE_STREAM_CONTINUITY")

    def test_unrelated_frame_ignored_without_inventing_link_continuity(self):
        self.assertEqual(self.send(payload=b"ordinary valid log"), "IGNORED_UNRELATED")
        self.assertEqual(self.delivery.snapshot().observations, ())
        self.assertEqual(self.send(sequence=11), "ACCEPTED")
        self.assertEqual(self.send(sequence=12, payload=b"another ordinary log"), "IGNORED_UNRELATED")
        self.assertEqual(self.delivery.snapshot().state, "OPEN")
        self.assertEqual(self.send(sequence=13), "INVALID")
        self.assertEqual(self.delivery.snapshot().observations, ())

    def test_duplicate_and_missing_physical_frame_invalidate(self):
        for sequence in (10, 12):
            with self.subTest(sequence=sequence):
                self.setUp()
                self.assertEqual(self.send(), "ACCEPTED")
                self.assertEqual(self.send(sequence=sequence), "INVALID")

    def test_scope_and_admission_change_are_terminal(self):
        for args in (dict(current_scope=replace(self.scope, launch_id="b" * 32)),
                     dict(current_scope=replace(self.scope, generation_id=99)),
                     dict(current_admission=replace(self.admission, run_id=99))):
            with self.subTest(args=args):
                self.setUp()
                self.assertEqual(self.send(**args), "INVALID")
                self.assertEqual(self.send(), "INVALID")

    def test_reporter_or_receipt_mismatch_never_reaches_raw_failure(self):
        frame, receipt, reporter = self.inputs()
        for args in (dict(reporter=None), dict(reporter=replace(reporter, device_id=99)),
                     dict(reporter=replace(reporter, envelope=replace(frame, payload=UP + b" ")))):
            with self.subTest(args=args):
                self.setUp()
                self.assertEqual(self.send(**args), "INVALID")
        self.setUp()
        self.assertEqual(self.delivery.deliver(frame, replace(receipt, raw_sha256="0" * 64), reporter=reporter,
                                              current_admission=self.admission, current_scope=self.scope, observed_ns=1), "INVALID")

    def test_projection_exception_is_contained_without_raw_or_ready_claim(self):
        path = "netconsole.application.rail_transit.v2_native_syslog_link_delivery._project_native_syslog_link_once"
        with patch(path, side_effect=RuntimeError("observer failed")):
            self.assertEqual(self.send(), "INVALID")
        self.assertEqual(self.delivery.snapshot().state, "INVALID")
        self.assertFalse(hasattr(self.delivery, "ready"))

    def test_malformed_and_window_overflow_are_contained(self):
        self.assertEqual(self.send(payload=b"WMESH/6/MESH_LINKDOWN: malformed"), "INVALID")
        self.setUp()
        self.assertEqual(self.send(), "ACCEPTED")
        self.assertEqual(self.send(sequence=11), "ACCEPTED")
        self.assertEqual(self.send(sequence=12), "INVALID")
        self.assertEqual(self.delivery.snapshot().observations, ())

    def test_close_rejects_late_old_generation_without_touching_input(self):
        frame, receipt, reporter = self.inputs()
        self.delivery.close()
        self.delivery.close()
        self.assertEqual(self.send(), "CLOSED")
        self.assertEqual(self.delivery.snapshot().observations, ())
        self.assertEqual((frame.payload, reporter.receipt), (UP, receipt))


    def test_delivery_hash_parser_and_classifier_each_run_once(self):
        from netconsole.application.rail_transit import v2_native_syslog_link_evidence as module
        for payload, expected in ((UP, "ACCEPTED"), (b"ordinary valid log", "IGNORED_UNRELATED")):
            with self.subTest(payload=payload):
                self.setUp()
                frame, receipt, reporter = self.inputs(payload=payload)
                with (patch.object(module, "sha256", wraps=module.sha256) as digest,
                      patch.object(module, "_payload_fields", wraps=module._payload_fields) as parser,
                      patch.object(module, "classify_verified_syslog_radio_event",
                                   wraps=module.classify_verified_syslog_radio_event) as classifier):
                    result = self.delivery.deliver(frame, receipt, reporter=reporter,
                                                   current_admission=self.admission, current_scope=self.scope, observed_ns=1)
                    self.assertEqual(result, expected)
                    self.assertEqual((digest.call_count, parser.call_count, classifier.call_count), (1, 1, 1))

    def test_wrong_receipt_short_circuits_parser_and_classifier(self):
        from netconsole.application.rail_transit import v2_native_syslog_link_evidence as module
        frame, receipt, reporter = self.inputs()
        receipt = replace(receipt, raw_sha256="0" * 64)
        with (patch.object(module, "_payload_fields", wraps=module._payload_fields) as parser,
              patch.object(module, "classify_verified_syslog_radio_event",
                           wraps=module.classify_verified_syslog_radio_event) as classifier):
            self.assertEqual(self.delivery.deliver(frame, receipt, reporter=reporter,
                             current_admission=self.admission, current_scope=self.scope, observed_ns=1), "INVALID")
            self.assertEqual((parser.call_count, classifier.call_count), (0, 0))

    def test_public_and_delivered_evidence_identical(self):
        from netconsole.application.rail_transit.v2_native_syslog_link_evidence import project_native_syslog_link_evidence
        frame, receipt, reporter = self.inputs()
        expected = project_native_syslog_link_evidence(frame, receipt, admission=self.admission, reporter=reporter)
        self.assertEqual(self.send(), "ACCEPTED")
        self.assertEqual(self.delivery.snapshot().observations[0].evidence, expected)



if __name__ == "__main__":
    unittest.main()
