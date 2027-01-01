"""Recovered AC resource results with a shared scheduler and no native I/O."""

from contextlib import nullcontext
from dataclasses import replace
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from netconsole.backend import v2_persistent_collection_admission as scheduling
from netconsole.backend.v2_product_ac_resource_batch import AcResourceBatchTarget, ProductAcResourceBatch
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem


class TestAcResourceBatchObservedRecovery(TestCase):
    def setUp(self):
        self.scheduler = CollectionScheduler(max_active=1, max_queue=2, raw_budget_bytes=16 * 1024 * 1024)
        self.addCleanup(self.scheduler.shutdown)
        self.coordinator = coordinator = object.__new__(ProductRuntimeAcResourceCoordinator)
        coordinator._lock = RLock()
        coordinator._admission = SimpleNamespace(enrollment=SimpleNamespace(site_id=1))
        coordinator.operation = "AC_FIT_AP_RESOURCES"
        self.batch = ProductAcResourceBatch(coordinator, self.scheduler, lambda: True)
        self.batch._group = "a" * 32
        self.target = AcResourceBatchTarget("9", "10", "PRIMARY", "192.0.2.1")
        self.evidence = CollectionHistoryItem(
            11, 12, 1, coordinator.operation, 2, 3, 9, 10, "PRIMARY", 42, "OBSERVED", 1,
            "a" * 64, "b" * 32, "c" * 32, "ac_fit_ap_resources/session-12/1.raw",
        )

    def test_recover_preserves_observed_without_redispatch(self):
        self.exercise_observed_recovery(False)

    def test_recover_reads_closed_observed_without_parking(self):
        self.exercise_observed_recovery(True)

    def exercise_observed_recovery(self, already_drained):
        batch, coordinator, scheduler = self.batch, self.coordinator, self.scheduler
        batch._rows = [self.row(state="waiting", task_id=None, session_id=None)]
        owner = SimpleNamespace(
            _drain_admission=lambda: self.evidence,
            recover_dispatch_result=Mock(return_value=self.evidence),
        )
        owner.park_batch_reservation = lambda s, k: s.park_device(k, owner)
        coordinator.prepare_batch_target = Mock(return_value={
            "ac_id": "9", "address_id": "10", "role": "PRIMARY", "address": "192.0.2.1",
        })

        def bind(dispatch):
            coordinator._prepared = {dispatch: SimpleNamespace(owner=owner, device_id=9)}
            return owner

        coordinator.batch_owner_token = bind
        batch._credential_key = Mock(return_value=("key", None))
        coordinator.provide = Mock()
        coordinator.run = Mock(return_value={
            "status": "observed", "task_id": 11, "session_id": 12, "count": 1,
            "raw_receipt_sha256": self.evidence.raw_receipt_sha256,
        })
        coordinator.read_batch_evidence = Mock(side_effect=PermissionError("synthetic first readback unavailable"))
        coordinator.cancel = Mock(return_value=True)
        coordinator.batch_task_snapshot = Mock(return_value={"status": "UNAVAILABLE", "tasks": []})
        if already_drained:
            coordinator.batch_task_snapshot.return_value = {"status": "READ", "tasks": [{
                "task_id": 11, "session_id": 12, "state": "COMPLETED", "outcome": "OBSERVED",
            }]}
            owner.recover_dispatch_result.side_effect = [replace(self.evidence, generation_id=99), self.evidence]
        store = SimpleNamespace(resolve=Mock(return_value=SimpleNamespace(port=22, username="mock", password="mock")))
        with patch.object(scheduling, "try_reserve_native_ssh_dispatch", return_value=nullcontext()):
            batch._run_target(0, self.target, "key", store, None)
        self.assertEqual(batch._rows[0]["state"], "readback_unconfirmed" if already_drained else "drain_unconfirmed")
        if already_drained:
            self.assertEqual(batch._rows[0]["reason"], "observed_readback_retry_pending")
        self.assertEqual(scheduler.owns_parked_device("1:9", owner), not already_drained)
        batch._status = "partial" if already_drained else "drain_unconfirmed"
        if already_drained:
            self.assertTrue(batch.recover(batch._group))
            self.assertEqual(batch._rows[0]["state"], "readback_unconfirmed")
        batch.stop(batch._group)
        self.assertTrue(batch.recover(batch._group))
        row = batch.snapshot(group=batch._group)["items"][0]
        self.assertFalse(scheduler.owns_parked_device("1:9", owner))
        self.assertEqual(owner.recover_dispatch_result.call_count, 2 if already_drained else 1)
        coordinator.prepare_batch_target.assert_called_once()
        coordinator.run.assert_called_once()
        self.assertEqual((row["state"], row["fact_count"], row["raw_receipt_sha256"]),
                         ("observed", 1, self.evidence.raw_receipt_sha256))

    @staticmethod
    def row(**overrides):
        return {"ac_id": "9", "address_id": "10", "role": "PRIMARY", "task_id": "11", "session_id": "12",
                "state": "drain_unconfirmed", "raw_receipt_sha256": None, "fact_count": None} | overrides

    def test_recovery_preserves_neighbor_outcomes_and_exact_identity(self):
        for evidence, expected_state, has_receipt in (
            (replace(self.evidence, outcome="FAILED", fact_count=None), "failed", True),
            (replace(self.evidence, outcome="CANCELLED", fact_count=None), "cancelled", True),
            (replace(self.evidence, outcome="RAW_ONLY", fact_count=None), "failed", False),
            (replace(self.evidence, session_id=13), "failed", False),
            (replace(self.evidence, device_id=14), "failed", False),
            (replace(self.evidence, address_id=15), "failed", False),
            (replace(self.evidence, role="BACKUP"), "failed", False),
        ):
            with self.subTest(outcome=evidence.outcome, session=evidence.session_id, device=evidence.device_id,
                              address=evidence.address_id, role=evidence.role):
                owner = object()
                self.batch._rows, self.batch._parked = [self.row()], {0: owner}
                self.batch._status = "drain_unconfirmed"
                self.batch._retain_drained_failure(0, owner, evidence)
                row = self.batch._rows[0]
                self.assertEqual((row["task_id"], row["session_id"]), ("11", "12"))
                self.assertEqual(row["state"], expected_state)
                self.assertEqual(row["raw_receipt_sha256"], evidence.raw_receipt_sha256 if has_receipt else None)
                self.assertIsNone(row["fact_count"])
                self.assertEqual(self.batch._parked, {})
