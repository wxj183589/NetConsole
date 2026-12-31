"""Finite pure-memory owner-consumer tests, not receiver integration."""
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID
from dataclasses import fields, replace
import unittest

from netconsole.application.rail_transit.v2_native_syslog_link_evidence import NativeSyslogLinkEvidence
from netconsole.application.rail_transit.v2_native_syslog_link_window import (
    MAX_LINK_OBSERVATIONS, MAX_LINK_RAW_BYTES, NativeLinkWindowScope, NativeSyslogLinkWindow,
)


class NativeSyslogLinkWindowTests(unittest.TestCase):
    def setUp(self):
        self.scope = NativeLinkWindowScope("a" * 32, 1, 2, 3, 4, 5, 6, "PRIMARY", 7, 8, 9,
                                           "WLAN-Mesh1", "0011-2233-4455")
        self.event = NativeSyslogLinkEvidence(1, 2, 3, 4, 40, "b" * 64, 100, 123, 5, 6,
                                               "PRIMARY", 7, 8, 9, "MESH_LINKUP", "UP",
                                               "WLAN-Mesh1", "0011-2233-4455", -51)
        self.window = NativeSyslogLinkWindow(self.scope, capacity=2, max_gap_ns=10)

    def append(self, event=None, now=1, **options):
        return self.window.append(self.event if event is None else event,
                                  **(dict(current_scope=self.scope, observed_ns=now) | options))

    def test_bounded_link_only_independent_sequence_and_immutable_snapshot(self):
        self.assertEqual(self.append().sequence, 1)
        first = self.window.snapshot()
        self.assertEqual(self.append(replace(self.event, sequence=41, event_type="MESH_LINKDOWN", link_state="DOWN"), now=2).sequence, 2)
        last = self.window.snapshot()
        self.assertEqual((len(first.observations), len(last.observations), last.high_water_sequence), (1, 2, 2))
        self.assertEqual(last.semantics, "LINK_ONLY_NOT_WHOLE_STREAM_CONTINUITY")
        self.assertFalse({"online", "ready", "eligible", "complete"} & {field.name for field in fields(last)})

    def test_capacity_overflow_invalidates_without_silent_eviction(self):
        self.append()
        self.append(replace(self.event, sequence=41), now=2)
        with self.assertRaisesRegex(ValueError, "CAPACITY"):
            self.append(replace(self.event, sequence=42), now=3)
        self.assertEqual((self.window.snapshot().state, self.window.snapshot().observations), ("INVALID", ()))
        self.assertEqual(self.window.snapshot().high_water_sequence, 2)

    def test_duplicate_out_of_order_and_filtered_frame_gap_do_not_prove_continuity(self):
        for sequence in (40, 39, 42):
            with self.subTest(sequence=sequence):
                self.setUp()
                self.append()
                with self.assertRaisesRegex(ValueError, "PHYSICAL_SEQUENCE_UNPROVEN"):
                    self.append(replace(self.event, sequence=sequence), now=2)
                self.assertEqual(self.window.snapshot().observations, ())
        # Sequence 41 might be an ordinary frame omitted by E216, not packet loss.
        self.assertNotIn("LOSS", self.window.snapshot().reason)

    def test_gap_regression_and_invalid_time_invalidate(self):
        for now in (1, 0, 12, True):
            with self.subTest(now=now):
                self.setUp()
                self.append()
                with self.assertRaises(ValueError):
                    self.append(replace(self.event, sequence=41), now=now)
                self.assertEqual(self.window.snapshot().state, "INVALID")

    def test_each_scope_field_change_invalidates_and_never_resumes(self):
        for field in fields(self.scope):
            value = getattr(self.scope, field.name)
            if field.name == "launch_id":
                changed = "c" * 32
            elif field.name == "reporter_role":
                changed = "BACKUP"
            elif type(value) is int:
                changed = value + 1
            else:
                changed = value + "x"
            with self.subTest(field=field.name):
                self.setUp()
                with self.assertRaisesRegex(ValueError, "SCOPE_CHANGED"):
                    self.append(current_scope=replace(self.scope, **{field.name: changed}))
                with self.assertRaises(ValueError):
                    self.append()

    def test_foreign_event_generation_or_link_rejected(self):
        for changes in (dict(generation_id=99), dict(source_id=99), dict(run_id=99),
                        dict(peer_mac="0011-2233-4466"), dict(interface_name="WLAN-Mesh2")):
            with self.subTest(changes=changes):
                self.setUp()
                with self.assertRaisesRegex(ValueError, "EVIDENCE_SCOPE_CHANGED"):
                    self.append(replace(self.event, **changes))

    def test_explicit_loss_unknown_and_stop_are_terminal_for_memory_window(self):
        self.append()
        self.window.invalidate("RECEIVER_DURABILITY_UNKNOWN")
        self.assertEqual(self.window.snapshot().observations, ())
        with self.assertRaises(ValueError):
            self.append(replace(self.event, sequence=41), now=2)
        self.window.close()
        self.window.close()
        self.assertEqual(self.window.snapshot().state, "CLOSED")
        with self.assertRaises(ValueError):
            self.append()
        fresh = NativeSyslogLinkWindow(replace(self.scope, launch_id="d" * 32), capacity=1, max_gap_ns=10)
        self.assertEqual(fresh.snapshot().high_water_sequence, 0)

    def test_unknown_untyped_and_bad_semantics_invalidate(self):
        for event in (None, {}, replace(self.event, semantics="MR_ONLINE"),
                      replace(self.event, sequence=True), replace(self.event, link_state="UNKNOWN")):
            with self.subTest(event=event):
                self.setUp()
                with self.assertRaises(ValueError):
                    self.window.append(event, current_scope=self.scope, observed_ns=1)
                self.assertEqual(self.window.snapshot().state, "INVALID")

    def test_capacity_is_globally_bounded(self):
        for capacity in (0, True, MAX_LINK_OBSERVATIONS + 1):
            with self.subTest(capacity=capacity), self.assertRaises(ValueError):
                NativeSyslogLinkWindow(self.scope, capacity=capacity, max_gap_ns=10)


    def test_numeric_positive_boundaries_and_wall_clock_regression(self):
        self.append(replace(self.event, sequence=SQLITE_MAX_ID - 1, received_ns=SQLITE_MAX_ID,
                            reported_rssi=-(1 << 31), raw_byte_length=MAX_LINK_RAW_BYTES), now=SQLITE_MAX_ID - 1)
        self.append(replace(self.event, sequence=SQLITE_MAX_ID, received_ns=0,
                            reported_rssi=(1 << 31) - 1, raw_byte_length=1), now=SQLITE_MAX_ID)
        self.assertEqual(len(self.window.snapshot().observations), 2)

    def test_numeric_invalid_boundaries_invalidate(self):
        changes = (dict(sequence=2 ** 100), dict(sequence=0), dict(sequence=True),
                   dict(received_ns=2 ** 100), dict(received_ns=-1), dict(received_ns=True),
                   dict(reported_rssi=2 ** 100), dict(reported_rssi=1 << 31),
                   dict(reported_rssi=-(1 << 31) - 1), dict(reported_rssi=True),
                   dict(raw_byte_length=65535), dict(raw_byte_length=MAX_LINK_RAW_BYTES + 1),
                   dict(raw_byte_length=0), dict(raw_byte_length=True))
        for change in changes:
            with self.subTest(change=change):
                self.setUp()
                with self.assertRaisesRegex(ValueError, "INVALID_LINK_EVIDENCE"):
                    self.append(replace(self.event, **change))
                self.assertEqual(self.window.snapshot().state, "INVALID")
        for now in (-1, True, 2 ** 100):
            with self.subTest(now=now):
                self.setUp()
                with self.assertRaisesRegex(ValueError, "INVALID_OWNER_CLOCK"):
                    self.append(now=now)

    def test_scope_and_gap_ids_require_signed64_bounds(self):
        with self.assertRaises(ValueError):
            replace(self.scope, run_id=2 ** 100)
        with self.assertRaises(ValueError):
            NativeSyslogLinkWindow(self.scope, capacity=1, max_gap_ns=2 ** 100)

    def test_old_immutable_snapshot_is_not_current_after_close(self):
        self.append(now=0)
        old = self.window.snapshot()
        self.window.close()
        self.assertEqual((old.state, len(old.observations)), ("OPEN", 1))
        self.assertEqual((self.window.snapshot().state, self.window.snapshot().observations), ("CLOSED", ()))



if __name__ == "__main__":
    unittest.main()
