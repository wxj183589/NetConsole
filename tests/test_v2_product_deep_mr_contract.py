"""Offline transition tests. No network, subprocess, storage or runtime owner."""

from dataclasses import replace
from unittest import TestCase

from netconsole.backend.v2_product_deep_mr_contract import (
    DeepMrDrainReadback,
    DeepMrEligibility,
    DeepMrProbeReadback,
    DeepMrScope,
    DeepMrSessionGate,
    DeepMrState,
)
from netconsole.repositories.v2_product_runtime_targets import RuntimeCollectionTarget


class TestDeepMrSessionGate(TestCase):
    def setUp(self):
        target = RuntimeCollectionTarget(5, 6, 7, 8, 9, "PRIMARY", "192.0.2.1", "mr")
        self.scope = DeepMrScope(1, "a" * 32, 2, 3, 4, target, 10)
        self.qualification = DeepMrEligibility(self.scope, 11, 100, 200, True)
        self.probe = DeepMrProbeReadback(self.scope, 12, 13, "192.0.2.1", 120, True, True)
        self.proof = DeepMrDrainReadback(self.scope, True, True, True, True, True)

    def start(self, **overrides):
        return DeepMrSessionGate(self.scope, **({
            "current_scope": self.scope, "current_endpoint": self.scope.endpoint,
            "eligibility": self.qualification, "probe_task_id": 12, "probe_task_session_id": 13,
            "now_ns": 110,
        } | overrides))

    def dispatch(self, gate, **overrides):
        gate.authorize_mr(**({
            "current_scope": self.scope, "current_endpoint": self.scope.endpoint,
            "eligibility": self.qualification, "readback": self.probe, "now_ns": 130,
        } | overrides))

    def test_exact_ready_dispatch_and_close(self):
        gate = self.start()
        with self.assertRaises(RuntimeError):
            self.dispatch(gate)
        gate.confirm_probe(self.probe, now_ns=125)
        self.assertIs(gate.state, DeepMrState.READY)
        self.dispatch(gate)
        with self.assertRaises(RuntimeError):
            self.dispatch(gate)
        with self.assertRaises(RuntimeError):
            gate.confirm_closed(self.proof)
        gate.request_stop(self.scope)
        gate.confirm_closed(self.proof)
        gate.request_stop(self.scope)
        gate.confirm_closed(self.proof)
        self.assertIs(gate.state, DeepMrState.CLOSED)

    def test_wrong_scope_rejected_at_admission_dispatch_and_stop(self):
        for scope in (
            replace(self.scope, launch_id="b" * 32), replace(self.scope, site_id=2),
            replace(self.scope, vehicle_id=33), replace(self.scope, assignment_id=34),
            replace(self.scope, online_session_id=32),
            replace(self.scope, target=replace(self.scope.target, source_id=37)),
            replace(self.scope, target=replace(self.scope.target, generation_id=38)),
        ):
            with self.subTest(scope=scope):
                with self.assertRaises(PermissionError):
                    self.start(current_scope=scope)
                gate = self.start()
                gate.confirm_probe(self.probe, now_ns=125)
                with self.assertRaises(PermissionError):
                    self.dispatch(gate, current_scope=scope)
                with self.assertRaises(PermissionError):
                    gate.request_stop(scope)
                gate.request_stop(self.scope)
                with self.assertRaises(PermissionError):
                    gate.confirm_closed(replace(self.proof, scope=scope))
                self.assertIs(gate.state, DeepMrState.DRAIN_PENDING)

    def test_endpoint_revision_must_match_at_admission_and_dispatch(self):
        endpoint = replace(self.scope.endpoint, role_revision=14)
        with self.assertRaises(PermissionError):
            self.start(current_endpoint=endpoint)
        gate = self.start()
        gate.confirm_probe(self.probe, now_ns=125)
        with self.assertRaises(PermissionError):
            self.dispatch(gate, current_endpoint=endpoint)
        self.assertIs(gate.state, DeepMrState.READY)

    def test_target_reuses_canonical_positive_identity_rules(self):
        for change in ({"device_id": True}, {"role": "OTHER"}, {"kind": "ac"},
                       {"address": "2001:0db8::1"}, {"address": "224.0.0.1"}):
            with self.subTest(change=change), self.assertRaises((TypeError, ValueError)):
                replace(self.scope, target=replace(self.scope.target, **change))

    def test_eligibility_is_half_open_and_rechecked_before_dispatch(self):
        for now_ns in (99, 200, 201):
            with self.subTest(now_ns=now_ns), self.assertRaises(PermissionError):
                self.start(now_ns=now_ns)
        with self.assertRaises(PermissionError):
            self.start(eligibility=replace(self.qualification, eligible=False))
        gate = self.start()
        with self.assertRaises(PermissionError):
            gate.confirm_probe(self.probe, now_ns=200)
        gate.confirm_probe(self.probe, now_ns=125)
        with self.assertRaises(PermissionError):
            self.dispatch(gate, now_ns=200)
        with self.assertRaises(PermissionError):
            self.dispatch(gate, eligibility=replace(self.qualification, evidence_id=15))
        self.assertIs(gate.state, DeepMrState.READY)

    def test_popen_or_wrong_sample_does_not_confirm_readiness(self):
        gate = self.start()
        for change in ({"sample_committed": False}, {"process_alive": False},
                       {"sampled_address": "192.0.2.2"}, {"task_session_id": 99},
                       {"sample_ns": 109}, {"sample_ns": 126}):
            with self.subTest(change=change), self.assertRaises(PermissionError):
                gate.confirm_probe(replace(self.probe, **change), now_ns=125)
        self.assertIs(gate.state, DeepMrState.PREPARING)
        gate.confirm_probe(self.probe, now_ns=125)
        with self.assertRaises(PermissionError):
            self.dispatch(gate, readback=replace(self.probe, process_alive=False))
        self.assertIs(gate.state, DeepMrState.READY)

    def test_stop_before_ready_blocks_late_evidence_and_dispatch(self):
        gate = self.start()
        gate.request_stop(self.scope)
        with self.assertRaises(RuntimeError):
            gate.confirm_probe(self.probe, now_ns=125)
        with self.assertRaises(RuntimeError):
            self.dispatch(gate)
        self.assertIs(gate.state, DeepMrState.DRAIN_PENDING)

    def test_every_terminal_proof_is_required_and_an_exact_retry_can_close(self):
        gate = self.start()
        gate.request_stop(self.scope)
        for field in ("probe_drained", "mr_drained", "scheduler_released", "raw_sealed", "tasks_terminal"):
            with self.subTest(field=field), self.assertRaises(PermissionError):
                gate.confirm_closed(replace(self.proof, **{field: False}))
            self.assertIs(gate.state, DeepMrState.DRAIN_PENDING)
        gate.confirm_closed(self.proof)
        self.assertIs(gate.state, DeepMrState.CLOSED)
