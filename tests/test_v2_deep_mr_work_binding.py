"""In-memory prototype; no Product schema or runtime enablement."""
import sqlite3
import unittest
from contextlib import closing

from netconsole.repositories.v2_integer_foundation import _STORES
from netconsole.repositories.v2_deep_mr_work_binding import (
    bind_mr, bind_probe, create_binding_schema, read_work_binding, request_work_stop,
    read_verified_work_binding,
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
        self.db.set_authorizer(lambda action, table, column, database, origin:
                               sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_UPDATE
                               and table == "deep_mr_work_bindings" else sqlite3.SQLITE_OK)
        with self.assertRaises(sqlite3.DatabaseError):
            self.mr_bind()
        self.db.set_authorizer(None)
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


    def test_direct_sql_insert_rejects_cross_role_task_or_session_reuse(self):
        self.probe_bind()
        self.mr_bind()
        for task, session in (self.probe, self.mr):
            with self.subTest(task=task), self.assertRaisesRegex(sqlite3.IntegrityError, "reused"):
                self.db.execute("INSERT INTO deep_mr_work_bindings(work_unit_id,online_session_id,probe_task_id,probe_session_id) VALUES (?,2,?,?)", ("d" * 32, task, session))
        # Crossed identities still hit the global constraint before the FK.
        with self.assertRaisesRegex(sqlite3.IntegrityError, "reused"):
            self.db.execute("INSERT INTO deep_mr_work_bindings(work_unit_id,online_session_id,probe_task_id,probe_session_id) VALUES (?,2,?,?)", ("d" * 32, self.mr[0], self.probe[1]))

    def test_direct_sql_update_rejects_cross_work_and_role_reuse(self):
        self.probe_bind()
        self.mr_bind()
        other = self.child("QUICK_PING")
        self.probe_bind(work_unit_id="d" * 32, online_session_id=2, task_id=other[0], session_id=other[1])
        for task, session in (self.probe, self.mr):
            with self.subTest(task=task), self.assertRaisesRegex(sqlite3.IntegrityError, "reused"):
                self.db.execute("UPDATE deep_mr_work_bindings SET probe_task_id=?,probe_session_id=? WHERE work_unit_id=?", (task, session, "d" * 32))
            with self.subTest(mr=task), self.assertRaisesRegex(sqlite3.IntegrityError, "reused"):
                self.db.execute("UPDATE deep_mr_work_bindings SET mr_task_id=?,mr_session_id=? WHERE work_unit_id=?", (task, session, "d" * 32))
        self.assertEqual(read_work_binding(self.db, "d" * 32).probe_task_id, other[0])

    def test_direct_sql_insert_rejects_wrong_operations_and_foreign_round(self):
        # No prior binding: rejection is native admission validation, not UNIQUE.
        with self.assertRaisesRegex(sqlite3.IntegrityError, "probe admission"):
            self.db.execute("INSERT INTO deep_mr_work_bindings(work_unit_id,online_session_id,probe_task_id,probe_session_id) VALUES (?,1,?,?)", (WORK, *self.mr))
        other_probe = self.child("QUICK_PING")
        foreign_mr = self.child("MR_MESH_LINK", parent=2)
        for pair in (other_probe, foreign_mr):
            with self.subTest(pair=pair), self.assertRaisesRegex(sqlite3.IntegrityError, "round admission"):
                self.db.execute("INSERT INTO deep_mr_work_bindings(work_unit_id,online_session_id,probe_task_id,probe_session_id,mr_task_id,mr_session_id) VALUES (?,1,?,?,?,?)", (WORK, *self.probe, *pair))

    def test_direct_sql_update_rejects_wrong_operation_and_scope(self):
        self.probe_bind()
        other_probe = self.child("QUICK_PING")
        foreign_mr = self.child("MR_MESH_LINK", parent=2)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "probe admission"):
            self.db.execute("UPDATE deep_mr_work_bindings SET probe_task_id=?,probe_session_id=? WHERE work_unit_id=?", (*self.mr, WORK))
        for pair in (other_probe, foreign_mr):
            with self.subTest(pair=pair), self.assertRaisesRegex(sqlite3.IntegrityError, "round admission"):
                self.db.execute("UPDATE deep_mr_work_bindings SET mr_task_id=?,mr_session_id=? WHERE work_unit_id=?", (*pair, WORK))
        self.mr_bind()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "round admission"):
            self.db.execute("UPDATE deep_mr_work_bindings SET online_session_id=2 WHERE work_unit_id=?", (WORK,))
        self.assertEqual(read_work_binding(self.db, WORK).online_session_id, 1)



    def test_missing_objects_fail_closed_without_repair(self):
        for kind, name in (("TRIGGER", "deep_mr_binding_insert"),
                           ("TRIGGER", "deep_mr_binding_update"),
                           ("INDEX", "deep_mr_exact_session"),
                           ("TABLE", "deep_mr_work_bindings")):
            with self.subTest(name=name):
                self.db.execute("SAVEPOINT damage")
                self.db.execute(f"DROP {kind} {name}")
                before = self.db.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY type,name").fetchall()
                with self.assertRaisesRegex(ValueError, "complete exact"):
                    self.probe_bind()
                self.assertEqual(self.db.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY type,name").fetchall(), before)
                self.db.execute("ROLLBACK TO damage")
                self.db.execute("RELEASE damage")

    def test_same_named_noop_trigger_and_wrong_index_rejected(self):
        for kind, name, sql in (
                ("TRIGGER", "deep_mr_binding_insert", "CREATE TRIGGER deep_mr_binding_insert BEFORE INSERT ON deep_mr_work_bindings BEGIN SELECT 1; END"),
                ("INDEX", "deep_mr_exact_session", "CREATE UNIQUE INDEX deep_mr_exact_session ON sessions(session_id,task_id)")):
            with self.subTest(name=name):
                self.db.execute("SAVEPOINT damage")
                self.db.execute(f"DROP {kind} {name}")
                self.db.execute(sql)
                with self.assertRaisesRegex(ValueError, "complete exact"):
                    self.probe_bind()
                self.db.execute("ROLLBACK TO damage")
                self.db.execute("RELEASE damage")

    def test_damaged_capability_rejects_mr_and_durable_stop_success(self):
        self.probe_bind()
        self.db.execute("DROP TRIGGER deep_mr_binding_update")
        before = read_work_binding(self.db, WORK)
        with self.assertRaisesRegex(ValueError, "complete exact"):
            self.mr_bind()
        with self.assertRaisesRegex(ValueError, "complete exact"):
            request_work_stop(self.db, work_unit_id=WORK, expected_revision=0, stop_id=STOP)
        self.assertEqual(read_work_binding(self.db, WORK), before)
        self.assertIsNone(before.stop_id)



    def verified(self, **overrides):
        scope = dict(online_session_id=1, launch_id=LAUNCH, device_id=1,
                     address_id=1, role="PRIMARY", source_id=1, generation_id=1)
        return read_verified_work_binding(self.db, WORK, **(scope | overrides))

    def test_verified_read_is_read_only_including_terminal_children_and_stop(self):
        self.probe_bind()
        self.assertEqual(self.verified(), read_work_binding(self.db, WORK))
        self.mr_bind()
        request_work_stop(self.db, work_unit_id=WORK, expected_revision=1, stop_id=STOP)
        self.db.execute("UPDATE tasks SET state='CANCELLED'")
        self.db.execute("UPDATE mr_online_sessions SET state='STOPPED',closed_at_ns=2 WHERE online_session_id=1")
        self.db.execute("PRAGMA query_only=ON")
        before = self.db.total_changes
        self.assertEqual(self.verified(), read_work_binding(self.db, WORK))
        self.assertEqual(self.db.total_changes, before)
        self.assertTrue(self.db.in_transaction)
        self.db.execute("PRAGMA query_only=OFF")

    def test_verified_read_rejects_upstream_admission_changes(self):
        self.probe_bind()
        self.mr_bind()
        for task in (self.probe[0], self.mr[0]):
            for field, value in (("operation", "HEARTBEAT"), ("device_id", 2),
                                 ("address_id", 2), ("role", "BACKUP"),
                                 ("source_id", 2), ("generation_id", 2)):
                with self.subTest(task=task, field=field):
                    self.db.execute("SAVEPOINT tamper")
                    self.db.execute(f"UPDATE collection_admissions SET {field}=? WHERE task_id=?", (value, task))
                    before = self.db.total_changes
                    with self.assertRaises(ValueError):
                        self.verified()
                    self.assertEqual(self.db.total_changes, before)
                    self.db.execute("ROLLBACK TO tamper")
                    self.db.execute("RELEASE tamper")

    def test_verified_read_rejects_coordinated_source_and_parent_changes(self):
        self.probe_bind()
        self.mr_bind()
        self.db.execute("SAVEPOINT tamper")
        self.db.execute("UPDATE sessions SET source_id=2,generation_id=2")
        self.db.execute("UPDATE collection_admissions SET source_id=2,generation_id=2")
        with self.assertRaisesRegex(ValueError, "source differs"):
            self.verified()
        self.db.execute("ROLLBACK TO tamper")
        self.db.execute("RELEASE tamper")
        self.db.execute("UPDATE mr_online_sessions SET role='BACKUP' WHERE online_session_id=1")
        self.db.execute("UPDATE collection_admissions SET role='BACKUP'")
        with self.assertRaisesRegex(ValueError, "scope differs"):
            self.verified()

    def test_verified_read_rejects_foreign_round_and_session_pair(self):
        self.probe_bind()
        self.mr_bind()
        self.db.execute("UPDATE mr_online_session_rounds SET online_session_id=2 WHERE task_id=?", (self.mr[0],))
        with self.assertRaisesRegex(ValueError, "round differs"):
            self.verified()
        self.db.execute("UPDATE mr_online_session_rounds SET online_session_id=1 WHERE task_id=?", (self.mr[0],))
        other = self.child("QUICK_PING")
        self.db.execute("DELETE FROM collection_admissions WHERE task_id=?", (other[0],))
        self.db.execute("UPDATE collection_admissions SET session_id=? WHERE task_id=?", (other[1], self.probe[0]))
        with self.assertRaises(ValueError):
            self.verified()

    def test_verified_read_requires_original_scope_transaction_and_capability(self):
        self.probe_bind()
        for field, value in (("online_session_id", 2), ("launch_id", "d" * 32),
                             ("role", "BACKUP"), ("device_id", 2), ("address_id", 2),
                             ("source_id", 2), ("generation_id", 2)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.verified(**{field: value})
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "read transaction"):
            self.verified()
        self.db.execute("BEGIN")
        self.db.execute("DROP TRIGGER deep_mr_binding_insert")
        with self.assertRaisesRegex(ValueError, "complete exact"):
            self.verified()



if __name__ == "__main__":
    unittest.main()
