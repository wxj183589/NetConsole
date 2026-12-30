"""Atomic Tasks provenance for Quick Ping and Heartbeat resident rounds."""

from dataclasses import dataclass

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _verify_exact_table
from netconsole.storage.v2_catalog_operator_receipt import _hex


_TABLE = "resident_probe_executions"
_DDL = """CREATE TABLE resident_probe_executions (
    task_id INTEGER PRIMARY KEY REFERENCES collection_admissions(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id)=32),
    activation_sequence INTEGER NOT NULL CHECK(activation_sequence>0),
    activation_sha256 TEXT NOT NULL CHECK(length(activation_sha256)=64),
    round_number INTEGER NOT NULL CHECK(round_number>0),
    operation TEXT NOT NULL CHECK(operation IN ('QUICK_PING','HEARTBEAT')),
    run_id INTEGER CHECK(run_id>0),
    slot_number INTEGER NOT NULL CHECK(slot_number BETWEEN 1 AND 32),
    source_id INTEGER NOT NULL CHECK(source_id>0),
    generation_id INTEGER NOT NULL CHECK(generation_id>0),
    device_id INTEGER NOT NULL CHECK(device_id>0),
    address_id INTEGER NOT NULL CHECK(address_id>0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    CHECK((operation='QUICK_PING' AND run_id IS NULL AND slot_number=1)
       OR (operation='HEARTBEAT' AND run_id IS NOT NULL)),
    UNIQUE(activation_sequence,operation,round_number,device_id,address_id,slot_number),
    UNIQUE(launch_id,operation,run_id,slot_number)
) STRICT"""


@dataclass(frozen=True, slots=True)
class ResidentProbeExecution:
    intent: object
    round_number: int

    def __post_init__(self):
        require_id(self.round_number)
        require_id(self.intent.sequence)
        if (self.intent.action != "ACTIVE" or not _hex(self.intent.launch_id, 32)
                or not _hex(self.intent.record_sha256, 64)):
            raise PermissionError("resident probe execution requires an exact ACTIVE plan")

    def require_current(self, runtime):
        """Call while retaining the site transaction gate through Tasks admission."""
        if runtime.launch_id != self.intent.launch_id or runtime.read_resident_plan_intent() != self.intent:
            raise PermissionError("resident probe activation changed before admission")


def resident_probe_execution_schema(db, *, create=False):
    objects = db.execute(
        "SELECT type,name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (_TABLE, _TABLE),
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(_DDL)
    elif objects != [("table", _TABLE)]:
        raise ValueError("resident probe execution schema has unexpected objects")
    _verify_exact_table(db, _TABLE, _DDL, "resident probe execution")
    if db.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN ('tasks','sessions','collection_admissions')",
    ).fetchone() is not None:
        raise ValueError("resident probe execution requires exact Tasks admission writers")
    return True


def record_resident_probe_admission(db, execution, admission, *, run_id=None, slot_number=1):
    """Commit the original round identity in the same transaction as its Task and Session."""
    if not db.in_transaction or not isinstance(execution, ResidentProbeExecution):
        raise ValueError("resident probe execution requires its open Tasks transaction")
    intent = execution.intent
    if admission.operation == "QUICK_PING":
        if run_id is not None or slot_number != 1:
            raise ValueError("Quick Ping uses its admitted Task and Session without a window run")
        targets = intent.plan["quick_ping"]
    elif admission.operation == "HEARTBEAT":
        require_id(run_id)
        if type(slot_number) is not int or not 1 <= slot_number <= 32:
            raise ValueError("invalid Heartbeat window slot")
        targets = intent.plan["heartbeat"]
    else:
        raise ValueError("resident probe origin requires Quick Ping or Heartbeat")
    if ((admission.site_id, admission.source_id, admission.generation_id)
            != (intent.plan["site_id"], intent.source_id, intent.generation_id)
            or (admission.device_id, admission.address_id) not in {
                (target["device_id"], target["address_id"]) for target in targets
            }):
        raise PermissionError("probe Task is outside the original resident selection")
    scope = (admission.source_id, admission.generation_id, admission.device_id, admission.address_id, admission.role)
    row = db.execute(
        """SELECT a.session_id,a.operation,a.source_id,a.generation_id,a.device_id,a.address_id,a.role,
                  s.task_id,s.source_id,s.generation_id,t.parent_task_id
           FROM collection_admissions a JOIN sessions s USING(session_id) JOIN tasks t ON t.task_id=a.task_id
           WHERE a.task_id=?""", (admission.task_id,),
    ).fetchone()
    if row != (admission.session_id, admission.operation, *scope,
               admission.task_id, admission.source_id, admission.generation_id, None):
        raise PermissionError("resident probe admission differs from its exact Task and Session")
    resident_probe_execution_schema(db, create=True)
    db.execute("INSERT INTO resident_probe_executions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
        admission.task_id, admission.session_id, intent.launch_id, intent.sequence, intent.record_sha256,
        execution.round_number, admission.operation, run_id, slot_number, *scope,
    ))
