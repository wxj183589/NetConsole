from contextlib import closing, contextmanager
from hashlib import sha256
import json
from types import SimpleNamespace
import sqlite3
from threading import Event

from fastapi.testclient import TestClient
import pytest

from netconsole.backend import v2_persistent_catalog as backend
from netconsole.backend import v2_product_tasks_history as tasks_history
from netconsole.backend.v2_product_tasks_history import _NO_STORE
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, confirm_collection_drain, finish_collection_task, transition_collection_task,
)
pytest_plugins = ("test_v2_persistent_collection_tasks",)


def _open_closed_app(view, monkeypatch):
    @contextmanager
    def held(_enrollment):
        yield view

    monkeypatch.setattr(backend, "open_pinned_catalog_scope", held)
    enrollment = backend.TrustedV2CatalogEnrollment(view.directory.parent, view.site_id, "b" * 64)
    token = "synthetic-desktop-session-tasks-exact-12345"
    launch = "a" * 32
    return backend.open_v2_persistent_catalog(
        enrollment, session_token=token, launch_id=launch, prior_launch_close_proof_missing=True,
    ), token, launch


def test_exact_tasks_summary_is_tasks_only_and_strict(collection_raw_pair, monkeypatch):
    view, admission, _raw, _receipt = collection_raw_pair
    tasks_only = _ReadOnlySite(view.directory, view.site_id, Event(), domains=("tasks",))
    app, token, launch = _open_closed_app(tasks_only, monkeypatch)
    endpoint = f"/api/v2/integer/tasks/{admission.task_id}"
    scope = {"site_id": str(view.site_id), "requested_launch_id": launch}
    headers = {"x-netconsole-session": token}

    with app as opened, TestClient(opened) as client:
        response = client.get(endpoint, params=scope, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == _NO_STORE["Cache-Control"]
        body = response.json()
        assert body["site_id"] == view.site_id
        assert body["launch_id"] == launch
        assert body["task"] == {
            "task_id": admission.task_id,
            "session_id": admission.session_id,
            "operation": "SWITCH_LLDP",
            "state": "COMPLETED",
            "outcome": "OBSERVED",
            "fact_count": 1,
            "completed_at_ns": 21,
        }
        assert "raw_receipt_sha256" not in body["task"]

        duplicate = client.get(endpoint, params=[("site_id", str(view.site_id)),
                                                   ("site_id", str(view.site_id)),
                                                   ("requested_launch_id", launch)], headers=headers)
        assert duplicate.status_code == 400
        unknown = client.get(endpoint, params=scope | {"operation": "CONFIG_SNAPSHOT"}, headers=headers)
        assert unknown.status_code == 400
        missing = client.get(endpoint, params={"site_id": str(view.site_id)}, headers=headers)
        assert missing.status_code == 400
        noncanonical = client.get(f"/api/v2/integer/tasks/0{admission.task_id}", params=scope, headers=headers)
        assert noncanonical.status_code == 400
        overflow = client.get("/api/v2/integer/tasks/9223372036854775808", params=scope, headers=headers)
        assert overflow.status_code == 400
        highest = client.get("/api/v2/integer/tasks/9223372036854775807", params=scope, headers=headers)
        assert highest.status_code == 404
        absent = client.get(f"/api/v2/integer/tasks/{admission.task_id + 1}", params=scope, headers=headers)
        assert absent.status_code == 404
        wrong_scope = client.get(endpoint, params={"site_id": str(view.site_id + 1), "requested_launch_id": launch}, headers=headers)
        assert wrong_scope.status_code == 409
        unauthenticated = client.get(endpoint, params=scope)
        assert unauthenticated.status_code == 401


def test_exact_tasks_summary_prefers_lease_loss_over_missing_task(collection_raw_pair, monkeypatch):
    view, admission, _raw, _receipt = collection_raw_pair
    app, token, launch = _open_closed_app(view, monkeypatch)
    endpoint = f"/api/v2/integer/tasks/{admission.task_id + 1}"
    scope = {"site_id": str(view.site_id), "requested_launch_id": launch}
    headers = {"x-netconsole-session": token}
    read_task = tasks_history.read_collection_task_summary

    def lose_lease_after_read(owned, task_id):
        assert owned is view and task_id == admission.task_id + 1
        status = read_task(owned, task_id)
        assert status is None
        owned.closed.set()
        return status

    monkeypatch.setattr(tasks_history, "read_collection_task_summary", lose_lease_after_read)
    with app as opened, TestClient(opened) as client:
        response = client.get(endpoint, params=scope, headers=headers)
    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"


def test_tasks_history_page_preserves_source_generation_identity(collection_raw_pair, monkeypatch):
    view, admission, _raw, receipt = collection_raw_pair
    app, token, launch = _open_closed_app(view, monkeypatch)
    with app as opened, TestClient(opened) as client:
        response = client.get(
            "/api/v2/integer/tasks/history",
            params={"site_id": str(view.site_id), "requested_launch_id": launch,
                    "operation": admission.operation},
            headers={"x-netconsole-session": token},
        )
    assert response.status_code == 200, response.text
    item = next(row for row in response.json()["items"] if row["task_id"] == admission.task_id)
    assert item["source_id"] == admission.source_id
    assert item["generation_id"] == admission.generation_id
    assert item["raw_receipt_sha256"] == sha256(receipt.read_bytes()).hexdigest()


def test_closed_tasks_history_raw_replays_exact_committed_observation(collection_raw_pair, monkeypatch):
    view, admission, raw, receipt = collection_raw_pair
    app, token, launch = _open_closed_app(view, monkeypatch)
    endpoint = f"/api/v2/integer/tasks/history/{admission.task_id}/raw"
    scope = {"site_id": str(view.site_id), "requested_launch_id": launch,
             "session_id": str(admission.session_id), "receipt_sha256": sha256(receipt.read_bytes()).hexdigest()}
    headers = {"x-netconsole-session": token}
    with app as opened, TestClient(opened) as client:
        response = client.get(endpoint, params=scope, headers=headers)
        assert response.status_code == 200, response.text
        assert response.content == raw.read_bytes()
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-netconsole-raw-receipt-sha256"] == scope["receipt_sha256"]
        assert response.headers["x-netconsole-raw-payload-sha256"] == sha256(raw.read_bytes()).hexdigest()
        assert client.get(endpoint, params=scope | {"session_id": str(admission.session_id + 1)}, headers=headers).status_code == 409
        assert client.get(endpoint, params=scope | {"receipt_sha256": sha256(raw.read_bytes()).hexdigest()}, headers=headers).status_code == 409
        assert client.get(endpoint, params=scope).status_code == 401
    assert sha256(receipt.read_bytes()).hexdigest() == scope["receipt_sha256"]


def test_closed_history_raw_requires_original_ac_close_confirmation(collection_site, monkeypatch):
    view = _ReadOnlySite(collection_site.directory, 1, Event())
    admission = admit_collection_task(
        view, operation="AC_FIT_AP_RESOURCES", session_id=9001, source_id=2, generation_id=3,
        device_id=4, address_id=5, role="BACKUP", admitted_at_ns=20,
    )
    transition_collection_task(view, admission, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, admission, expected="DISPATCH_CLAIMED", state="RUNNING")
    locator = "ac_fit_ap_resources/session-9001/1.raw"
    raw = view.directory / "raw" / locator
    raw.parent.mkdir(parents=True)
    payload = b"synthetic AC resource evidence"
    receipt = json.dumps({
        "schema": 1, "kind": "ac-fit-ap-resources", "raw_sha256": sha256(payload).hexdigest(),
        "session_id": 9001, "observed_at_ns": 21, "size": len(payload),
        "capture": {"site_id": 1, "source_id": 2, "generation_id": 3, "ac_id": 4,
                    "address_id": 5, "role": "BACKUP"},
    }).encode()
    digest = sha256(receipt).hexdigest()
    raw.write_bytes(payload)
    raw.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(
        view, admission, outcome="DRAIN_UNCONFIRMED", observed_at_ns=21, error_code="HOST_CLOSE_UNCONFIRMED",
        raw_receipt_sha256=digest, raw_file_id="b" * 32, receipt_file_id="c" * 32, raw_locator=locator,
    )
    app, token, launch = _open_closed_app(view, monkeypatch)
    scope = {"site_id": str(view.site_id), "requested_launch_id": launch}
    exact = scope | {"session_id": str(admission.session_id), "receipt_sha256": digest}
    headers = {"x-netconsole-session": token}
    tasks = "/api/v2/integer/tasks/history"
    task_raw = f"{tasks}/{admission.task_id}/raw"
    collection_raw = f"/api/v2/integer/collection-history/{admission.task_id}/raw"

    with app as opened, TestClient(opened) as client:
        assert client.get(task_raw, params=exact, headers=headers).status_code == 409
        assert client.get(collection_raw, params=scope, headers=headers).status_code == 403
        confirm_collection_drain(view, admission, confirmed_at_ns=22)
        response = client.get(tasks, params=scope, headers=headers)
        assert response.status_code == 200, response.text
        row, = response.json()["items"]
        assert row["raw_receipt_sha256"] == digest
        for path, params in ((task_raw, exact), (collection_raw, scope)):
            response = client.get(path, params=params, headers=headers)
            assert response.status_code == 200, response.text
            assert response.content == payload

        with closing(sqlite3.connect(view.directory / "tasks.sqlite3")) as db, db:
            db.execute("UPDATE collection_admissions SET error_code='HOST_CLOSE_UNCONFIRMED' WHERE task_id=?",
                       (admission.task_id,))
        response = client.get(tasks, params=scope, headers=headers)
        assert response.status_code == 200, response.text
        row, = response.json()["items"]
        assert row["raw_receipt_sha256"] is None
        assert client.get(task_raw, params=exact, headers=headers).status_code == 409
        assert client.get(collection_raw, params=scope, headers=headers).status_code == 403


@pytest.mark.parametrize("damage", ["missing", "owner", "source", "generation"])
def test_exact_tasks_summary_rejects_session_mismatch_without_writing(collection_raw_pair, monkeypatch, damage):
    view, admission, raw, receipt = collection_raw_pair
    tasks = view.directory / "tasks.sqlite3"
    with closing(sqlite3.connect(tasks)) as db, db:
        if damage == "missing":
            db.execute("DELETE FROM sessions WHERE session_id=?", (admission.session_id,))
        elif damage == "owner":
            other = db.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid
            db.execute("UPDATE sessions SET task_id=? WHERE session_id=?", (other, admission.session_id))
        elif damage == "source":
            db.execute("UPDATE sessions SET source_id=source_id+1 WHERE session_id=?", (admission.session_id,))
        else:
            db.execute("UPDATE sessions SET generation_id=generation_id+1 WHERE session_id=?", (admission.session_id,))

    paths = tuple(view.directory / f"{domain}.sqlite3" for domain in ("static", "dynamic", "tasks", "history"))
    paths += (raw, receipt)
    before = tuple(path.read_bytes() for path in paths)
    app, token, launch = _open_closed_app(view, monkeypatch)
    scope = {"site_id": str(view.site_id), "requested_launch_id": launch}
    headers = {"x-netconsole-session": token}
    with app as opened, TestClient(opened) as client:
        summary = client.get(f"/api/v2/integer/tasks/{admission.task_id}", params=scope, headers=headers)
        assert summary.status_code == 409
        assert summary.headers["cache-control"] == "no-store"
        raw_response = client.get(
            f"/api/v2/integer/collection-history/{admission.task_id}/raw", params=scope, headers=headers,
        )
        assert raw_response.status_code == 403
    assert tuple(path.read_bytes() for path in paths) == before


def test_exact_tasks_summary_rejects_non_tasks_lease(collection_raw_pair, monkeypatch):
    view, admission, _raw, _receipt = collection_raw_pair

    @contextmanager
    def held(_enrollment):
        yield _ReadOnlySite(view.directory, view.site_id, Event(), domains=("static",))

    monkeypatch.setattr(backend, "open_pinned_catalog_scope", held)
    enrollment = backend.TrustedV2CatalogEnrollment(view.directory.parent, view.site_id, "b" * 64)
    token = "synthetic-desktop-session-tasks-exact-12345"
    launch = "a" * 32
    with backend.open_v2_persistent_catalog(
        enrollment, session_token=token, launch_id=launch, prior_launch_close_proof_missing=True,
    ) as app, TestClient(app) as client:
        response = client.get(
            f"/api/v2/integer/tasks/{admission.task_id}",
            params={"site_id": str(view.site_id), "requested_launch_id": launch},
            headers={"x-netconsole-session": token},
        )
        assert response.status_code == 409


@pytest.mark.parametrize("damage", ["state", "outcome", "receipt_identity"])
def test_exact_tasks_summary_rejects_conflicting_persisted_status(collection_raw_pair, monkeypatch, damage):
    view, admission, raw, receipt = collection_raw_pair
    tasks = view.directory / "tasks.sqlite3"
    with closing(sqlite3.connect(tasks)) as db, db:
        if damage == "state":
            db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=?", (admission.task_id,))
        elif damage == "outcome":
            db.execute("UPDATE collection_admissions SET outcome='FAILED' WHERE task_id=?", (admission.task_id,))
        else:
            db.execute(
                "UPDATE collection_admissions SET receipt_file_id=raw_file_id WHERE task_id=?",
                (admission.task_id,),
            )

    paths = tuple(view.directory / f"{domain}.sqlite3" for domain in ("static", "dynamic", "tasks", "history"))
    paths += (raw, receipt)
    before = tuple(path.read_bytes() for path in paths)
    tasks_only = _ReadOnlySite(view.directory, view.site_id, Event(), domains=("tasks",))
    app, token, launch = _open_closed_app(tasks_only, monkeypatch)
    with app as opened, TestClient(opened) as client:
        response = client.get(
            f"/api/v2/integer/tasks/{admission.task_id}",
            params={"site_id": str(view.site_id), "requested_launch_id": launch},
            headers={"x-netconsole-session": token},
        )
    assert response.status_code == 409, response.text
    assert response.headers["cache-control"] == "no-store"
    assert tuple(path.read_bytes() for path in paths) == before


@pytest.mark.parametrize("wrong_identity", [False, True])
def test_exact_task_raw_route_rechecks_native_file_identities(collection_raw_pair, monkeypatch, wrong_identity):
    from contextlib import ExitStack
    from fastapi import FastAPI

    view, admission, raw, receipt = collection_raw_pair
    token, launch = "synthetic-desktop-session-task-raw-identity-12345", "a" * 32

    class RootApi:
        @staticmethod
        def snapshot_length(path, limit):
            length = path.stat().st_size
            if length > limit:
                raise ValueError("pinned task Raw exceeds its byte limit")
            return length

        @staticmethod
        def read_snapshot(path, length):
            with path.open("rb") as stream:
                data = stream.read(length)
            if len(data) != length:
                raise ValueError("pinned task Raw changed during read")
            return data

    root = SimpleNamespace(api=RootApi())

    @contextmanager
    def hold_site():
        with ExitStack() as held:
            yield view, root, held

    runtime = SimpleNamespace(hold_site=hold_site)

    def pin_raw_object(_root, path, _held, *, directory=False, write=False):
        if directory:
            return path, "d" * 32
        if path == raw:
            identity = "f" * 32 if wrong_identity else "b" * 32
        elif path == receipt:
            identity = "c" * 32
        else:
            raise AssertionError(f"unexpected pinned path {path}")
        return path, identity

    monkeypatch.setattr(tasks_history, "_pin_raw_object", pin_raw_object)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate_test_session(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    tasks_history.install_persisted_task_history(app, view, launch, runtime)
    endpoint = f"/api/v2/integer/tasks/history/{admission.task_id}/raw"
    params = {
        "site_id": str(view.site_id),
        "requested_launch_id": launch,
        "session_id": str(admission.session_id),
        "receipt_sha256": sha256(receipt.read_bytes()).hexdigest(),
    }
    with TestClient(app) as client:
        response = client.get(endpoint, params=params, headers={"x-netconsole-session": token})

    assert response.status_code == (409 if wrong_identity else 200), response.text
    if not wrong_identity:
        assert response.content == raw.read_bytes()
