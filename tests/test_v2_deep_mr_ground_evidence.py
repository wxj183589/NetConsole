"""Synthetic Core adapter tests with no production reader registered."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from sqlite3 import OperationalError
from threading import Barrier, Event, Lock
from unittest import TestCase
from unittest.mock import Mock, patch

from netconsole.application.rail_transit.v2_deep_mr_eligibility import (
    DeepMrGroundObservation,
    DeepMrGroundScope,
    DeepMrQualificationState,
)
from netconsole.application.rail_transit.v2_deep_mr_ground_evidence import (
    DeepMrGroundEvidenceConsumer,
    DeepMrGroundReadContext,
    DeepMrGroundSnapshot,
    read_deep_mr_ground_eligibility,
)
from netconsole.repositories.v2_product_runtime_targets import RuntimeCollectionTarget


class TestDeepMrGroundEvidence(TestCase):
    def setUp(self):
        target = RuntimeCollectionTarget(1, 2, 3, 4, 5, "PRIMARY", "192.0.2.1", "mr")
        scope = DeepMrGroundScope(1, "a" * 32, 6, 7, 8, target, 9)
        self.context = DeepMrGroundReadContext(scope, 4, 5, 12, 10, 30)
        rows = tuple(
            DeepMrGroundObservation(scope, seq * 10, seq, ts, True, True, ap)
            for seq, ts, ap in ((1, 0, 10), (2, 10, 10), (3, 20, 10), (4, 30, 11), (5, 40, 11))
        )
        self.snapshot = DeepMrGroundSnapshot(scope, 42, 5, True, rows)

    def read(self, reader, *, times=(41, 43), context=None):
        return read_deep_mr_ground_eligibility(
            self.context if context is None else context, read_snapshot=reader,
            monotonic_ns=Mock(side_effect=times),
        )

    def test_one_snapshot_asks_for_cap_plus_one_at_exact_cap(self):
        reader = Mock(return_value=self.snapshot)
        result = self.read(reader)
        reader.assert_called_once_with(self.context.scope, limit=6)
        self.assertIs(result.state, DeepMrQualificationState.ELIGIBLE)
        self.assertIs(result.evidence, self.snapshot.observations[-1])
        self.assertEqual(result.expires_ns, 50)

    def test_unavailable_source_fails_closed(self):
        for reader in (
            None, Mock(return_value=None), Mock(side_effect=OSError("unavailable")),
            Mock(side_effect=OperationalError("database is locked")),
        ):
            with self.subTest(reader=reader):
                self.assertIs(self.read(reader).state, DeepMrQualificationState.UNKNOWN)

    def test_overflow_or_truncation_never_reaches_qualifier(self):
        rows = self.snapshot.observations
        with patch(
            "netconsole.application.rail_transit.v2_deep_mr_ground_evidence.qualify_deep_mr",
            side_effect=AssertionError("incomplete source reached qualifier"),
        ):
            for snapshot in (
                replace(self.snapshot, observations=(*rows, rows[-1])),
                replace(self.snapshot, observations=rows * 2),
                replace(self.snapshot, complete=False), replace(self.snapshot, complete=1),
            ):
                with self.subTest(snapshot=snapshot):
                    result = self.read(Mock(return_value=snapshot))
                    self.assertIs(result.state, DeepMrQualificationState.UNKNOWN)
                    self.assertIsNone(result.evidence)

    def test_empty_short_replayed_and_mismatched_high_water_fail_closed(self):
        for fields in (
            {"observations": ()}, {"observations": self.snapshot.observations[2:]},
            {"high_water_sequence": 4}, {"high_water_sequence": 6}, {"high_water_sequence": True},
        ):
            with self.subTest(fields=fields):
                snapshot = replace(self.snapshot, **fields)
                self.assertIs(self.read(Mock(return_value=snapshot)).state, DeepMrQualificationState.UNKNOWN)
        context = replace(self.context, last_consumed_sequence=5)
        self.assertIs(self.read(Mock(return_value=self.snapshot), context=context).state,
                      DeepMrQualificationState.UNKNOWN)

    def test_capture_is_bracketed_and_observations_cannot_postdate_it(self):
        for times, snapshot in (
            ((43, 41), self.snapshot), ((41, 43), replace(self.snapshot, captured_ns=40)),
            ((41, 43), replace(self.snapshot, captured_ns=44)), ((41, True), self.snapshot),
            ((41, 43), replace(self.snapshot, observations=(
                *self.snapshot.observations[:-1], replace(self.snapshot.observations[-1], observed_ns=43),
            ))),
            ((41, 52), self.snapshot),
        ):
            with self.subTest(times=times, snapshot=snapshot):
                self.assertIs(self.read(Mock(return_value=snapshot), times=times).state, DeepMrQualificationState.UNKNOWN)
        reader = Mock(return_value=self.snapshot)
        self.assertIs(self.read(reader, times=(True,)).state, DeepMrQualificationState.UNKNOWN)
        reader.assert_not_called()

    def test_scope_and_row_identity_are_independently_checked(self):
        different = replace(self.context.scope, role_revision=11)
        for snapshot in (
            replace(self.snapshot, current_scope=different),
            replace(self.snapshot, observations=(
                replace(self.snapshot.observations[0], scope=different), *self.snapshot.observations[1:],
            )),
        ):
            with self.subTest(snapshot=snapshot):
                self.assertIs(self.read(Mock(return_value=snapshot)).state, DeepMrQualificationState.UNKNOWN)

    def test_core_limits_and_replay_floor_have_strict_types(self):
        for field, value in (("max_observations", 0), ("max_observations", True), ("max_observations", (1 << 63) - 1),
                             ("last_consumed_sequence", False), ("last_consumed_sequence", -1)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                replace(self.context, **{field: value})

    def test_owner_lock_serializes_concurrent_consumption_once(self):
        owner_lock = Lock()
        ready = Barrier(3)
        entered, release = Event(), Event()

        def snapshot(scope, *, limit):
            self.assertTrue(owner_lock.locked())
            self.assertEqual((scope, limit), (self.context.scope, 6))
            entered.set()
            self.assertTrue(release.wait(5))
            return self.snapshot

        consumer = DeepMrGroundEvidenceConsumer(
            self.context, owner_lock=owner_lock, monotonic_ns=lambda: 42, read_snapshot=snapshot,
        )

        def consume():
            ready.wait(timeout=5)
            return consumer.consume(self.context.scope).state

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(consume) for _ in range(2)]
            try:
                ready.wait(timeout=5)
                self.assertTrue(entered.wait(5))
            finally:
                release.set()
            self.assertCountEqual([attempt.result(timeout=5) for attempt in attempts], (
                DeepMrQualificationState.ELIGIBLE, DeepMrQualificationState.UNKNOWN,
            ))

    def test_consumption_rejects_changed_scope_ttl_and_clock_rollback(self):
        reader = Mock(return_value=self.snapshot)
        consumer = DeepMrGroundEvidenceConsumer(
            self.context, owner_lock=Lock(), monotonic_ns=Mock(side_effect=(50, 50, 42)), read_snapshot=reader,
        )
        changed = replace(self.context.scope, role_revision=11)
        self.assertIs(consumer.consume(changed).state, DeepMrQualificationState.UNKNOWN)
        reader.assert_not_called()
        reader.return_value = replace(self.snapshot, captured_ns=50)
        self.assertIs(consumer.consume(self.context.scope).state, DeepMrQualificationState.UNKNOWN)
        self.assertIs(consumer.consume(self.context.scope).state, DeepMrQualificationState.UNKNOWN)
        reader.assert_called_once()

    def test_later_sequence_can_advance_and_failed_scope_read_does_not_consume(self):
        rows = self.snapshot.observations
        later = replace(self.snapshot, high_water_sequence=6, observations=(
            *rows[1:], replace(rows[-1], sequence=6, evidence_id=60, observed_ns=41),
        ))
        wrong_scope = replace(later, current_scope=replace(self.context.scope, assignment_id=11))
        reader = Mock(side_effect=(self.snapshot, wrong_scope, later, later, self.snapshot))
        consumer = DeepMrGroundEvidenceConsumer(
            self.context, owner_lock=Lock(), monotonic_ns=lambda: 42, read_snapshot=reader,
        )
        self.assertEqual([consumer.consume(self.context.scope).state for _ in range(5)], [
            DeepMrQualificationState.ELIGIBLE, DeepMrQualificationState.UNKNOWN,
            DeepMrQualificationState.ELIGIBLE, DeepMrQualificationState.UNKNOWN, DeepMrQualificationState.UNKNOWN,
        ])
