"""In-memory prototype; no Product schema or runtime enablement."""
import sqlite3
import unittest
from contextlib import closing

from netconsole.repositories.v2_integer_foundation import _STORES
from netconsole.repositories.v2_deep_mr_work_binding import (
    bind_mr, bind_probe, create_binding_schema, read_work_binding, request_work_stop,
)

WORK = "a" * 32
LAUNCH = "b" * 32
STOP = "c" * 32


class DeepMrWorkBindingTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(_STORES["tasks"])
        self.db.execute("BEGIN")
        create_binding_schema(self.db)
        for number in (1, 2):
            self.db.execute("INSERT INTO mr_online_sessions VALUES (?, ?,1,1,'PRIMARY','192.0.2.1',5,'RUNNING',1,NULL)", (number, LAUNCH))
        self.probe = self.child("QUICK_PING")
        self.mr = self.child("MR_MESH_LINK", parent=1)

    def child(self, operation, parent=None, source=1):
        task = self.db.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid
        session = self.db.execute("INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,?,1)", (task, source)).lastrowid
        self.db.execute("INSERT INTO collection_admissions(task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns) VALUES (?,?,?,?,1,1,1,'PRIMARY',1)", (task, session, operation, source))
        if parent:
            self.db.execute("INSERT INTO mr_online_session_rounds VALUES (?,1,?,?,0)", (parent, task, session))
        return task, session

    def probe_bind(self, **overrides):
        values = dict(work_unit_id=WORK, online_session_id=1, launch_id=LAUNCH,
                      task_id=self.probe[0], session_id=self.probe[1])
        return bind_probe(self.db, **(values | overrides))

    def mr_bind(self, **overrides):
        values = dict(work_unit_id=WORK, launch_id=LAUNCH, expected_revision=0,
                      task_id=self.mr[0], session_id=self.mr[1])
        return bind_mr(self.db, **(values | overrides))

    def test_exact_native_session_and_pair_round_trip(self):
        self.assertEqual(self.probe_bind(), self.probe_bind())
        bound = self.mr_bind()
        self.assertEqual((bound.mr_task_id, bound.mr_session_id, bound.revision), (*self.mr, 1))
        self.db.commit()
        self.assertEqual(read_work_binding(self.db, WORK), bound)
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_cross_task_session_rejected_by_helper_and_composite_fk(self):
        with self.assertRaises(ValueError):
            self.probe_bind(session_id=self.mr[1])
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO deep_mr_work_bindings(work_unit_id,online_session_id,probe_task_id,probe_session_id) VALUES (?,1,?,?)", (WORK, self.probe[0], self.mr[1]))
        self.assertEqual(self.db.execute("SELECT count(*) FROM deep_mr_work_bindings").fetchone(), (0,))

    def test_probe_cannot_be_reused_in_foreign_session_or_work(self):
        self.probe_bind()
        with self.assertRaises(ValueError):
            self.probe_bind(online_session_id=2)
        with self.assertRaises(sqlite3.IntegrityError):
            self.probe_bind(work_unit_id="d" * 32, online_session_id=2)
        self.assertEqual(read_work_binding(self.db, WORK).online_session_id, 1)

    def test_foreign_mr_round_same_endpoint_is_not_same_run(self):
        self.probe_bind()
        other = self.child("MR_MESH_LINK", parent=2)
        with self.assertRaises(ValueError):
            self.mr_bind(task_id=other[0], session_id=other[1])
        self.assertIsNone(read_work_binding(self.db, WORK).mr_task_id)

    def test_source_launch_and_dispatch_state_rejected(self):
        self.probe_bind()
        with self.assertRaises(ValueError):
            self.mr_bind(launch_id="d" * 32)
        self.db.execute("UPDATE collection_admissions SET source_id=2 WHERE task_id=?", (self.mr[0],))
        with self.assertRaises(ValueError):
            self.mr_bind()
        self.db.execute("UPDATE collection_admissions SET source_id=1 WHERE task_id=?", (self.mr[0],))
        self.db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=?", (self.mr[0],))
        with self.assertRaises(ValueError):
            self.mr_bind()

    def test_stop_wins_before_mr_cas(self):
        self.probe_bind()
        stopped = request_work_stop(self.db, work_unit_id=WORK, expected_revision=0, stop_id=STOP)
        with self.assertRaises(ValueError):
            self.mr_bind()
        self.assertEqual(stopped, request_work_stop(self.db, work_unit_id=WORK, expected_revision=0, stop_id=STOP))
        with self.assertRaises(ValueError):
            request_work_stop(self.db, work_unit_id=WORK, expected_revision=1, stop_id="d" * 32)
        self.assertIsNone(stopped.mr_task_id)

    def test_mr_wins_then_stale_stop_must_retry(self):
        self.probe_bind()
        self.mr_bind()
        with self.assertRaises(ValueError):
            request_work_stop(self.db, work_unit_id=WORK, expected_revision=0, stop_id=STOP)
        stopped = request_work_stop(self.db, work_unit_id=WORK, expected_revision=1, stop_id=STOP)
        self.assertEqual((stopped.mr_task_id, stopped.revision), (self.mr[0], 2))
        with self.assertRaises(ValueError):
            self.mr_bind(expected_revision=2)

    def test_caller_rollback_removes_binding_and_new_admission(self):
        self.db.commit()
        before = self.db.execute("SELECT count(*) FROM tasks").fetchone()
        self.db.execute("BEGIN")
        task, session = self.child("QUICK_PING")
        self.probe_bind(task_id=task, session_id=session)
        self.db.rollback()
        self.assertEqual(self.db.execute("SELECT count(*) FROM tasks").fetchone(), before)
        with self.assertRaises(LookupError):
            read_work_binding(self.db, WORK)

    def test_helper_savepoint_rolls_back_trigger_failure_not_caller_work(self):
        self.probe_bind()
        self.db.execute("CREATE TRIGGER reject_binding AFTER UPDATE ON deep_mr_work_bindings BEGIN SELECT RAISE(FAIL,'injected'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.mr_bind()
        bound = read_work_binding(self.db, WORK)
        self.assertEqual((bound.mr_task_id, bound.revision), (None, 0))
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT count(*) FROM tasks").fetchone(), (2,))

    def test_missing_capability_not_created_by_read_or_bind(self):
        with closing(sqlite3.connect(":memory:")) as legacy:
            with self.assertRaises(sqlite3.OperationalError):
                read_work_binding(legacy, WORK)
            self.assertEqual(legacy.execute("SELECT name FROM sqlite_schema").fetchall(), [])

    def test_explicit_caller_transaction_and_foreign_keys_required(self):
        self.db.commit()
        with self.assertRaises(ValueError):
            self.probe_bind()
        self.db.execute("PRAGMA foreign_keys=OFF")
        self.db.execute("BEGIN")
        with self.assertRaises(ValueError):
            self.probe_bind()


if __name__ == "__main__":
    unittest.main()
