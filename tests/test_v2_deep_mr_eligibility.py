"""In-memory qualification fixtures; no fake production reader is installed."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from netconsole.application.rail_transit.v2_deep_mr_eligibility import (
    DeepMrGroundObservation,
    DeepMrGroundScope,
    DeepMrQualificationState,
    qualify_deep_mr,
)

from netconsole.repositories.v2_product_runtime_targets import RuntimeCollectionTarget


class TestDeepMrEligibility(TestCase):
    def setUp(self):
        self.target = RuntimeCollectionTarget(1, 2, 3, 4, 5, "PRIMARY", "192.0.2.1", "mr")
        self.scope = DeepMrGroundScope(1, "a" * 32, 6, 7, 8, self.target, 9)
        self.window = tuple(
            DeepMrGroundObservation(self.scope, seq * 10, seq, ts, True, True, ap)
            for seq, ts, ap in ((1, 0, 10), (2, 10, 10), (3, 20, 10), (4, 30, 11), (5, 40, 11))
        )

    def qualify(self, **overrides):
        return qualify_deep_mr(self.scope, **({
            "current_scope": self.scope, "observations": self.window, "latest_sequence": 5,
            "now_ns": 41, "max_age_ns": 12, "max_gap_ns": 10, "long_stay_ns": 30,
            "max_observations": 5,
        } | overrides))

    def test_exact_fresh_online_mainline_window_yields_bounded_qualification(self):
        result = self.qualify()
        self.assertIs(result.state, DeepMrQualificationState.ELIGIBLE)
        self.assertIs(result.evidence, self.window[-1])
        self.assertEqual(result.expires_ns, 50)
        self.assertEqual(self.qualify(max_age_ns=3).expires_ns, 43)

    def test_long_stay_is_excluded_but_missing_transition_window_is_unknown(self):
        stable = tuple(replace(row, ap_id=11) for row in self.window)
        self.assertIs(self.qualify(observations=stable[1:]).state, DeepMrQualificationState.LONG_STAY)
        self.assertIs(self.qualify(observations=stable[2:]).state, DeepMrQualificationState.UNKNOWN)
        self.assertIs(self.qualify(now_ns=50).state, DeepMrQualificationState.UNKNOWN)

    def test_current_offline_non_mainline_and_unknown_never_qualify(self):
        for fields, expected in (
            ({"online": False}, DeepMrQualificationState.OFFLINE),
            ({"mainline": False}, DeepMrQualificationState.NOT_MAINLINE),
            ({"online": None}, DeepMrQualificationState.UNKNOWN),
            ({"mainline": None}, DeepMrQualificationState.UNKNOWN),
            ({"ap_id": None}, DeepMrQualificationState.UNKNOWN),
            ({"online": 1}, DeepMrQualificationState.UNKNOWN),
        ):
            with self.subTest(fields=fields):
                result = self.qualify(observations=(*self.window[:-1], replace(self.window[-1], **fields)))
                self.assertIs(result.state, expected)
                self.assertIsNone(result.evidence)
                self.assertIsNone(result.expires_ns)

    def test_scope_and_current_endpoint_must_match_exactly(self):
        for scope in (
            replace(self.scope, site_id=2), replace(self.scope, launch_id="b" * 32),
            replace(self.scope, online_session_id=7), replace(self.scope, vehicle_id=8),
            replace(self.scope, assignment_id=9), replace(self.scope, role_revision=10),
            replace(self.scope, target=replace(self.target, role="BACKUP")),
            replace(self.scope, target=replace(self.target, generation_id=5)),
        ):
            with self.subTest(scope=scope):
                self.assertIs(self.qualify(current_scope=scope).state, DeepMrQualificationState.UNKNOWN)
                observations = (replace(self.window[0], scope=scope), *self.window[1:])
                self.assertIs(self.qualify(observations=observations).state, DeepMrQualificationState.UNKNOWN)

    def test_missing_stale_future_duplicate_reordered_and_gap_windows_fail_closed(self):
        latest = self.window[-1]
        for overrides in (
            {"observations": ()}, {"latest_sequence": 6}, {"latest_sequence": True},
            {"now_ns": 52}, {"now_ns": 39}, {"max_gap_ns": 9},
            {"observations": (*self.window[:-1], replace(latest, evidence_id=30))},
            {"observations": (*self.window[:-1], replace(latest, observed_ns=30))},
            {"observations": (*self.window[:-2], latest)},
            {"observations": (*reversed(self.window),)},
            {"observations": (replace(self.window[0], online=None), *self.window[1:])},
        ):
            with self.subTest(overrides=overrides):
                self.assertIs(self.qualify(**overrides).state, DeepMrQualificationState.UNKNOWN)

    def test_window_capacity_allows_exact_limit_and_rejects_overflow_before_validation(self):
        self.assertIs(self.qualify(max_observations=len(self.window)).state, DeepMrQualificationState.ELIGIBLE)
        with patch(
            "netconsole.application.rail_transit.v2_deep_mr_eligibility.require_id",
            side_effect=AssertionError("overflow reached identity or observation validation"),
        ):
            rejected = self.qualify(max_observations=len(self.window) - 1)
            self.assertIs(rejected.state, DeepMrQualificationState.UNKNOWN)
            self.assertIsNone(rejected.evidence)
            self.assertIsNone(rejected.expires_ns)

    def test_window_capacity_requires_a_strict_positive_integer(self):
        for invalid in (0, -1, True, 5.0, "5", None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.qualify(max_observations=invalid)

    def test_invalid_target_or_clock_limits_are_rejected(self):
        with self.assertRaises(ValueError):
            replace(self.scope, target=replace(self.target, address="ff02::1"))
        with self.assertRaises(ValueError):
            self.qualify(max_age_ns=True)
