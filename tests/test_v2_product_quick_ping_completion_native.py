"""Protected Windows CONTROL from operator prep to exact completion witness, no DATA."""

from contextlib import ExitStack
import json
import os

import pytest
from test_v2_product_quick_ping_native_control import control, control_temp, _acl  # noqa: F401

from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import PublishedQuickPingCompletion
from netconsole.backend import v2_product_quick_ping_completion as witness
from netconsole.backend import v2_product_quick_ping_completion_stage as stage
from netconsole.backend import v2_product_quick_ping_prepare as prepare
from netconsole.backend.v2_product_quick_ping_approval import read_product_quick_ping_approval
from netconsole.storage.v2_catalog_operator_receipt import read_approved_catalog_receipt, read_fixed_catalog_selection
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

pytestmark = pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS CONTROL handles")


def test_native_completion_stage_and_actual_witness_writer(request):
    operator, prep_intent, settings, grant, calls = request.getfixturevalue("control")
    prep_intent.write_text(json.dumps(settings, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    admitted = prepare.prepare_fixed_product_quick_ping(operator, confirm=lambda _: True)
    original_grant = grant.read_bytes()
    profile = prep_intent.parent
    intent, output = profile / witness._INTENT_FILENAME, profile / witness._WITNESS_FILENAME
    for slot in (intent, output):
        slot.touch(exist_ok=False)
        _acl(slot)
    with pin_operator_private_windows_profile(profile) as pinned, ExitStack() as held:
        ids = []
        for slot in (intent, output):
            _, identity = pinned.api.open_checked(slot, held, directory=False, read_control=True, snapshot_reader=True)
            ids.append(bytes(identity.file_id).hex())
    launch = "a" * 32
    args = dict(launch_id=launch, intent_file_id=ids[0], witness_file_id=ids[1])

    with pytest.raises(PermissionError):
        stage.stage_product_quick_ping_completion(operator, **(args | {"witness_file_id": "b" * 32}),
                                                    confirm=lambda _: pytest.fail("wrong native ID"))
    with pytest.raises(PermissionError, match="explicit operator confirmation"):
        stage.stage_product_quick_ping_completion(operator, **args, confirm=lambda _: False)
    assert intent.read_bytes() == output.read_bytes() == b""
    stage.stage_product_quick_ping_completion(
        operator, **args, confirm=lambda approval: approval.start.approved_admission == admitted,
    )
    protected_intent = json.loads(intent.read_bytes())
    assert set(protected_intent) == witness._INTENT_FIELDS and protected_intent["prior_launch_id"] == launch
    assert output.read_bytes() == b""
    with pytest.raises((ValueError, PermissionError), match="occupied|read limit"):
        stage.stage_product_quick_ping_completion(operator, **args, confirm=lambda _: pytest.fail("reused intent"))

    selection = read_fixed_catalog_selection(operator)
    receipt = read_approved_catalog_receipt(selection.location, expected_site_id=admitted.site_id, expected_site_schema=3)
    approval, live = read_product_quick_ping_approval(selection, receipt, launch)
    synthetic = PublishedQuickPingCompletion(admitted, launch, "c" * 64, 3)
    assert witness.persist_product_quick_ping_completion(
        selection, receipt, approval, synthetic, static_file_id=live.approved_static_file_id,
    )
    saved = json.loads(output.read_bytes())
    assert saved["kind"] == witness._WITNESS_KIND and saved["expected_facts_sha256"] == synthetic.facts_sha256
    assert grant.read_bytes() == original_grant and calls == ["admission", "allocation"]
    assert not (profile / "product-quick-ping-history-approval.json").exists()
    assert not receipt.root.exists()
