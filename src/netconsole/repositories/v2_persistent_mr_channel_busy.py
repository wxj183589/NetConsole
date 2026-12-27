"""Independent radio-scoped Facts for native MR Channel Busy observations."""

from contextlib import closing
import re

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _MR_CHANNEL_BUSY_FACTS_DDL, _MR_CHANNEL_BUSY_RANGE_DDL, _verify_exact_table,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _commit_collection_finish, _prepare_collection_finish,
    _tasks_history_transaction,
)

_COLUMNS = (
    "session_id,sequence,ordinal,device_id,address_id,source_id,generation_id,received_ns,radio,row_index,device_time,"
    "ctl_busy,tx_busy,rx_busy,ext_busy,ctl_channel,channel_band,bandwidth_mhz,record_interval_seconds,receipt_sha256"
)
_READ = f"SELECT {_COLUMNS} FROM mr_channel_busy_facts WHERE session_id=? AND sequence=? ORDER BY ordinal"
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]")


def _validate_rows(admission: CollectionAdmission, rows: tuple, receipt_sha256: str) -> None:
    if (type(admission) is not CollectionAdmission or admission.operation != "MR_CHANNEL_BUSY"
            or type(rows) is not tuple or not 1 <= len(rows) <= 256
            or type(receipt_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", receipt_sha256) is None):
        raise ValueError("exact Channel Busy admission, rows and receipt required")
    ordinals = set()
    row_indexes = set()
    for row in rows:
        if type(row) is not tuple or len(row) != 20:
            raise ValueError("invalid Channel Busy Facts row")
        (session, sequence, ordinal, device, address, source, generation, received, radio, row_index, device_time,
         ctl, tx, rx, ext, channel, band, bandwidth, interval, digest) = row
        ids = (session, sequence, ordinal, device, address, source, generation, received)
        if any(type(value) is not int or value <= 0 for value in ids):
            raise ValueError("Channel Busy integer identity is invalid")
        if (type(radio) is not int or type(row_index) is not int or type(device_time) is not str
                or type(channel) is not int or type(band) is not str
                or type(bandwidth) not in (int, float) or type(interval) is not int
                or type(digest) is not str):
            raise ValueError("Channel Busy field types are invalid")
        if (session != admission.session_id or device != admission.device_id or address != admission.address_id
                or source != admission.source_id or generation != admission.generation_id or radio not in (1, 2, 3)
                or not 1 <= row_index <= 999 or _CLOCK.fullmatch(device_time) is None or not 1 <= channel <= 233
                or not 1 <= len(band) <= 16 or not 1 <= bandwidth <= 1000
                or not 1 <= interval <= 3600 or digest != receipt_sha256):
            raise ValueError("Channel Busy Facts differ from exact operation scope")
        if any(value is not None and (type(value) is not int or not 0 <= value <= 100) for value in (ctl, tx, rx, ext)):
            raise ValueError("Channel Busy percentage is outside 0-100")
        if ordinal in ordinals or row_index in row_indexes:
            raise ValueError("Channel Busy Facts contain duplicate row identity")
        ordinals.add(ordinal)
        row_indexes.add(row_index)


def commit_channel_busy_observations(
    site, admission: CollectionAdmission, rows: tuple, *, raw_receipt_sha256: str,
    raw_file_id: str, receipt_file_id: str, sequence: int = 1,
) -> int:
    """Commit the exact Raw-bound Facts, History index and Tasks terminal state."""
    _validate_rows(admission, rows, raw_receipt_sha256)
    sequence = require_id(sequence)
    if any(row[1] != sequence for row in rows):
        raise PermissionError("Channel Busy sequence differs from exact Raw receipt")
    prepared = _prepare_collection_finish(
        site, admission, outcome="OBSERVED", fact_count=len(rows),
        raw_receipt_sha256=raw_receipt_sha256, raw_file_id=raw_file_id, receipt_file_id=receipt_file_id,
        raw_locator=f"mr_channel_busy/session-{admission.session_id}/{sequence}.raw",
        observed_at_ns=rows[0][7],
    )
    with _tasks_history_transaction(site) as db:
        if db.execute("SELECT state FROM tasks WHERE task_id=?", (admission.task_id,)).fetchone() != ("RUNNING",):
            raise PermissionError("Channel Busy Facts require the exact running Task")
        _verify_exact_table(db, "mr_channel_busy_facts", _MR_CHANNEL_BUSY_FACTS_DDL, "Channel Busy Facts", schema="history_db")
        index = db.execute("SELECT type,tbl_name,sql FROM history_db.sqlite_schema WHERE name='mr_channel_busy_history_range'").fetchone()
        if index is None or index[:2] != ("index", "mr_channel_busy_facts") or " ".join(index[2].split()) != " ".join(_MR_CHANNEL_BUSY_RANGE_DDL.split()):
            raise ValueError("Channel Busy History range index differs from V2 contract")
        prior = db.execute("SELECT 1 FROM history_db.mr_channel_busy_facts WHERE session_id=? AND sequence=? LIMIT 1",
                           (admission.session_id, sequence)).fetchone()
        if prior is not None:
            raise ValueError("Channel Busy sequence already has Facts")
        db.executemany(f"INSERT INTO history_db.mr_channel_busy_facts ({_COLUMNS}) VALUES ({','.join('?' for _ in range(20))})", rows)
        _commit_collection_finish(db, site, admission, **prepared)
    return len(read_channel_busy_observations(site, rows))


def read_channel_busy_observations(site, expected: tuple) -> tuple:
    if type(expected) is not tuple or not expected or not site.active():
        raise PermissionError("exact Channel Busy Facts scope required")
    with site.transaction_guard(), closing(site._open("history")) as db:
        _verify_exact_table(db, "mr_channel_busy_facts", _MR_CHANNEL_BUSY_FACTS_DDL, "Channel Busy Facts")
        actual = tuple(db.execute(_READ, expected[0][:2]).fetchall())
    if actual != expected:
        raise ValueError("Channel Busy Facts differ from exact verified Raw")
    return actual
