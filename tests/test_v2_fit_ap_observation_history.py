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


def test_real_typed_history_page_and_export_after_reassignment(tmp_path):
    from contextlib import closing
    from dataclasses import asdict
    import json
    import sqlite3
    import subprocess
    import sys
    from threading import Event

    from netconsole.application.rail_transit.v2_fit_ap_observation_rows import original_inventory_rows
    from netconsole.core.v2_collection_targets import FitApObservationSubject
    from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, bind_collection_fit_ap_subject, finish_collection_task, transition_collection_task,
    )

    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO devices(device_id,name,kind) VALUES(1,'AC','ac'),(2,'other','ac')")
        db.execute("INSERT INTO management_addresses(address_id,device_id,role,address) VALUES(1,1,'PRIMARY','192.0.2.1')")
        db.execute("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES(1,1,'AP')")
    site = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    task = admit_collection_task(site, operation="AC_FIT_AP_RESOURCES", session_id=None,
                                source_id=1, generation_id=1, device_id=1, address_id=1, role="PRIMARY")
    subjects = [FitApObservationSubject(1, 1, "INVENTORY", ordinal) for ordinal in (1, 2)]
    for subject in subjects:
        bind_collection_fit_ap_subject(site, task, subject)
    transition_collection_task(site, task, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(site, task, expected="DISPATCH_CLAIMED", state="RUNNING")
    payload = json.dumps({"display wlan ap all": "AP-01 1 R/M WA SN-01\nAP-02 2 R/M WA SN-02"},
                         sort_keys=True, separators=(",", ":")).encode()
    metadata = {"kind": "ac-fit-ap-resources", "schema": 1, "task_id": task.task_id,
                "session_id": task.session_id, "observed_at_ns": 100, "size": len(payload),
                "raw_sha256": sha256(payload).hexdigest(), "capture": {"site_id": 1, "source_id": 1,
                "generation_id": 1, "ac_id": 1, "address_id": 1, "role": "PRIMARY"},
                "fit_ap_subjects": [asdict(subject) for subject in subjects],
                "observation_locations": [{"observation_kind": kind, "observation_ordinal": ordinal, **proof}
                                          for (kind, ordinal), proof in original_inventory_rows(payload).items()]}
    receipt = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode()
    digest = sha256(receipt).hexdigest()
    path = folder / "raw" / f"ac_fit_ap_resources/session-{task.session_id}/1.raw"
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(site, task, outcome="OBSERVED", fact_count=2, observed_at_ns=100,
                           raw_receipt_sha256=digest, raw_file_id="b" * 32, receipt_file_id="c" * 32,
                           raw_locator=str(path.relative_to(folder / "raw")).replace("\\", "/"))
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("UPDATE fit_ap_devices SET ac_id=2 WHERE fit_ap_id=1")
    selection = dict(ac_id=1, fit_ap_id=1, task_id=task.task_id, session_id=task.session_id, receipt_sha256=digest)
    original_stores = {name: (folder / f"{name}.sqlite3").read_bytes()
                       for name in ("static", "dynamic", "tasks", "history")}
    first = history.read_verified_task_ap_page(site, **selection, limit=1)
    second = history.read_verified_task_ap_page(site, **selection, after_ordinal=first["next_after_ordinal"], limit=1)
    assert [first["items"][0]["observation_ordinal"], second["items"][0]["observation_ordinal"]] == [1, 2]
    assert first["items"][0]["fit_ap_id"] == first["items"][0]["ac_id"] == 1
    with pytest.raises(ValueError):
        history.read_verified_task_ap_page(site, **(selection | {"ac_id": 2}))
    output = history.export_verified_task_ap_page(site, **selection, limit=1)
    book = load_workbook(BytesIO(output), read_only=True)
    values = list(book["AP原任务核证页"].values)
    assert len(values) == 2 and values[1][-1] == first["items"][0]["original_line"]
    book.close()
    from contextlib import contextmanager
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.desktop_session import DesktopSessionMiddleware

    token = "e213-isolated-session"
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)
    holds = []

    @contextmanager
    def hold_site():
        holds.append("enter")
        try:
            yield site, None, None
        finally:
            holds.append("exit")

    history.install_task_ap_history_read_routes(app, SimpleNamespace(hold_site=hold_site), site_id=1, launch_id="a" * 32)
    route = f"/api/v2/integer/catalog/acs/1/fit-aps/1/history/tasks/{task.task_id}"
    query = {"site_id": "1", "requested_launch_id": "a" * 32, "session_id": str(task.session_id),
             "receipt_sha256": digest, "limit": 1}
    headers = {"x-netconsole-session": token}
    with TestClient(app) as client:
        assert client.get(route, params=query).status_code == 401
        assert client.get(route, params=query | {"site_id": "2"}, headers=headers).status_code == 409
        assert client.get(route, params=query | {"requested_launch_id": "b" * 32}, headers=headers).status_code == 409
        response = client.get(route, params=query, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        page_row = response.json()["items"][0]
        exported = client.get(route + "/export", params=query, headers=headers)
        assert exported.status_code == 200, exported.text
        exported_book = load_workbook(BytesIO(exported.content), read_only=True)
        exported_rows = list(exported_book["AP原任务核证页"].values)
        assert len(exported_rows) == 2 and exported_rows[1][-1] == page_row["original_line"]
        exported_book.close()
        assert client.get(route.replace("acs/1/", "acs/2/"), params=query, headers=headers).status_code == 409
        assert client.get(route, params=query | {"address_id": "1"}, headers=headers).status_code == 400
        site.closed.set()
        assert client.get(route, params=query, headers=headers).status_code == 409
        assert client.get(route + "/export", params=query, headers=headers).status_code == 409
        site.closed.clear()
    assert holds == [value for _ in range(len(holds) // 2) for value in ("enter", "exit")]
    child = subprocess.run(
        [sys.executable, "-B", "-c", "\n".join([
            "import json, sys",
            "from pathlib import Path",
            "from threading import Event",
            "from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite",
            "from netconsole.backend.v2_fit_ap_observation_history import read_verified_task_ap_page",
            "site = _ReadOnlySite(Path(sys.argv[1]), 1, Event(), site_schema=4)",
            "page = read_verified_task_ap_page(site, **json.loads(sys.argv[2]))",
            "assert [row['observation_ordinal'] for row in page['items']] == [1, 2]",
            "assert all(row['ac_id'] == row['fit_ap_id'] == 1 for row in page['items'])",
        ]), str(folder), json.dumps(selection)], capture_output=True, text=True, timeout=30,
    )
    assert child.returncode == 0, child.stdout + child.stderr
    assert {name: (folder / f"{name}.sqlite3").read_bytes() for name in original_stores} == original_stores
    assert path.read_bytes() == payload and path.with_suffix(".receipt").read_bytes() == receipt
    path.write_bytes(payload.replace(b"SN-01", b"SN-99"))
    with pytest.raises((ValueError, PermissionError)):
        history.read_verified_task_ap_page(site, **selection)
    changed_payload = path.read_bytes()
    metadata["raw_sha256"] = sha256(changed_payload).hexdigest()
    changed_receipt = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode()
    path.with_suffix(".receipt").write_bytes(changed_receipt)
    with pytest.raises((ValueError, PermissionError)):
        history.read_verified_task_ap_page(
            site, **(selection | {"receipt_sha256": sha256(changed_receipt).hexdigest()}),
        )
