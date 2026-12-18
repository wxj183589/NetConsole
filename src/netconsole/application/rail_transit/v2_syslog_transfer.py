"""Explicit private TEST startup capability; no transport, HTTP path, or default enrollment."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from netconsole.core.v2_identity_contract import RawObject
from netconsole.repositories.v2_shadow import Shadow
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import SealedTransferPin, read_single_sealed_transfer
from netconsole.storage.v2_single_transfer_adoption import restore_single


if TYPE_CHECKING:
    from netconsole.services.v2_syslog_history_replay import SyslogHistoryReplay, SyslogReplayPin


def adopt_syslog_transfer(
    staged: Path, *, site_alias: str, archive_pin: SealedTransferPin, origin: SyslogReplayPin, shadow: Shadow,
) -> SyslogHistoryReplay:
    """Enroll one native C06 application payload. Both pins come from trusted handoff.

    The archive does not attest the peer time or site alias; never infer them from its bytes.
    Only receiver Raw is changed here. Existing OFFLINE_REPLAY owns Catalog/History publication.
    """
    from netconsole.services.v2_syslog_history_replay import (
        SyslogHistoryReplay, SyslogReplayPin, validate_syslog_observation,
    )

    run = staged.parent.parent
    if (type(origin) is not SyslogReplayPin or type(archive_pin) is not SealedTransferPin or
            type(shadow) is not Shadow or shadow.root != run / "v2-shadow" or
            origin.scope.site_alias != site_alias or origin.observation.stream != archive_pin.stream or
            shadow.site != archive_pin.stream.site_id):
        raise ValueError("receiver site, run, stream, and trusted Syslog origin must agree")
    report, item = read_single_sealed_transfer(staged, expected=archive_pin, byte_limit=origin.expected_length)
    validate_syslog_observation(origin, item, RawObject.from_bytes(shadow.site, item.capture.payload))
    # Read-only schema/site check before creating any receiver Raw evidence.
    shadow.locate(origin.observation)
    active = Path(os.environ["NETCONSOLE_DATA_ROOT"])
    sink = FileReceiptSink(run / "v2-capture", archive_pin.stream)
    restore_single(sink, item, report.seal)
    return SyslogHistoryReplay(sink, shadow, origin, active_root_pin=active,
                               receipt_order_pin=archive_pin.ordered_receipts_sha256)
