from contextlib import contextmanager
from threading import Event

from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as backend
from netconsole.backend.v2_product_tasks_history import _NO_STORE
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
pytest_plugins = ("test_v2_persistent_collection_tasks",)


def _open_closed_app(view, monkeypatch):
    @contextmanager
    def held(_enrollment):
        yield _ReadOnlySite(view.directory, view.site_id, Event())

    monkeypatch.setattr(backend, "open_pinned_catalog_scope", held)
    enrollment = backend.TrustedV2CatalogEnrollment(view.directory.parent, view.site_id, "b" * 64)
    token = "synthetic-desktop-session-tasks-exact-12345"
    launch = "a" * 32
    return backend.open_v2_persistent_catalog(
        enrollment, session_token=token, launch_id=launch, prior_launch_close_proof_missing=True,
    ), token, launch


def test_exact_tasks_summary_is_tasks_only_and_strict(collection_raw_pair, monkeypatch):
    view, admission, _raw, _receipt = collection_raw_pair
    app, token, launch = _open_closed_app(view, monkeypatch)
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
        absent = client.get(f"/api/v2/integer/tasks/{admission.task_id + 1}", params=scope, headers=headers)
        assert absent.status_code == 404
        wrong_scope = client.get(endpoint, params={"site_id": str(view.site_id + 1), "requested_launch_id": launch}, headers=headers)
        assert wrong_scope.status_code == 409
        unauthenticated = client.get(endpoint, params=scope)
        assert unauthenticated.status_code == 401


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
