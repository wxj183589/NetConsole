"""Actual managed product child loopback and durable launch closure, synthetic DATA only."""

from contextlib import contextmanager, nullcontext
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_child as managed
from netconsole.backend import v2_persistent_product_child as product
from netconsole.backend import v2_product_native_launch as launch
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.storage import v2_persistent_bootstrap as storage
from test_v2_product_heartbeat_approval import _product_fixture, _LAUNCH
from test_v2_product_native_launch import launch_record, stage

_TOKEN = "synthetic-launch-lifecycle-child-token"
_HEADERS = {"x-netconsole-session": _TOKEN}


def _serve_fixture(folder: Path):
    assert "test-data" in folder.parts and os.environ["NETCONSOLE_RUNTIME_MODE"] == "test"
    with pytest.MonkeyPatch.context() as mp:
        f = _product_fixture(mp, folder, native=False)
        enrollment = f.slot.reservation.enrollment
        stage(f.control, launch_record(f.receipt))
        mp.setattr(launch, "_write_marker_handle", f.driver.flush)
        mp.setattr(managed, "read_fixed_catalog_selection", lambda _: f.selection)
        mp.setattr(managed, "read_approved_catalog_receipt", lambda *_a, **_k: f.receipt)
        mp.setattr(managed, "read_fixed_catalog_roster", lambda *_: {})
        mp.setattr(storage, "pin_operator_private_windows_profile", lambda _: nullcontext())
        mp.setattr(managed, "_mount_fixed_renderer", lambda _: None)

        def absent(*_args):
            raise FileNotFoundError("fixture has no other grants")
        mp.setattr(managed, "open_static_export_destination", absent)
        mp.setattr(managed, "read_static_catalog_import_approval", absent)

        @contextmanager
        def lease(value):
            assert value == enrollment
            closed = Event()
            try:
                yield _ReadOnlySite(f.directory, enrollment.site_id, closed)
            finally:
                closed.set()
        mp.setattr(catalog, "open_pinned_catalog_scope", lease)
        return product.serve_product_from_parent(sys.stdin, sys.stdout)


@pytest.mark.parametrize("abrupt", [False, True])
def test_managed_child_close_evidence_requires_positive_owned_exit(tmp_path, abrupt):
    folder = tmp_path / "child"
    folder.mkdir()
    source = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join((str(source / "src"), str(source / "tests"), env.get("PYTHONPATH", "")))
    command = [sys.executable, "-c",
               "from pathlib import Path; from test_v2_native_launch_lifecycle_child import _serve_fixture; "
               "import sys; raise SystemExit(_serve_fixture(Path(sys.argv[1])))", str(folder)]
    events = Queue()
    with (folder / "stderr.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=source, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=log, text=True, encoding="utf-8")
        assert process.stdin is not None and process.stdout is not None

        def pump():
            for line in process.stdout:
                events.put(line)
        reader = Thread(target=pump, daemon=True)
        reader.start()
        try:
            wire = {"schema": 1, "profile": "persistent-readonly", "session_token": _TOKEN,
                    "operator_directory": str(folder), "launch_id": "b"*32}
            process.stdin.write(json.dumps(wire) + "\n")
            process.stdin.flush()
            event = json.loads(events.get(timeout=25))
            assert event["event"] == "listening" and event["launch_id"] == _LAUNCH
            deadline = monotonic() + 15
            while True:
                connection = http.client.HTTPConnection("127.0.0.1", event["port"], timeout=2)
                try:
                    connection.request("GET", "/api/v2/integer/ready", headers=_HEADERS)
                    response = connection.getresponse()
                    if response.status == 200:
                        assert json.loads(response.read())["launch_id"] == _LAUNCH
                        break
                except (OSError, http.client.HTTPException):
                    pass
                finally:
                    connection.close()
                assert process.poll() is None and monotonic() < deadline
                sleep(0.05)
            profile = folder / "synthetic-operator-control"
            intent = (profile / launch._FILENAME).read_bytes()
            consumed = (profile / f"product-native-launch-{_LAUNCH}-consumed.proof").read_bytes()
            closed = profile / f"product-native-launch-{_LAUNCH}-closed.proof"
            assert not closed.exists()
            database = folder / "fixture" / "12" / "history.sqlite3"
            before = database.read_bytes()
            if abrupt:
                process.kill()  # this isolated synthetic child only
                assert process.wait(timeout=20) != 0
                assert not closed.exists()
            else:
                process.stdin.close()
                assert process.wait(timeout=20) == 0
                assert json.loads(events.get(timeout=5)) == {"event": "closed"}
                proof = json.loads(closed.read_bytes())
                assert proof["launch_id"] == _LAUNCH
                assert proof["intent_sha256"] == sha256(intent).hexdigest()
                assert proof["consumed_sha256"] == sha256(consumed).hexdigest()
            assert database.read_bytes() == before
            assert (profile / launch._FILENAME).read_bytes() == intent
            assert (profile / f"product-native-launch-{_LAUNCH}-consumed.proof").read_bytes() == consumed
        finally:
            if not process.stdin.closed:
                process.stdin.close()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            process.stdout.close()
            reader.join(timeout=2)
