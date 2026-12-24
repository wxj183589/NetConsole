"""AC resource snapshots on disk across abrupt TEST collector process exits."""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event

import pytest

from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.application.rail_transit.v2_persistent_ac_resources import _receipt
from netconsole.core.runtime_environment import validate_data_root
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    commit_terminal_fit_ap_resource_snapshot,
    read_fit_ap_resource_current,
)
from netconsole.core.v2_integer_identity import SourceDeviceKey
from test_v2_product_runtime_ac_resources import _OUTPUTS


def _collector_child(config):
    """Exit as an OS process without owner shutdown or Python finalizers."""
    assert os.environ["NETCONSOLE_RUNTIME_MODE"] == RuntimeMode.TEST.value
    directory = Path(config["directory"]).resolve(strict=True)
    validate_data_root(directory.parent, mode=RuntimeMode.TEST)
    request = capture.IntegerAcResourceCapture(**config["target"])
    view = _ReadOnlySite(directory, request.site_id, Event())
    task = tasks.admit_collection_task(
        view, operation="AC_FIT_AP_RESOURCES", session_id=None, source_id=request.source_id,
        generation_id=request.generation_id, device_id=request.ac_id, address_id=request.address_id, role=request.role,
    )
    tasks.transition_collection_task(view, task, expected="ADMITTED", state="DISPATCH_CLAIMED")
    tasks.transition_collection_task(view, task, expected="DISPATCH_CLAIMED", state="RUNNING")
    folder = directory / "raw" / "ac_fit_ap_resources" / f"session-{task.session_id}"
    folder.mkdir(parents=True)

    class FixtureSession:
        host = request.approved_address

        def send_command_timing(self, command, **_options):
            return _OUTPUTS[command].replace("AP-01", config["ap_name"])

    def persist(payload, stamp):
        pair = (("1.raw", payload), ("1.receipt", _receipt(request, task.session_id, payload, stamp)))
        for name, data in pair:
            with (folder / name).open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
        result = capture.capture_native_ac_fit_ap_resources(
            request, session=FixtureSession(), budget=ResourceBudget(), sample=lambda: ResourceSample(1 << 40),
            stop=Event(), persist_raw=persist,
        )
        receipt_sha256 = sha256((folder / "1.receipt").read_bytes()).hexdigest()
        if config["commit"]:
            assert commit_terminal_fit_ap_resource_snapshot(
                view, task, observed_at_ns=result.observed_at_ns, evidence=result.raw_sha256,
                resources=list(result.resources), raw_receipt_sha256=receipt_sha256,
                raw_file_id="1" * 32, receipt_file_id="2" * 32,
            ) == 1
        print(json.dumps({"task_id": task.task_id, "session_id": task.session_id,
                          "raw_sha256": result.raw_sha256, "receipt_sha256": receipt_sha256}), flush=True)
        os._exit(79)


def test_ac_resource_abrupt_exit_preserves_last_commit_and_unindexed_raw(tmp_path):
    root = (tmp_path / "isolated-ac-resource").resolve()
    root.mkdir()
    validate_data_root(root, mode=RuntimeMode.TEST)
    site = initialize_integer_site(root, 12)
    ac = site.register_device("Fixture AC", kind="ac")
    address = site.register_management_address(ac, "PRIMARY", "192.0.2.13")
    source = site.register_source("local fixture")
    generation = site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source, generation, 1), ac)
    target = dict(site_id=site.site_id, source_id=source, generation_id=generation,
                  ac_id=ac, address_id=address, role="PRIMARY", approved_address="192.0.2.13")
    repository = Path(__file__).resolve().parents[1]
    env = os.environ | {"PYTHONPATH": os.pathsep.join((str(repository / "src"), str(repository / "tests")))}

    def abrupt_collect(ap_name, *, commit):
        process = subprocess.run(
            [sys.executable, "-c", "import json,sys; from test_v2_ac_resource_process_exit import _collector_child; "
             "_collector_child(json.load(sys.stdin))"],
            input=json.dumps(dict(directory=str(site.directory), target=target, ap_name=ap_name, commit=commit)),
            cwd=repository, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
        )
        assert process.returncode == 79, process.stderr
        return json.loads(process.stdout.strip().splitlines()[-1])

    observed = abrupt_collect("AP-01", commit=True)
    first_view = _ReadOnlySite(site.directory, site.site_id, Event())
    original = read_fit_ap_resource_current(first_view, ac_id=ac, address_id=address)
    assert original["items"][0]["ap_name"] == "AP-01"
    first_view.closed.set()

    interrupted = abrupt_collect("AP-02", commit=False)
    assert interrupted["receipt_sha256"] != observed["receipt_sha256"]
    restarted = _ReadOnlySite(site.directory, site.site_id, Event())
    assert read_fit_ap_resource_current(restarted, ac_id=ac, address_id=address) == original
    complete = tasks.read_collection_task(restarted, observed["task_id"])
    assert (complete.state, complete.outcome, complete.fact_count) == ("COMPLETED", "OBSERVED", 1)
    item, payload, receipt = tasks.read_collection_raw_evidence(restarted, observed["task_id"])
    assert sha256(payload).hexdigest() == observed["raw_sha256"]
    assert item.raw_receipt_sha256 == sha256(receipt).hexdigest() == observed["receipt_sha256"]
    pending = tasks.read_collection_task(restarted, interrupted["task_id"])
    assert (pending.state, pending.outcome, pending.completed_at_ns) == ("RUNNING", None, None)
    assert tasks.read_collection_history_task(restarted, pending.task_id) is None
    with pytest.raises(LookupError, match="was not indexed"):
        tasks.read_collection_raw_evidence(restarted, pending.task_id)
    with closing(restarted._open("history")) as db:
        assert db.execute("SELECT task_id FROM fit_ap_resource_facts").fetchall() == [(complete.task_id,)]
    orphan = site.directory / "raw" / "ac_fit_ap_resources" / f"session-{pending.session_id}"
    assert sha256((orphan / "1.raw").read_bytes()).hexdigest() == interrupted["raw_sha256"]
    assert sha256((orphan / "1.receipt").read_bytes()).hexdigest() == interrupted["receipt_sha256"]
