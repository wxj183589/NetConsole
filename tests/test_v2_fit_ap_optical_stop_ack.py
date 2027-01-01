"""Exact FIT-AP optical stop; no sockets or persistent data."""

from contextlib import nullcontext
from threading import Event, Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from netconsole.backend import v2_product_runtime_optical as optical
from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem, CollectionTaskStatus


class TestFitApOpticalStopAck(TestCase):
    def test_terminal_write_without_ack_keeps_original_owner_recoverable(self):
        site = SimpleNamespace(transaction_guard=nullcontext)
        admission = SimpleNamespace(
            task_id=11, session_id=12, operation="FIT_AP_OPTICAL", site_id=1,
            source_id=2, generation_id=3, device_id=9, address_id=10, role="PRIMARY",
        )
        runtime = SimpleNamespace(hold_site=lambda: nullcontext((site, None, None)), enrollment=admission)
        owner = object.__new__(optical.RuntimeFitApOpticalOwner)
        owner._runtime_binding = SimpleNamespace(admission=admission)
        owner._runtime_admission = runtime
        owner._lock, owner._stop = Lock(), Event()
        owner._credential_provider = owner._readback = None
        owner._used = owner._settled_unstarted = owner._close_unconfirmed = False
        owner.run = Mock(side_effect=AssertionError("stop must not collect"))

        coordinator = object.__new__(optical.ProductRuntimeOpticalCoordinator)
        coordinator.operation, coordinator._lock, coordinator._admission = admission.operation, Lock(), runtime
        coordinator.batch = None
        coordinator._make_owner = Mock(side_effect=AssertionError("stop must not allocate a successor"))
        coordinator._prepared = {"original": SimpleNamespace(owner=owner, request_id="original", device_id=9)}
        scheduler = SimpleNamespace(
            owns_job=Mock(return_value=False), owns_parked_device=Mock(return_value=False), cancel_owned=Mock(),
        )
        scope = (11, 12, "FIT_AP_OPTICAL")
        rows = [CollectionTaskStatus(*scope, "ADMITTED", None, None, None), None]
        code = "SYNTHETIC_PRE_DISPATCH_REJECTION"

        def lose_ack(held_site, original, **fields):
            self.assertIs(held_site, site)
            self.assertIs(original, admission)
            self.assertEqual(fields, {"outcome": "FAILED", "error_code": code, "observed_at_ns": 42})
            rows[:] = [
                CollectionTaskStatus(*scope, "FAILED", "FAILED", None, 42),
                CollectionHistoryItem(11, 12, 1, "FIT_AP_OPTICAL", 2, 3, 9, 10, "PRIMARY", 42,
                                      "FAILED", None, None, None, None, None),
            ]
            raise OSError("synthetic lost terminal acknowledgement")

        with (
            patch.object(optical, "time_ns", return_value=42),
            patch.object(optical, "read_collection_task", side_effect=lambda *_: rows[0]),
            patch.object(optical, "read_collection_history_task", side_effect=lambda *_: rows[1]),
            patch.object(optical, "finish_collection_task", side_effect=lose_ack) as finish,
            patch.object(optical, "_require_raw_tasks_history_binding", side_effect=["different", code]) as verify,
        ):
            with self.assertRaisesRegex(OSError, "lost terminal acknowledgement"):
                owner.reject_before_dispatch(code)
            self.assertEqual(rows[0].state, "FAILED")
            self.assertEqual(owner.unattended_state, "DRAIN_UNCONFIRMED")
            self.assertFalse(owner.shutdown_drained)

            pending = coordinator.cancel_exact_task(scheduler, 11, 12)
            self.assertEqual((pending["state"], pending["drain"], pending["individual_cancel_available"]),
                             ("FAILED", "DRAIN_PENDING", True))
            self.assertFalse(owner.shutdown_drained)

            # A concurrent readback holding the same owner lock is not drain proof.
            with owner._lock:
                busy = coordinator.cancel_exact_task(scheduler, 11, 12)
                self.assertEqual(busy["drain"], "DRAIN_PENDING")
                verify.assert_called_once_with(site, rows[1])

            drained = coordinator.cancel_exact_task(scheduler, 11, 12)
            self.assertEqual((drained["state"], drained["drain"], drained["individual_cancel_available"]),
                             ("FAILED", "DRAINED", False))
            self.assertTrue(owner.shutdown_drained)
            self.assertEqual(coordinator.cancel_exact_task(scheduler, 11, 12), drained)
            self.assertEqual(verify.call_count, 2)
            finish.assert_called_once()
            owner.run.assert_not_called()
            coordinator._make_owner.assert_not_called()
