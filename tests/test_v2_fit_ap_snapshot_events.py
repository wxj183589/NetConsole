from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import project_fit_ap_snapshot_events


def _snapshot(task, resources, *, source=4, generation=3, ac=11, address=12):
    return {
        "task_id": task, "session_id": task + 100, "ac_id": ac, "address_id": address,
        "source_id": source, "generation_id": generation, "observed_at_ns": task * 1_000,
        "evidence": f"{task:064x}", "raw_receipt_sha256": f"{task + 1:064x}",
        "resources": resources,
    }


def _ap(apid, state, mac="001122334455", name="ap-one"):
    return {"apid": apid, "state_raw": state, "ap_mac": mac, "ap_name": name}


def test_projects_reported_state_change_with_both_raw_receipts_bound():
    result = project_fit_ap_snapshot_events([
        _snapshot(1, [_ap(7, "R/M")]),
        _snapshot(2, [_ap("7", "Idle")]),
    ])

    assert result["unresolved"] == []
    assert len(result["events"]) == 1
    event = result["events"][0]
    assert (event["event_kind"], event["previous_state"], event["state"]) == ("AP_OFFLINE", "online", "offline")
    assert event["previous_raw_sha256"] == f"{1:064x}"
    assert event["raw_receipt_sha256"] == f"{3:064x}"


def test_missing_ap_in_later_complete_snapshot_does_not_create_offline_event():
    result = project_fit_ap_snapshot_events([
        _snapshot(1, [_ap(7, "R/M")]),
        _snapshot(2, []),
    ])

    assert result["events"] == []
    assert result["unresolved"] == []


def test_missing_or_duplicate_apid_is_unresolved_and_never_guessed_by_name_or_mac():
    result = project_fit_ap_snapshot_events([
        _snapshot(1, [_ap(None, "R/M")]),
        _snapshot(2, [_ap(7, "R/M", name="ap-one"), _ap(7, "Idle", name="ap-two")]),
    ])

    assert result["events"] == []
    assert {item["reason"] for item in result["unresolved"]} == {
        "APID_MISSING_OR_INVALID", "APID_DUPLICATE_IN_SNAPSHOT",
    }


def test_ap_mac_conflict_with_same_apid_withholds_state_transition():
    result = project_fit_ap_snapshot_events([
        _snapshot(1, [_ap(7, "R/M", mac="001122334455")]),
        _snapshot(2, [_ap(7, "Idle", mac="001122334466")]),
    ])

    assert result["events"] == []
    assert result["unresolved"] == [{
        "task_id": 2, "apid": 7, "reason": "AP_MAC_CONFLICT",
    }]


def test_source_generation_change_does_not_create_transition():
    result = project_fit_ap_snapshot_events([
        _snapshot(1, [_ap(7, "R/M")]),
        _snapshot(2, [_ap(7, "Idle")], generation=4),
    ])

    assert result["events"] == []
    assert result["unresolved"] == [{
        "task_id": 2, "reason": "SOURCE_GENERATION_OR_TARGET_CHANGED",
    }]


def test_snapshot_without_raw_digest_or_receipt_is_rejected():
    incomplete = _snapshot(1, [_ap(7, "R/M")])
    incomplete["raw_receipt_sha256"] = None

    try:
        project_fit_ap_snapshot_events([incomplete])
    except ValueError as error:
        assert "Raw-bound Facts" in str(error)
    else:
        raise AssertionError("snapshot without exact Raw receipt must be rejected")
