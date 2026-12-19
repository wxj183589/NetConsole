"""One synthetic, finite writer job for the POSIX Node process-chain acceptance."""
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionMode,
)
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationKey,
    StreamKey,
    TargetRole,
)
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

active = Path(os.environ["NETCONSOLE_DATA_ROOT"])
authority = str(UUID(int=1))
site, mode = "demo", CollectionMode.COLLECT_ONLY
stream = StreamKey(*(str(UUID(int=n)) for n in (1, 2, 3, 4)))
payload = b"synthetic process response\r\n"
ledger = active.parent / "ground-run-ledger"
ledger.mkdir(mode=0o700)
Shadow(active.parent / "v2-shadow", authority).create()
sink = FileReceiptSink(active.parent / "v2-capture", stream)
engine = CollectionEngine()


def work(stop):
    return engine.execute(
        mode, stream=stream, stop=stop, timeout_s=2, selectors=("sample",),
        acquire=lambda *_: Capture(payload, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY),
        persist=sink.commit,
    )


writer = GroundRunRegistry(ledger, active_data_root=active)
try:
    run = writer.submit(site, mode, work)
    deadline = monotonic() + 4
    while monotonic() < deadline:
        row = writer.status(site, mode, run.run_id)
        if row.state in {"COMPLETED", "FAILED", "CANCELLED"}:
            break
        sleep(0.01)
    else:
        raise RuntimeError("synthetic writer did not terminate")
    assert row.state == "COMPLETED"
    assert row.progress is not None and row.progress.received == row.progress.persisted == 1
    assert sink.replay(ObservationKey(stream, 1)).received.capture.payload == payload
    pin = writer.pin_terminal(authority, site, mode, run.run_id)
finally:
    if not writer.close():
        raise RuntimeError("synthetic writer did not release the registry")

# This stdout pipe is a test-owned local handoff, not a log. Remain alive
# until the test explicitly releases the process-exit gate.
print(json.dumps({"pin": asdict(pin), "expected": row.model_dump(mode="json")}), flush=True)
if sys.stdin.readline() != "exit\n":
    raise RuntimeError("synthetic writer exit acknowledgement missing")
