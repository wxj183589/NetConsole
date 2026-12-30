"""Original writer, endpoint and Raw slot identities for native switch Tasks."""

from contextlib import closing
from dataclasses import dataclass, replace
from hashlib import sha256
from json import dumps
from time import time_ns

from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_integer_foundation import (
    _finite_batch_origin_schema_ready, _ground_switch_dispatch_origin_schema_ready, _verify_collection_schema,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex


_OPERATIONS = frozenset({"SWITCH_PORT_INVENTORY", "SWITCH_LLDP"})
_TABLE = "switch_runtime_origins"
_DDL = """CREATE TABLE switch_runtime_origins (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    local_device_id INTEGER NOT NULL CHECK(local_device_id > 0),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 2 AND 45),
    vendor TEXT NOT NULL CHECK(vendor IN ('H3C','ZTE')),
    raw_file_id TEXT,
    receipt_file_id TEXT,
    proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256) = 64 AND proof_sha256 NOT GLOB '*[^0-9a-f]*'),
    CHECK ((raw_file_id IS NULL AND receipt_file_id IS NULL) OR
           (raw_file_id IS NOT NULL AND receipt_file_id IS NOT NULL AND raw_file_id <> receipt_file_id
            AND length(raw_file_id) = 32 AND raw_file_id NOT GLOB '*[^0-9a-f]*'
            AND length(receipt_file_id) = 32 AND receipt_file_id NOT GLOB '*[^0-9a-f]*'))
) STRICT"""


@dataclass(frozen=True, slots=True)
class SwitchRuntimeOrigin:
    admission: tasks.CollectionAdmission
    launch_id: str
    local_device_id: int
    address: str
    vendor: str
    admitted_at_ns: int
    raw_file_id: str | None = None
    receipt_file_id: str | None = None

    def proof(self, *, ground_dispatch=None):
        a = self.admission
        scope = (
            a.site_id, a.task_id, a.session_id, a.operation, a.source_id, a.generation_id,
            a.device_id, a.address_id, a.role, self.launch_id, self.local_device_id, self.address,
            self.vendor, self.admitted_at_ns, self.raw_file_id, self.receipt_file_id,
        )
        if ground_dispatch is not None:
            scope += ("GROUND", ground_dispatch.cycle_id, ground_dispatch.round_number,
                      ground_dispatch.position, ground_dispatch.dispatch_id)
        return sha256(dumps(scope, separators=(",", ":")).encode("ascii")).hexdigest()


def switch_runtime_origin_schema_ready(db, *, create=False):
    return _finite_batch_origin_schema_ready(db, _TABLE, _DDL, "switch runtime origin", create=create)


def _insert_switch_runtime_origin(db, origin, *, ground_dispatch=None):
    switch_runtime_origin_schema_ready(db, create=True)
    a = origin.admission
    db.execute(
        "INSERT INTO switch_runtime_origins VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (a.task_id, a.session_id, origin.launch_id, origin.local_device_id, origin.address, origin.vendor,
         origin.raw_file_id, origin.receipt_file_id, origin.proof(ground_dispatch=ground_dispatch)),
    )


def admit_runtime_switch_task(site, *, operation, target, launch_id, vendor):
    """Commit endpoint provenance together with the original Task and Session."""
    if operation not in _OPERATIONS or target.kind != "switch" or not _hex(launch_id, 32) or launch_id == "0" * 32:
        raise PermissionError("standalone switch operation or launch differs")
    values = tasks._validate_scope(
        site, operation, None, target.source_id, target.generation_id, target.device_id, target.address_id, target.role,
    )
    stamp = time_ns()
    with tasks._tasks_transaction(site) as db:
        admission = tasks._insert_collection_admission(db, values, operation, target.role, stamp)
        origin = SwitchRuntimeOrigin(admission, launch_id, target.local_device_id, target.address, vendor, stamp)
        _insert_switch_runtime_origin(db, origin)
        tasks._require_committed_admission(db, admission)
    return origin


def bind_runtime_switch_raw(site, origin, *, raw_file_id, receipt_file_id):
    """Record the provisioned empty slot identities before dispatch can start."""
    admission = origin.admission
    bound = replace(origin, raw_file_id=raw_file_id, receipt_file_id=receipt_file_id)
    with tasks._tasks_transaction(site) as db:
        if not switch_runtime_origin_schema_ready(db):
            raise PermissionError("standalone switch origin is missing")
        tasks._require_committed_admission(db, admission)
        if db.execute(
            """UPDATE switch_runtime_origins SET raw_file_id=?, receipt_file_id=?, proof_sha256=?
               WHERE task_id=? AND session_id=? AND proof_sha256=? AND raw_file_id IS NULL AND receipt_file_id IS NULL
                 AND EXISTS (SELECT 1 FROM tasks WHERE task_id=? AND state='ADMITTED')""",
            (raw_file_id, receipt_file_id, bound.proof(), admission.task_id, admission.session_id, origin.proof(),
             admission.task_id),
        ).rowcount != 1:
            raise PermissionError("standalone switch Raw binding changed before dispatch")


def read_retired_switch_origins(site, *, current_launch_id, source_id, generation_id, after_task_id):
    """Return a bounded page to be checked against verified writer exit evidence."""
    tasks._require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not switch_runtime_origin_schema_ready(db):
            return ()
        _verify_collection_schema(db, "tasks")
        standalone = ""
        if _ground_switch_dispatch_origin_schema_ready(db):
            standalone = "AND NOT EXISTS (SELECT 1 FROM ground_switch_dispatch_origins g WHERE g.task_id=o.task_id)"
        return db.execute(
            f"""SELECT o.task_id,o.session_id,o.launch_id,o.local_device_id,o.address,o.vendor,
                       o.raw_file_id,o.receipt_file_id,o.proof_sha256,
                       a.operation,a.device_id,a.address_id,a.role,a.admitted_at_ns,a.started_at_ns,t.state
                FROM switch_runtime_origins o JOIN tasks t USING(task_id)
                JOIN collection_admissions a USING(task_id)
                WHERE o.launch_id<>? AND a.source_id=? AND a.generation_id=? AND o.task_id>?
                  AND t.state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING','DRAIN_UNCONFIRMED') {standalone}
                ORDER BY o.task_id LIMIT 64""",
            (current_launch_id, source_id, generation_id, after_task_id),
        ).fetchall()


def verify_retired_switch_origin(site, row, *, source_id, generation_id):
    (task, session, launch, local, address, vendor, raw, receipt, proof,
     operation, device, address_id, role, admitted, started, state) = row
    admission = tasks.CollectionAdmission(site.site_id, task, session, operation, source_id, generation_id,
                                           device, address_id, role)
    origin = SwitchRuntimeOrigin(admission, launch, local, address, vendor, admitted, raw, receipt)
    if operation not in _OPERATIONS or origin.proof() != proof:
        raise PermissionError("standalone switch origin differs from its admission")
    tasks._require_admission_identity(site, admission)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        tasks._require_committed_admission(db, admission)
    return origin, state, started
