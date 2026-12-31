"""E213 consumer seam; typed writer/Product installation remains a separate gate."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

from openpyxl import load_workbook
import pytest

from netconsole.backend import v2_fit_ap_observation_history as history


@pytest.fixture
def original(monkeypatch):
    payload, receipt = b"original bounded AC command envelope", b"original sealed receipt"
    digest = sha256(receipt).hexdigest()
    item = SimpleNamespace(site_id=8, task_id=11, session_id=12, operation="AC_FIT_AP_RESOURCES",
                           device_id=1, address_id=9, role="PRIMARY", outcome="OBSERVED",
                           raw_receipt_sha256=digest,
                           source_id=31, generation_id=41, observed_at_ns=1234567890,
                           raw_locator="ac_fit_ap_resources/session-12/1.raw")
    site = SimpleNamespace(site_id=8, active=lambda: True, current_ac_id=99)
    subjects = [SimpleNamespace(entity_kind="FIT_AP", fit_ap_id=1, ac_id=1,
                                observation_kind="RESOURCE", observation_ordinal=index) for index in (1, 3)]
    subjects.append(SimpleNamespace(entity_kind="FIT_AP", fit_ap_id=2, ac_id=1,
                                    observation_kind="RESOURCE", observation_ordinal=2))
    for subject in subjects:
        subject.task_id, subject.session_id, subject.raw_receipt_sha256 = 11, 12, digest
    resources = {("RESOURCE", index): {"task_id": 11, "session_id": 12, "raw_receipt_sha256": digest,
                                       "observation_kind": "RESOURCE", "observation_ordinal": index,
                                       "resource": {"ap_name": f"AP-{index}", "ap_ip": f"192.0.2.{index}",
                                                    "serial_number": f"SN-{index}"}} for index in (1, 2, 3)}
    calls = []

    def read(_site, task, session, selected_digest):
        assert (task, session, selected_digest) == (11, 12, digest)
        calls.append((task, session, selected_digest))
        return item, payload, receipt

    monkeypatch.setattr(history, "read_exact_persisted_task_raw_evidence", read)
    verified = []
    monkeypatch.setattr(history, "verify_ac_resource_readback", lambda *args: verified.append(args))
    selection = dict(ac_id=1, fit_ap_id=1, task_id=11, session_id=12, receipt_sha256=digest,
                     subject_reader=lambda *args, **kwargs: tuple(subjects),
                     observation_reader=lambda original_item, original_payload: deepcopy(resources))
    return site, selection, subjects, resources, item, payload, receipt, calls, verified


def test_original_assignment_and_typed_same_number_survive_current_reassignment(original):
    site, selection, _, _, _, payload, receipt, calls, verified = original
    before = payload, receipt
    first = history.read_task_ap_observations(site, **selection, limit=1)
    assert first["entity_kind"] == "FIT_AP" and first["fit_ap_id"] == first["ac_id"] == 1
    assert first["next_after_ordinal"] == 1
    site.current_ac_id = 100
    second = history.read_task_ap_observations(site, **selection, after_ordinal=1, limit=1)
    assert second["next_after_ordinal"] is None
    assert [row["observation_ordinal"] for row in first["items"] + second["items"]] == [1, 3]
    assert second["items"][0]["resource"]["ap_ip"] == "192.0.2.3"
    assert all(row["ac_id"] == 1 for row in second["items"])
    assert len(calls) == len(verified) == 2 and (payload, receipt) == before


@pytest.mark.parametrize("field,value", [("ac_id", 2), ("entity_kind", "DEVICE"), ("observation_ordinal", 9)])
def test_wrong_parent_type_or_unproven_raw_ordinal_rejected(original, field, value):
    site, selection, subjects, *_ = original
    setattr(subjects[0], field, value)
    with pytest.raises(ValueError):
        history.read_task_ap_observations(site, **selection)


def test_wrong_requested_ac_and_foreign_cursor_rejected(original):
    site, selection, *_ = original
    with pytest.raises(ValueError, match="original AC"):
        history.read_task_ap_observations(site, **(selection | {"ac_id": 2}))
    with pytest.raises(ValueError, match="cursor"):
        history.read_task_ap_observations(site, **selection, after_ordinal=2)


def test_page_export_use_identical_original_scope(original):
    site, selection, *_ = original
    page = history.read_task_ap_observations(site, **selection)
    output = history.export_task_ap_observations(site, **selection)
    book = load_workbook(BytesIO(output), read_only=True)
    sheet = book["AP原任务历史观察"]
    columns, *rows = sheet.values
    assert [row[columns.index("报告 AP IP")] for row in rows] == [row["resource"]["ap_ip"] for row in page["items"]]
    assert dict(book["导出说明"].values)["范围"] == "原 Task 核证 AP 观察；非 Current"
    assert dict(book["导出说明"].values)["原回执摘要"] == selection["receipt_sha256"]
    book.close()


def test_original_verifier_failure_never_exports_or_uses_current(original, monkeypatch):
    site, selection, *_ = original

    def rejected(*args):
        raise ValueError("original Raw differs")

    monkeypatch.setattr(history, "verify_ac_resource_readback", rejected)
    with pytest.raises(ValueError, match="Raw differs"):
        history.export_task_ap_observations(site, **selection)


@pytest.mark.parametrize("field,value", [("task_id", 13), ("session_id", 14), ("site_id", 9),
                                        ("raw_receipt_sha256", "b" * 64), ("outcome", "RAW_ONLY")])
def test_original_terminal_mismatch_fails_closed(original, field, value):
    site, selection, _, _, item, *_ = original
    setattr(item, field, value)
    with pytest.raises(ValueError, match="original AC"):
        history.read_task_ap_observations(site, **selection)


def test_duplicate_subject_and_unknown_ordinary_same_number_never_fallback(original):
    site, selection, subjects, *_ = original
    subjects.append(deepcopy(subjects[0]))
    with pytest.raises(ValueError, match="ordinal conflicts"):
        history.read_task_ap_observations(site, **selection)
    subjects.clear()
    page = history.read_task_ap_observations(site, **selection)
    assert page["items"] == [] and page["next_after_ordinal"] is None
    with pytest.raises(ValueError, match="no verified"):
        history.export_task_ap_observations(site, **selection)


def test_subject_limit_stops_at_max_plus_one(original):
    site, selection, subjects, *_ = original
    consumed = []

    def unbounded(*args, **kwargs):
        for _ in range(history.MAX_ROWS + 37):
            consumed.append(1)
            yield subjects[0]

    with pytest.raises(ValueError, match="count exceeds bound"):
        history.read_task_ap_observations(site, **(selection | {"subject_reader": unbounded}))
    assert len(consumed) == history.MAX_ROWS + 1


def test_export_freezes_101_rows_from_one_reader_invocation(original):
    site, selection, subjects, resources, *_ = original
    subjects[:] = [deepcopy(subjects[0]) for _ in range(101)]
    resources.clear()
    for ordinal, subject in enumerate(subjects, 1):
        subject.observation_ordinal = ordinal
        resources[("RESOURCE", ordinal)] = {"task_id": 11, "session_id": 12,
                                             "raw_receipt_sha256": selection["receipt_sha256"],
                                             "observation_kind": "RESOURCE", "observation_ordinal": ordinal,
                                             "resource": {"ap_name": f"original-{ordinal}"}}
    calls = []

    def changing(*args):
        calls.append(1)
        return {key: value | {"resource": {"ap_name": ("original" if len(calls) == 1 else "changed") + str(key[1])}}
                for key, value in resources.items()}

    output = history.export_task_ap_observations(site, **(selection | {"observation_reader": changing}))
    book = load_workbook(BytesIO(output), read_only=True)
    rows = list(book["AP原任务历史观察"].values)[1:]
    assert len(rows) == 101 and all(row[0].startswith("original") for row in rows)
    assert len(calls) == 1
    book.close()


@pytest.mark.parametrize("field,value", [("task_id", 999), ("session_id", 999),
                                        ("raw_receipt_sha256", "b" * 64)])
def test_subject_original_binding_cannot_be_overwritten_by_selection(original, field, value):
    site, selection, subjects, *_ = original
    setattr(subjects[0], field, value)
    with pytest.raises(ValueError, match="subject original"):
        history.read_task_ap_observations(site, **selection)


@pytest.mark.parametrize("field", ["task_id", "session_id", "raw_receipt_sha256"])
def test_missing_subject_proof_is_not_inferred(original, field):
    site, selection, subjects, *_ = original
    delattr(subjects[0], field)
    with pytest.raises(ValueError, match="subject original"):
        history.read_task_ap_observations(site, **selection)


@pytest.mark.parametrize("field,value", [("task_id", 999), ("session_id", 999),
                                        ("raw_receipt_sha256", "b" * 64),
                                        ("observation_kind", "OTHER"), ("observation_ordinal", 2)])
def test_original_observation_binding_mismatch_rejected(original, field, value):
    site, selection, _, resources, *_ = original
    resources[("RESOURCE", 1)][field] = value
    with pytest.raises(ValueError, match="observation original"):
        history.export_task_ap_observations(site, **selection)


def test_resource_items_limit_stops_before_materializing_full_input(original):
    site, selection, *_ = original
    consumed = []

    class Oversized:
        def items(self):
            for ordinal in range(history.MAX_ROWS + 37):
                consumed.append(ordinal)
                yield ("RESOURCE", ordinal + 1), {}

    with pytest.raises(ValueError, match="count exceeds bound"):
        history.read_task_ap_observations(
            site, **(selection | {"observation_reader": lambda *args: Oversized()}),
        )
    assert len(consumed) == history.MAX_ROWS + 1
