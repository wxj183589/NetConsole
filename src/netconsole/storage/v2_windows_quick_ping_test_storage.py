"""Fail-closed native storage for a fresh, pre-enrolled Quick Ping TEST slot."""

from contextlib import contextmanager
import os
from pathlib import Path
from typing import Iterator

from netconsole.core.v2_identity_contract import StreamKey, TargetRole
from netconsole.storage.v2_syslog_test_segment import TestQuickPingReceiptSegment
from netconsole.storage.v2_windows_capture_probe import (
    open_private_windows_test_raw,
    open_private_windows_test_receipt_index,
    require_windows_test_capture_scope,
)


@contextmanager
def open_private_windows_test_quick_ping(
    root: Path, slot: str, stream: StreamKey, *, role: TargetRole,
) -> Iterator[TestQuickPingReceiptSegment]:
    """Reuse the native Raw/index pins, without provisioning a slot or starting a child.

    An admitted owner must supply its reserved slot and exact stream. A previously
    used or partly written slot is evidence, not an opportunity to reopen a
    writer. Only the caller can confirm whether the source really exited; this
    context never seals on exit.
    """

    if type(stream) is not StreamKey or (role is not TargetRole.PRIMARY and role is not TargetRole.BACKUP):
        raise ValueError("one typed Quick Ping stream and explicit target role required")
    require_windows_test_capture_scope(root, slot)
    with open_private_windows_test_raw(root, slot) as raw:
        if os.fstat(raw.fileno()).st_size != 0:
            raise ValueError("Quick Ping TEST Raw slot is not new; preserve existing bytes")
        with open_private_windows_test_receipt_index(root, slot) as db:
            if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is not None:
                raise ValueError("Quick Ping TEST receipt slot is not new; preserve existing index")
            yield TestQuickPingReceiptSegment(raw, db, stream, role=role)
