"""AC cycle pre-Owner failure evidence using only in-memory substitutes."""

from contextlib import contextmanager, nullcontext
from sqlite3 import OperationalError
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from netconsole.backend import v2_product_mesh_cycle as cycle
from netconsole.backend import v2_product_runtime_mesh as mesh
from netconsole.repositories.v2_ac_mesh_runtime_origins import AcMeshRuntimeOrigin, _resident_round_digest
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission


class TestAcMeshPreDispatchDrain(TestCase):
    def test_exact_cycle_retry_after_terminal_commit_ack_loss(self):
        site = SimpleNamespace(site_id=1, active=lambda: True)
        identity = SimpleNamespace(source_id=2, generation_id=3)
        runtime = SimpleNamespace(
            launch_id="a" * 32, hold_site=lambda: nullcontext((site, None, None)),
            hold_local_source=lambda _: nullcontext(identity),
        )
        token, cycle_id = object(), "b" * 32
        admission = CollectionAdmission(1, 11, 12, "AC_MESH_LINK", 2, 3, 9, 10, "PRIMARY")
        origin = AcMeshRuntimeOrigin(admission, runtime.launch_id, "c" * 64, "d" * 64)
        target = cycle.MeshCycleTarget("9", "10", "PRIMARY", "192.0.2.1")
        coordinator = object.__new__(mesh.ProductRuntimeMeshCoordinator)
        coordinator.operation, coordinator._admission, coordinator._lock = "AC_MESH_LINK", runtime, RLock()
        coordinator._cycle_reservations = {token: 9}
        coordinator.cancel = Mock()
        scheduler = SimpleNamespace(cancel_owned=Mock())
        member = cycle.ProductMeshCycle(coordinator, scheduler, site)
        member._begin(cycle_id, target, 5, token, None, None)
        member._credential = Mock(return_value="key")
        state, history = ("ADMITTED",) + (None,) * 9, []
        resident_round = (cycle_id, target.address)
        origin_row = (12, origin.launch_id, origin.request_sha256, origin.proof_sha256)
        finish = {"completed": 42, "error_code": "OSError"}
        lose_ack = True
        dispatch_proof = None

        class Query:
            def __init__(self, *, row=None, rows=None):
                self.row, self.rows = row, rows

            def fetchone(self):
                return self.row

            def fetchall(self):
                return self.rows

        class Database:
            def execute(self, sql, values):
                if "FROM collection_admissions a JOIN tasks" in sql:
                    assert values == (11,)
                    return Query(row=state)
                if "FROM history_db.collection_history_index" in sql:
                    assert values == (11, 12)
                    return Query(rows=history)
                if "FROM ac_mesh_resident_rounds" in sql:
                    return Query(row=(*resident_round, _resident_round_digest(*resident_round, origin.proof_sha256)))
                if "FROM ac_mesh_runtime_dispatch_proofs" in sql:
                    return Query(row=dispatch_proof)
                if "FROM history_db.ac_mesh_link_observations" in sql:
                    return Query()
                raise AssertionError(sql)

        @contextmanager
        def transaction(held_site):
            nonlocal lose_ack
            assert held_site is site
            yield Database()
            if lose_ack:
                lose_ack = False
                raise OperationalError("synthetic commit acknowledgement lost")

        def commit(db, held_site, original, **fields):
            nonlocal state
            assert state[0] == "ADMITTED" and held_site is site and original is admission and fields == finish
            state = ("FAILED", None, 42, "FAILED", "OSError") + (None,) * 5
            history.append((11, 12, 1, "AC_MESH_LINK", 2, 3, 9, 10, "PRIMARY", 42, "FAILED", None, None, None, None, None))

        def failed_prepare(*args, **kwargs):
            member.stop(cycle_id)
            failure = OSError("synthetic Raw preparation")
            if not hasattr(mesh, "AcCycleRoundPreparationFailed"):
                coordinator._fail_pre_dispatch(site, admission, None, failure)
            raise mesh.AcCycleRoundPreparationFailed(origin, token, resident_round, failure) from failure

        coordinator.prepare_cycle = Mock(side_effect=failed_prepare)
        with (
            patch.object(cycle, "wait_for_catalog_connection_capacity", return_value=True),
            patch.object(cycle, "run_native_finite_ssh_collection") as dispatch,
            patch.object(mesh, "finish_collection_task", side_effect=OperationalError("synthetic write failed")),
        ):
            if not hasattr(mesh, "AcCycleRoundPreparationFailed"):
                member._run(target, 5, Mock(), "key", token, resident_ac_cycle_id=cycle_id)
                self.assertEqual(member.snapshot()["state"], "drain_unconfirmed")
                return
            with (
                patch.object(mesh, "time_ns", return_value=42),
                patch.object(mesh, "_prepare_collection_finish", return_value=finish),
                patch.object(mesh, "_tasks_history_transaction", side_effect=transaction),
                patch.object(mesh, "_require_committed_admission") as require_admission,
                patch.object(mesh, "_origin_schema", return_value=True),
                patch.object(mesh, "_exact_origin_table", return_value=True),
                patch.object(mesh, "_origin_binding", side_effect=lambda *_: origin_row),
                patch.object(mesh, "_require_no_ac_mesh_history"),
                patch.object(mesh, "_commit_collection_finish", side_effect=commit) as finish_task,
            ):
                member._run(target, 5, Mock(), "key", token, resident_ac_cycle_id=cycle_id)
                self.assertEqual(member.snapshot()["state"], "drain_unconfirmed")
                self.assertEqual(state[0], "FAILED")
                self.assertEqual(coordinator._cycle_reservations, {token: 9})
                identity.generation_id = 4
                self.assertFalse(member.shutdown_drained)
                identity.generation_id = 3
                original_origin = origin_row
                origin_row = (13, *original_origin[1:])
                self.assertFalse(member.shutdown_drained)
                origin_row = original_origin
                dispatch_proof = (1,)
                self.assertFalse(member.shutdown_drained)
                dispatch_proof = None
                original_history = history.pop()
                self.assertFalse(member.shutdown_drained)
                history.append(original_history)
                self.assertEqual(coordinator._cycle_reservations, {token: 9})
                self.assertTrue(member.shutdown_drained)
                self.assertEqual(member.snapshot()["state"], "stopped")
                self.assertEqual(member.snapshot()["last"]["task_id"], "11")
                self.assertEqual(member.snapshot()["rounds_completed"], 1)
                self.assertEqual(coordinator._cycle_reservations, {})
                self.assertTrue(member.shutdown_drained)
                finish_task.assert_called_once()
                self.assertTrue(all(call.args[1] is admission for call in require_admission.call_args_list))
            coordinator.prepare_cycle.assert_called_once()
            coordinator.cancel.assert_not_called()
            scheduler.cancel_owned.assert_not_called()
            dispatch.assert_not_called()
