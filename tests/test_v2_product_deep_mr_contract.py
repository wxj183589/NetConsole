"""Offline transition tests. No network, subprocess, storage or runtime owner."""

from dataclasses import replace
from unittest import TestCase

from netconsole.backend.v2_product_deep_mr_contract import (
    DeepMrDispatchReadback,
    DeepMrDrainReadback,
    DeepMrEligibility,
    DeepMrProbeReadback,
    DeepMrScope,
    DeepMrSessionGate,
    DeepMrState,
    DeepMrTask,
)
from netconsole.repositories.v2_product_runtime_targets import RuntimeCollectionTarget


class TestDeepMrSessionGate(TestCase):
    def setUp(self):
        target = RuntimeCollectionTarget(5, 6, 7, 8, 9, "PRIMARY", "192.0.2.1", "mr")
        self.scope = DeepMrScope(1, "a" * 32, 2, 3, 4, target, 10)
        self.qualification = DeepMrEligibility(self.scope, 11, 100, 200, True)
        self.work = "b" * 32
        self.stop_id = "c" * 32
        self.probe_task = DeepMrTask(12, 13)
        self.mr_task = DeepMrTask(14, 15)
        self.probe = DeepMrProbeReadback(self.scope, self.work, self.probe_task, "192.0.2.1", 120, 124, True, True)
        self.dispatch_proof = DeepMrDispatchReadback(self.scope, self.work, self.mr_task, 131, 135)
        self.proof = DeepMrDrainReadback(
            self.scope, self.work, self.stop_id, 150, self.probe_task, None, None, True, True, True, True, True,
        )

    def start(self, **overrides):
        return DeepMrSessionGate(self.scope, **({
            "current_scope": self.scope, "current_endpoint": self.scope.endpoint,
            "eligibility": self.qualification, "probe_task": self.probe_task, "work_unit_id": self.work,
            "now_ns": 110,
        } | overrides))

    def dispatch(self, gate, **overrides):
        gate.authorize_mr(**({
            "current_scope": self.scope, "current_endpoint": self.scope.endpoint,
            "eligibility": self.qualification, "readback": replace(self.probe, observed_ns=129),
            "mr_task": self.mr_task, "now_ns": 130,
        } | overrides))

    def stop(self, gate, scope=None, *, now_ns=145):
        gate.request_stop(scope or self.scope, work_unit_id=self.work, stop_id=self.stop_id, now_ns=now_ns)

    def test_exact_ready_dispatch_and_close(self):
        gate = self.start()
        with self.assertRaises(RuntimeError):
            self.dispatch(gate)
        gate.confirm_probe(self.probe, now_ns=125)
        self.assertIs(gate.state, DeepMrState.READY)
        self.dispatch(gate)
        self.assertIs(gate.state, DeepMrState.MR_AUTHORIZED)
        with self.assertRaises(RuntimeError):
            self.dispatch(gate)
        gate.confirm_mr_dispatch(self.dispatch_proof, now_ns=136)
        self.assertIs(gate.state, DeepMrState.MR_DISPATCHED)
        proof = replace(self.proof, mr_task=self.mr_task, mr_dispatched=True)
        with self.assertRaises(RuntimeError):
            gate.confirm_closed(proof, now_ns=151)
        self.stop(gate)
        gate.confirm_closed(proof, now_ns=151)
        self.stop(gate, now_ns=152)
        gate.confirm_closed(proof, now_ns=153)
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
                    self.stop(gate, scope)
                self.stop(gate)
                with self.assertRaises(PermissionError):
                    gate.confirm_closed(replace(self.proof, scope=scope), now_ns=151)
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
                       {"sampled_address": "192.0.2.2"}, {"task": DeepMrTask(12, 99)},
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
        self.stop(gate)
        with self.assertRaises(RuntimeError):
            gate.confirm_probe(self.probe, now_ns=125)
        with self.assertRaises(RuntimeError):
            self.dispatch(gate)
        self.assertIs(gate.state, DeepMrState.DRAIN_PENDING)

    def test_every_terminal_proof_is_required_and_an_exact_retry_can_close(self):
        gate = self.start()
        self.stop(gate)
        for field in ("probe_drained", "mr_drained", "scheduler_released", "raw_sealed", "tasks_terminal"):
            with self.subTest(field=field), self.assertRaises(PermissionError):
                gate.confirm_closed(replace(self.proof, **{field: False}), now_ns=151)
            self.assertIs(gate.state, DeepMrState.DRAIN_PENDING)
        gate.confirm_closed(self.proof, now_ns=151)
        self.assertIs(gate.state, DeepMrState.CLOSED)

    def test_close_rejects_wrong_child_work_unit_or_stop_even_with_all_flags_true(self):
        gate = self.start()
        gate.confirm_probe(self.probe, now_ns=125)
        self.dispatch(gate)
        gate.confirm_mr_dispatch(self.dispatch_proof, now_ns=136)
        self.stop(gate)
        correct = replace(self.proof, mr_task=self.mr_task, mr_dispatched=True)
        for change in ({"work_unit_id": "d" * 32}, {"stop_id": "d" * 32},
                       {"probe_task": DeepMrTask(12, 99)}, {"mr_task": DeepMrTask(14, 99)},
                       {"mr_task": None}, {"mr_dispatched": False}, {"observed_ns": 144}):
            with self.subTest(change=change), self.assertRaises(PermissionError):
                gate.confirm_closed(replace(correct, **change), now_ns=151)
            self.assertIs(gate.state, DeepMrState.DRAIN_PENDING)
        gate.confirm_closed(correct, now_ns=151)

    def test_authorized_but_unconfirmed_needs_exact_positive_no_dispatch_proof(self):
        gate = self.start()
        gate.confirm_probe(self.probe, now_ns=125)
        self.dispatch(gate)
        self.stop(gate)
        for proof in (self.proof, replace(self.proof, mr_task=self.mr_task),
                      replace(self.proof, mr_task=self.mr_task, mr_dispatched=True)):
            with self.assertRaises(PermissionError):
                gate.confirm_closed(proof, now_ns=151)
        gate.confirm_closed(replace(self.proof, mr_task=self.mr_task, mr_dispatched=False), now_ns=151)

    def test_late_dispatch_readback_keeps_stop_in_force_and_binds_terminal_proof(self):
        gate = self.start()
        with self.assertRaises(RuntimeError):
            gate.confirm_mr_dispatch(self.dispatch_proof, now_ns=136)
        gate.confirm_probe(self.probe, now_ns=125)
        self.dispatch(gate)
        self.stop(gate)
        late = replace(self.dispatch_proof, observed_ns=146)
        with self.assertRaises(PermissionError):
            gate.confirm_mr_dispatch(replace(late, mr_task=DeepMrTask(14, 99)), now_ns=147)
        gate.confirm_mr_dispatch(late, now_ns=147)
        self.assertIs(gate.state, DeepMrState.DRAIN_PENDING)
        with self.assertRaises(PermissionError):
            gate.confirm_closed(replace(self.proof, mr_task=self.mr_task, mr_dispatched=False), now_ns=151)
        gate.confirm_closed(replace(self.proof, mr_task=self.mr_task, mr_dispatched=True), now_ns=151)

    def test_strict_endpoint_ids_reject_python_numeric_aliases(self):
        gate = self.start()
        gate.confirm_probe(self.probe, now_ns=125)
        for field in ("device_id", "address_id", "role_revision"):
            for value in (True, float(getattr(self.scope.endpoint, field))):
                endpoint = replace(self.scope.endpoint, **{field: value})
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.start(current_endpoint=endpoint)
                with self.assertRaises(ValueError):
                    self.dispatch(gate, current_endpoint=endpoint)
        self.assertIs(gate.state, DeepMrState.READY)

    def test_transition_and_readback_clocks_cannot_regress(self):
        gate = self.start()
        gate.confirm_probe(replace(self.probe, observed_ns=190), now_ns=190)
        for changes in ({"now_ns": 130}, {"now_ns": 191, "readback": replace(self.probe, observed_ns=189)},
                        {"now_ns": 191, "readback": replace(self.probe, sample_ns=119, observed_ns=191)}):
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                self.dispatch(gate, **changes)
        self.dispatch(gate, now_ns=191, readback=replace(self.probe, observed_ns=191))
        with self.assertRaises(PermissionError):
            self.stop(gate, now_ns=190)
        self.stop(gate, now_ns=192)
        proof = replace(self.proof, mr_task=self.mr_task, mr_dispatched=False, observed_ns=193)
        with self.assertRaises(PermissionError):
            gate.confirm_closed(proof, now_ns=192)
        gate.confirm_closed(proof, now_ns=194)
        with self.assertRaises(PermissionError):
            self.stop(gate, now_ns=193)
