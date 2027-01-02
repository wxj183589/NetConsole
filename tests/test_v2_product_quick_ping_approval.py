"""Protected pre-admitted product Quick Ping; fake native handles, no probes."""

from contextlib import contextmanager
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import PublishedQuickPingCompletion
from netconsole.backend import electron_integer_quick_ping as desktop
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_child as child
from netconsole.backend import v2_persistent_product_child as product
from netconsole.backend import v2_persistent_quick_ping_history as history
from netconsole.backend import v2_product_quick_ping_history_approve as issuer
from netconsole.backend import v2_product_host_approval as owner
from netconsole.backend import v2_product_quick_ping_approval as product_approval
from netconsole.backend import v2_product_quick_ping_completion as witness
from netconsole.backend.v2_product_quick_ping_approval import (
    read_product_prior_quick_ping_history, read_product_quick_ping_approval,
)
from netconsole.repositories.v2_persistent_quick_ping_facts import PublishedQuickPingFact
from netconsole.storage import v2_host_operator_approval as storage
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation,
)


_SITE = 9007199254740993
_LAUNCH = "b" * 32
_VOLUME = "0" * 15 + "1"


@pytest.fixture()
def enrolled(monkeypatch):
    operator = Path.cwd() / "NetConsole-V2-Operator"
    location = TrustedCatalogReceiptLocation(operator / "catalog-control", _VOLUME, "c" * 32)
    selection = ApprovedCatalogSelection(location, _SITE)
    receipt = ApprovedCatalogReceipt(
        Path.cwd() / "synthetic-data", _VOLUME, "d" * 32, _SITE, 3, "e" * 64, "f" * 64,
    )
    fields = dict(
        kind="netconsole-v2-product-quick-ping-approval", schema=1, site_id=str(_SITE),
        root_volume_id=_VOLUME, root_file_id=receipt.root_file_id,
        ready_marker_sha256=receipt.ready_marker_sha256,
        static_file_id="1" * 32, guard_file_id="2" * 32, tasks_file_id="3" * 32,
        history_file_id="4" * 32, raw_directory_id="5" * 32,
        admission_id=10, source_id=11, generation_id=12, device_id=13,
        address_id=14, role="PRIMARY", approved_address="192.0.2.1", task_id=15, session_id=16,
        slots=[[f"{number:032x}", f"{number + 1:032x}"] for number in range(20, 28, 2)],
    )
    captured = SimpleNamespace(disabled=False, paths=[])

    def raw():
        return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def open_checked(path, _held, **kwargs):
        captured.paths.append(path)
        if path.name in {"product-quick-ping-history-approval.json", "product-syslog-approval.json",
                         "product-syslog-history-approval.json", "product-native-launch-intent.json",
                         "product-heartbeat-native-run-approval.json", "product-heartbeat-history-approval.json", "product-history-index-approval.json"}:
            raise FileNotFoundError(path)
        assert path == location.directory / "product-quick-ping-approval.json"
        assert kwargs == dict(directory=False, read_control=True, snapshot_reader=True)
        if captured.disabled:
            raise FileNotFoundError
        return object(), SimpleNamespace(volume=1)

    @contextmanager
    def pinned(path):
        assert path == location.directory
        yield SimpleNamespace(
            volume_id=_VOLUME, file_id=location.file_id,
            api=SimpleNamespace(
                open_checked=open_checked,
                read_snapshot=lambda _handle, length: raw()[:length],
                snapshot_length=lambda _handle, limit: min(len(raw()), limit + 1),
            ),
            acl=SimpleNamespace(check=lambda _handle, protected: None),
        )

    monkeypatch.setattr(storage, "_protected_profile", pinned)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _path: selection)
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_a, **_kw: receipt)
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    return SimpleNamespace(selection=selection, receipt=receipt, fields=fields, native=captured, operator=operator)


def test_product_reconstructs_exact_existing_quick_ping_owner_and_live_static_lease(enrolled):
    f = enrolled
    approval, live_catalog = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)
    assert approval.launch_id == _LAUNCH
    before = approval.start.approved_admission
    assert (before.site_id, before.admission_id, before.task_id, before.session_id) == (_SITE, 10, 15, 16)
    request = approval.start.scope.approved_request
    assert (request.source_id, request.generation_id, request.device_id, request.address_id, request.role) == (
        11, 12, 13, 14, "PRIMARY",
    )
    assert approval.start.approved_address == "192.0.2.1"
    assert (approval.start.scope.tasks_file_id, approval.history_file_id) == (f.fields["tasks_file_id"],
                                                                            f.fields["history_file_id"])
    assert [slot.sequence for slot in approval.slots] == [1, 2, 3, 4]
    assert live_catalog.catalog == approval.start.scope.reservation.enrollment
    assert live_catalog.approved_static_file_id == f.fields["static_file_id"]


@pytest.mark.parametrize("field,value", [
    ("target", "renderer"), ("task_id", "15"), ("session_id", True), ("site_id", 12),
    ("root_file_id", "0" * 32), ("ready_marker_sha256", "0" * 64), ("role", "UNKNOWN"),
    ("approved_address", "224.0.0.1"), ("approved_address", "localhost"),
    ("static_file_id", "2" * 32), ("history_file_id", "3" * 32), ("raw_directory_id", "4" * 32),
    ("slots", []), ("slots", [["a" * 32, "b" * 32]] * 4),
])
def test_untrusted_or_aliased_grant_never_admits_quick_ping_or_live_catalog(enrolled, field, value):
    f = enrolled
    f.fields[field] = value
    assert owner.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, _LAUNCH) == (None, None)


@pytest.mark.parametrize("available", [True, False])
def test_actual_product_child_passes_only_protected_grant_to_catalog_owner(enrolled, monkeypatch, available):
    f = enrolled
    f.native.disabled = not available
    created = []

    @contextmanager
    def stop_before_socket(enrollment, **kwargs):
        created.append((enrollment, kwargs))
        raise RuntimeError("synthetic owner never listens")
        yield  # pragma: no cover

    monkeypatch.setattr(product, "serve_from_parent", lambda control, output, **kwargs:
                        child.serve_from_parent(control, output, app_owner=stop_before_socket, **kwargs))
    wire = {
        "schema": 1, "profile": "persistent-readonly", "operator_directory": str(f.operator),
        "session_token": "synthetic-only", "launch_id": _LAUNCH,
    }
    output = StringIO()
    assert product.serve_product_from_parent(StringIO(json.dumps(wire) + "\n"), output) == 1
    assert output.getvalue() == '{"event":"startup-blocked"}\n'
    [(catalog_enrollment, kwargs)] = created
    if available:
        assert kwargs["live_static_enrollment"].catalog == catalog_enrollment
        monkeypatch.setattr(owner, "IntegerQuickPingDesktopApplication", lambda approval, **_: approval)
        factory = kwargs["quick_ping_application_factory"]
        assert factory().launch_id == _LAUNCH
        assert kwargs["quick_ping_history"].approval.launch_id == _LAUNCH
        f.fields["approved_address"] = "192.0.2.2"
        with pytest.raises(PermissionError):
            factory()
    else:
        assert "quick_ping_application_factory" not in kwargs
        assert "quick_ping_history" not in kwargs
        assert "live_static_enrollment" not in kwargs


def test_live_catalog_lease_requires_matching_approved_quick_ping_factory(enrolled, monkeypatch):
    f = enrolled
    _, live = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)
    calls = []

    @contextmanager
    def live_only(candidate):
        calls.append(candidate)
        yield SimpleNamespace(site_id=_SITE, active=lambda: True)

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_only)
    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", lambda *_: pytest.fail("took a full reader"))
    opts = dict(session_token="s" * 32, launch_id=_LAUNCH, live_static_enrollment=live)
    with pytest.raises(ValueError, match="exact independently approved"):
        with catalog.open_v2_persistent_catalog(live.catalog, **opts):
            pytest.fail("unapproved live scope")
    with catalog.open_v2_persistent_catalog(live.catalog, quick_ping_application_factory=lambda: None, **opts):
        assert calls == [live]


def test_product_history_requires_exact_approved_launch_and_never_starts_collection(enrolled, monkeypatch):
    f = enrolled
    f.fields.update(task_id=str(_SITE + 2), session_id=str(_SITE + 3))
    products, live = owner.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, _LAUNCH)
    approval = products.quick_ping_history.approval
    admitted = approval.start.approved_admission
    reads = []
    active = True

    @contextmanager
    def pinned_static(candidate):
        assert candidate == live
        yield SimpleNamespace(site_id=_SITE, active=lambda: active)

    def cold_read(current):
        reads.append(current)
        return (
            PublishedQuickPingFact(0, "2026-12-22T02:00:00Z", "REPLY", 2.25, "a" * 64),
            PublishedQuickPingFact(1, "2026-12-22T02:00:01Z", "NO_REPLY", None, "b" * 64),
            PublishedQuickPingFact(2, "2026-12-22T02:00:02Z", "REPLY", 5.5, "c" * 64),
        )

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", pinned_static)
    monkeypatch.setattr(history, "read_published_quick_ping_facts", cold_read)
    monkeypatch.setattr(owner, "IntegerQuickPingDesktopApplication", lambda *_: pytest.fail("GET started collector"))
    params = dict(site_id=str(_SITE), launch_id=_LAUNCH, task_id=str(admitted.task_id),
                  session_id=str(admitted.session_id))
    url = "/api/v2/integer/quick-ping/history"
    token = "s" * 32
    headers = {"x-netconsole-session": token}
    opts = dict(
        session_token=token, live_static_enrollment=live,
        quick_ping_application_factory=products.quick_ping_application_factory,
        quick_ping_history=products.quick_ping_history,
    )
    with pytest.raises(ValueError, match="does not match"):
        with catalog.open_v2_persistent_catalog(live.catalog, launch_id="1" * 32, **opts):
            pytest.fail("opened wrong launch")
    with catalog.open_v2_persistent_catalog(live.catalog, launch_id=_LAUNCH, **opts) as app, TestClient(app) as client:
        assert client.get(url, params=params).status_code == 401
        for field, changed in (("site_id", "1"), ("launch_id", "1" * 32), ("task_id", "1"), ("session_id", "1")):
            assert client.get(url, params={**params, field: changed}, headers=headers).status_code == 409
        assert client.get(url, params={**params, "task_id": "01"}, headers=headers).status_code == 400
        assert reads == []
        result = client.get(url, params=params, headers=headers)
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        body = result.json()
        assert (body["task_id"], body["session_id"], body["site_id"], body["launch_id"]) == (
            params["task_id"], params["session_id"], params["site_id"], _LAUNCH,
        )
        assert body["facts"][1] == {
            "probe_sequence": 1, "received_at": "2026-12-22T02:00:01Z", "outcome": "NO_REPLY",
            "rtt_ms": None, "raw_receipt_sha256": "b" * 64,
        }
        assert "raw_receipt_sha256" in result.text
        assert reads == [approval]
        active = False
        assert client.get(url, params=params, headers=headers).status_code == 503
        active = True
        f.native.disabled = True
        rejected = client.get(url, params=params, headers=headers)
        assert rejected.status_code == 403
        assert rejected.headers["cache-control"] == "no-store"
        assert reads == [approval]


def test_live_quick_ping_raw_route_binds_task_session_sequence_and_receipt(enrolled, monkeypatch):
    f = enrolled
    f.fields.update(task_id=str(_SITE + 2), session_id=str(_SITE + 3))
    products, live = owner.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, _LAUNCH)
    approval = products.quick_ping_history.approval
    observed = []

    @contextmanager
    def pinned(_catalog):
        yield SimpleNamespace(site_id=_SITE, active=lambda: True)

    def read_raw(current, sequence, digest):
        observed.append((current, sequence, digest))
        return b"verified-probe-raw"

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", pinned)
    monkeypatch.setattr(catalog, "read_approved_quick_ping_raw", read_raw)
    token = "s" * 32
    params = {
        "site_id": str(_SITE), "launch_id": _LAUNCH, "session_id": str(approval.start.approved_admission.session_id),
        "probe_sequence": "2", "receipt_sha256": "c" * 64,
    }
    with catalog.open_v2_persistent_catalog(
        live.catalog, launch_id=_LAUNCH, session_token=token, live_static_enrollment=live,
        quick_ping_application_factory=products.quick_ping_application_factory,
        quick_ping_history=products.quick_ping_history,
    ) as app, TestClient(app) as client:
        path = f"/api/v2/integer/quick-ping/history/{approval.start.approved_admission.task_id}/raw"
        denied = client.get(path, params=params)
        assert denied.status_code == 401
        response = client.get(path, params=params, headers={"x-netconsole-session": token})
        assert response.status_code == 200
        assert response.content == b"verified-probe-raw"
        assert response.headers["x-netconsole-raw-receipt-sha256"] == "c" * 64
        assert observed == [(approval, 2, "c" * 64)]
        assert client.get(path, params=params | {"probe_sequence": "3"},
                          headers={"x-netconsole-session": token}).status_code == 400
        mismatch = client.get(path.replace(str(approval.start.approved_admission.task_id), "1"), params=params,
                              headers={"x-netconsole-session": token})
        assert mismatch.status_code == 403
        assert len(observed) == 1


def test_prior_quick_ping_raw_route_uses_host_bound_launch_and_rejects_mismatch(enrolled, monkeypatch):
    f = enrolled
    approval, live = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)
    new_launch = "a" * 32
    admitted = approval.start.approved_admission
    observed = []
    host_approval = SimpleNamespace(completed=SimpleNamespace(prior_launch_id=_LAUNCH))

    @contextmanager
    def pinned(_catalog):
        yield SimpleNamespace(site_id=_SITE, active=lambda: True)

    @contextmanager
    def held_host_approval(selection, receipt, current_launch):
        assert (selection, receipt, current_launch) == (f.selection, f.receipt, new_launch)
        yield host_approval

    def read_prior(enrollment, **kwargs):
        observed.append((enrollment, kwargs))
        return object()

    def read_raw(completed, sequence, digest):
        assert completed is host_approval.completed
        assert (sequence, digest) == (1, "d" * 64)
        return b"verified-prior-probe-raw"

    monkeypatch.setattr(product_approval, "_hold_product_quick_ping_history_approval", held_host_approval)
    monkeypatch.setattr(product_approval, "read_prior_quick_ping_history", read_prior)
    monkeypatch.setattr(product_approval, "read_approved_quick_ping_raw", read_raw)

    def read_fixed_raw(task, session, sequence, digest):
        return product_approval.read_product_prior_quick_ping_raw(
            f.selection, f.receipt, approval.start.scope.reservation.enrollment,
            current_launch_id=new_launch, task_id=task, session_id=session,
            probe_sequence=sequence, receipt_sha256=digest,
        )

    prior = history.TrustedQuickPingPriorRunReader(
        approval.start.scope.reservation.enrollment, new_launch, _LAUNCH, lambda *_: None, read_fixed_raw,
    )
    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", pinned)
    token = "s" * 32
    path = f"/api/v2/integer/quick-ping/history/{admitted.task_id}/raw"
    params = {
        "site_id": str(_SITE), "launch_id": new_launch, "session_id": str(admitted.session_id),
        "probe_sequence": "1", "receipt_sha256": "d" * 64,
    }
    with catalog.open_v2_persistent_catalog(
        live.catalog, launch_id=new_launch, session_token=token, quick_ping_prior_history=prior,
    ) as app, TestClient(app) as client:
        headers = {"x-netconsole-session": token}
        mismatch = client.get(path, params=params | {"prior_launch_id": "9" * 32}, headers=headers)
        assert mismatch.status_code == 403
        assert mismatch.headers["cache-control"] == "no-store"
        assert observed == []
        response = client.get(path, params=params, headers=headers)
        assert response.status_code == 200
        assert response.content == b"verified-prior-probe-raw"
        assert response.headers["x-netconsole-raw-receipt-sha256"] == "d" * 64
        [(enrollment, kwargs)] = observed
        assert enrollment == approval.start.scope.reservation.enrollment
        assert callable(kwargs["read_host_approval"])
        assert {key: value for key, value in kwargs.items() if key != "read_host_approval"} == {
            "current_launch_id": new_launch, "prior_launch_id": _LAUNCH,
            "task_id": admitted.task_id, "session_id": admitted.session_id,
        }


def test_no_history_approval_is_fail_closed(enrolled, monkeypatch):
    f = enrolled
    _, live = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)

    @contextmanager
    def pinned(_enrollment):
        yield SimpleNamespace(site_id=_SITE, active=lambda: True)

    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", pinned)
    with catalog.open_v2_persistent_catalog(
        live.catalog, launch_id=_LAUNCH, session_token="s" * 32,
    ) as app, TestClient(app) as client:
        result = client.get("/api/v2/integer/quick-ping/history", params={
            "site_id": str(_SITE), "launch_id": _LAUNCH, "task_id": "15", "session_id": "16",
        }, headers={"x-netconsole-session": "s" * 32})
        assert result.status_code == 403
        assert result.headers["cache-control"] == "no-store"


def test_prior_run_reader_requires_independent_exact_evidence_after_restart(enrolled, monkeypatch):
    f = enrolled
    approval, live = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)
    new_launch = "a" * 32
    completed = history.TrustedQuickPingCompletedReadApproval(
        reservation=approval.start.scope.reservation, static_file_id=live.approved_static_file_id,
        tasks_file_id=approval.start.scope.tasks_file_id, history_file_id=approval.history_file_id,
        request=approval.start.scope.approved_request, admitted=approval.start.approved_admission,
        prior_launch_id=_LAUNCH, expected_facts_sha256="a" * 64,
    )
    evidence = history.TrustedQuickPingPriorRunApproval(new_launch, completed)
    admitted = completed.admitted
    result = (PublishedQuickPingFact(0, "2026-12-22T02:00:00Z", "REPLY", 2.25, "a" * 64),)
    observed = []

    def read_exact(run):
        observed.append(run)
        return result

    def read(site=live.catalog, **overrides):
        kwargs = dict(current_launch_id=new_launch, prior_launch_id=_LAUNCH, task_id=admitted.task_id,
                      session_id=admitted.session_id, read_host_approval=lambda: evidence)
        return history.read_prior_quick_ping_history(site, **(kwargs | overrides))

    monkeypatch.setattr(history, "read_completed_quick_ping_history", read_exact)
    with pytest.raises(ValueError, match="distinct"):
        history.TrustedQuickPingPriorRunApproval(_LAUNCH, completed)
    with pytest.raises(PermissionError):
        read(replace(live.catalog, site_id=_SITE + 1))
    with pytest.raises(PermissionError):
        read(replace(live.catalog, approved_root_file_id="8" * 32))
    for change in (dict(current_launch_id="8" * 32), dict(prior_launch_id=new_launch),
                   dict(task_id=admitted.task_id + 1), dict(session_id=admitted.session_id + 1),
                   dict(session_id=True), dict(read_host_approval=lambda: None),
                   dict(read_host_approval=lambda: {"approval": evidence}),
                   dict(read_host_approval=lambda: approval)):
        with pytest.raises(PermissionError):
            read(**change)
    assert observed == []
    assert read() == result
    assert observed == [completed]

    def damaged(_run):
        raise ValueError("published Facts proof changed")

    monkeypatch.setattr(history, "read_completed_quick_ping_history", damaged)
    with pytest.raises(ValueError, match="Facts proof"):
        read()


@pytest.mark.parametrize("matching,drained,witness_status", [
    (True, True, "PERSISTED"), (True, True, "NOT_REQUESTED"), (True, True, "UNCONFIRMED"),
    (True, False, None), (False, True, None),
])
def test_product_start_discloses_only_exact_task_scope_and_witness_status(
    enrolled, monkeypatch, matching, drained, witness_status,
):
    f = enrolled
    host, live = owner.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, _LAUNCH)
    assert host is not None and live is not None and host.quick_ping_history is not None
    expected = host.quick_ping_history.approval
    calls = []
    confirmations = iter([drained, True])
    adapter = SimpleNamespace(
        raw_records=0,
        request_stop=lambda: True,
        release_after_confirmed_exit=lambda: next(confirmations),
        take_recovered_stop=lambda: None,
        take_recovered_timeout=lambda: None,
    )

    def create_application():
        application = host.quick_ping_application_factory()
        if not matching:
            application._approval = replace(application.approval, launch_id="d" * 32)
        return application

    @contextmanager
    def static_only(_approved):
        yield SimpleNamespace(site_id=_SITE, active=lambda: True)

    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(desktop, "WindowsDesktopQuickPingAdapter", lambda _start, _slots: adapter)
    completion = PublishedQuickPingCompletion(expected.start.approved_admission, _LAUNCH, "a" * 64, 3)
    monkeypatch.setattr(desktop.IntegerQuickPingDesktopApplication, "run_verified",
                        lambda self: calls.append(self.approval) or completion)
    persisted = []
    def save(*args, **_kwargs):
        persisted.append(args[-1])
        if witness_status == "UNCONFIRMED":
            raise OSError("private file path must not appear in the response")
        return witness_status == "PERSISTED"

    monkeypatch.setattr(owner, "persist_product_quick_ping_completion", save)
    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", static_only)
    token = "s" * 32
    with catalog.open_v2_persistent_catalog(
        live.catalog, session_token=token, launch_id=_LAUNCH, live_static_enrollment=live,
        quick_ping_application_factory=create_application, quick_ping_history=host.quick_ping_history,
    ) as app, TestClient(app) as client:
        result = client.post(
            "/api/v2/integer/quick-ping/start",
            params={"site_id": str(_SITE), "launch_id": _LAUNCH, "task_id": 1, "session_id": 2},
            headers={"x-netconsole-session": token},
        )
    if matching and drained:
        assert result.status_code == 200 and calls == [expected]
        assert result.json() == {
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": str(_SITE), "launch_id": _LAUNCH, "status": "completed", "facts": 3,
            "task_id": 15, "session_id": 16, "completion_witness": witness_status,
        }
        assert app.state.quick_ping_completion is completion
        assert app.state.quick_ping_completion_witness == witness_status and persisted == [completion]
        assert completion.facts_sha256 not in result.text and "private file path" not in result.text
    else:
        assert result.status_code == (503 if matching else 403)
        assert calls == ([expected] if matching else [])
        assert not {"task_id", "session_id", "completion_witness"} & result.json().keys()
        assert not hasattr(app.state, "quick_ping_completion") and not persisted


def test_protected_history_intent_is_not_dispatch_authority_and_is_reread(enrolled, monkeypatch):
    f = enrolled
    before, live = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)
    path = f.selection.location.directory / "product-quick-ping-history-approval.json"
    payload = {key: value for key, value in f.fields.items() if key not in {
        "slots", "approved_address", "raw_directory_id",
    }}
    payload.update(kind="netconsole-v2-product-quick-ping-history-approval", prior_launch_id=_LAUNCH,
                   static_snapshot_sha256=f.receipt.static_snapshot_sha256, expected_facts_sha256="a" * 64)
    events = []
    revoked = False

    @contextmanager
    def pinned(directory):
        assert directory == f.selection.location.directory

        def open_checked(candidate, _held, **kwargs):
            if candidate.name in {"product-quick-ping-approval.json", "product-syslog-approval.json",
                                  "product-syslog-history-approval.json", "product-heartbeat-native-run-approval.json",
                                  "product-heartbeat-history-approval.json", "product-history-index-approval.json",
                              "product-native-launch-intent.json"}:
                raise FileNotFoundError(candidate)
            assert candidate == path
            assert kwargs == dict(directory=False, read_control=True, snapshot_reader=True)
            events.append("open")
            if revoked:
                raise FileNotFoundError(path)
            return object(), SimpleNamespace(volume=1)

        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        try:
            yield SimpleNamespace(
                file_id=f.selection.location.file_id, volume_id=_VOLUME,
                api=SimpleNamespace(open_checked=open_checked, read_snapshot=lambda _handle, _length: raw,
                                    snapshot_length=lambda _handle, _limit: len(raw)),
                acl=SimpleNamespace(check=lambda _handle, protected: events.append("acl")),
            )
        finally:
            events.append("unpin")

    def proof(approval):
        assert approval.reservation == before.start.scope.reservation
        assert approval.admitted == before.start.approved_admission
        assert approval.prior_launch_id == _LAUNCH
        assert approval.expected_facts_sha256 == "a" * 64
        events.append("verified")
        return ()

    def read(**changes):
        scope = dict(current_launch_id="a" * 32, prior_launch_id=_LAUNCH, task_id=15, session_id=16)
        return read_product_prior_quick_ping_history(f.selection, f.receipt, live.catalog, **(scope | changes))

    monkeypatch.setattr(storage, "_protected_profile", pinned)
    monkeypatch.setattr(history, "read_completed_quick_ping_history", proof)
    assert read() == ()
    assert events == ["open", "acl", "verified", "unpin"]
    for scope in (dict(prior_launch_id="1" * 32), dict(task_id=14), dict(session_id=15),
                  dict(current_launch_id=_LAUNCH)):
        with pytest.raises(PermissionError):
            read(**scope)
    for key, bad in (("kind", f.fields["kind"]), ("static_snapshot_sha256", "0" * 64),
                     ("prior_launch_id", "not-an-original-launch")):
        original = payload[key]
        payload[key] = bad
        with pytest.raises((PermissionError, ValueError)):
            read()
        payload[key] = original
    revoked = True
    with pytest.raises(PermissionError, match="absent"):
        read()
    assert events.count("verified") == 1

    revoked = False
    new_launch = "a" * 32
    bound, live_static = owner.ProductCollectorApprovalProvider().bind(f.selection, f.receipt, new_launch)
    assert live_static is None and bound.quick_ping_application_factory is None and bound.quick_ping_history is None

    @contextmanager
    def pinned_catalog(enrollment):
        assert enrollment == live.catalog
        yield SimpleNamespace(site_id=_SITE, active=lambda: True)

    monkeypatch.setattr(catalog, "open_pinned_catalog_scope", pinned_catalog)
    token = "s" * 32
    params = {"site_id": str(_SITE), "launch_id": new_launch, "prior_launch_id": _LAUNCH,
              "task_id": "15", "session_id": "16"}
    headers = {"x-netconsole-session": token}
    url = "/api/v2/integer/quick-ping/history"
    opts = dict(session_token=token, launch_id=new_launch, quick_ping_prior_history=bound.quick_ping_prior_history)
    with catalog.open_v2_persistent_catalog(live.catalog, **opts) as app, TestClient(app) as client:
        assert client.get(url, params=params).status_code == 401
        for key in ("prior_launch_id", "session_id", "task_id"):
            assert client.get(url, params={**params, key: "1"}, headers=headers).status_code == 403
        for key in ("site_id", "launch_id"):
            assert client.get(url, params={**params, key: "1"}, headers=headers).status_code == 409
        assert events.count("verified") == 1
        response = client.get(url, params=params, headers=headers)
        assert response.status_code == 200
        assert response.json() == {
            **params, "task_id": 15, "session_id": 16, "facts": [],
            "model": "netconsole-v2-integer", "schema_version": 1,
            "source_id": 11, "generation_id": 12,
            "target": {"device_id": 13, "address_id": 14, "role": "PRIMARY", "approved_address": None},
        }
        assert response.headers["cache-control"] == "no-store"
        revoked = True
        assert client.get(url, params=params, headers=headers).status_code == 403
        assert events.count("verified") == 2


@pytest.mark.parametrize("fault", [
    None, "deny", "expired", "wrong-destination", "existing", "missing-witness", "wrong-witness-scope",
    "witness-mismatch", "expired-after-proof", "flush",
])
def test_local_operator_issues_only_independently_confirmed_verified_history(enrolled, monkeypatch, fault):
    f = enrolled
    _, live = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)
    clock = 1_234_567
    intent = {key: value for key, value in f.fields.items() if key not in {
        "slots", "approved_address", "raw_directory_id",
    }}
    intent.update(kind=issuer._INTENT_KIND, prior_launch_id=_LAUNCH,
                  static_snapshot_sha256=f.receipt.static_snapshot_sha256, expected_facts_sha256="a" * 64,
                  destination_file_id="6" * 32, issued_at_unix=clock - 1, expires_at_unix=clock + 100)
    witness = {key: intent[key] for key in issuer._HISTORY_FIELDS}
    witness["kind"] = issuer._WITNESS_KIND
    if fault == "wrong-witness-scope":
        witness["generation_id"] = 57
    events = []
    grant = b"older grant" if fault == "existing" else b""
    if fault == "expired":
        clock += 101

    def snapshot(handle):
        if handle in {"intent", "witness"}:
            source = intent if handle == "intent" else witness
            return json.dumps(source, sort_keys=True, separators=(",", ":")).encode()
        return grant

    def rewind(handle):
        assert handle == "grant" and events[-1] == "publish"
        assert "release-writer" not in events and "release-intent" not in events
        events.append("rewind")

    def read(handle, count):
        if handle == "grant" and "writer" in events and "release-writer" not in events:
            assert events[-1] == "rewind"
        return snapshot(handle)[:count]

    @contextmanager
    def pinned(directory):
        assert directory == f.selection.location.directory

        def opened(path, held, **kwargs):
            if path.name == issuer._INTENT:
                assert kwargs == dict(directory=False, read_control=True, snapshot_reader=True)
                events.append("intent")
                held.callback(lambda: events.append("release-intent"))
                return "intent", SimpleNamespace(volume=1)
            if path.name == issuer._WITNESS:
                if fault == "missing-witness":
                    raise FileNotFoundError(path)
                assert kwargs == dict(directory=False, read_control=True, snapshot_reader=True)
                events.append("witness")
                held.callback(lambda: events.append("release-witness"))
                return "witness", SimpleNamespace(volume=1)
            assert path.name == issuer._HISTORY_FILENAME
            if kwargs.get("raw_writer"):
                assert kwargs == dict(directory=False, read_control=True, raw_writer=True)
                events.append("writer")
                held.callback(lambda: events.append("release-writer"))
            else:
                assert kwargs == dict(directory=False, read_control=True, snapshot_reader=True)
            return "grant", SimpleNamespace(volume=1, file_id=bytes.fromhex(
                "7" * 32 if fault == "wrong-destination" else intent["destination_file_id"],
            ))

        yield SimpleNamespace(
            volume_id=_VOLUME, file_id=f.selection.location.file_id,
            api=SimpleNamespace(open_checked=opened, snapshot_length=lambda h, _limit: len(snapshot(h)),
                                read_snapshot=read, rewind=rewind),
            acl=SimpleNamespace(check=lambda handle, protected: events.append(("acl", handle, protected))),
        )

    def confirm(approval):
        assert approval.admitted.task_id == 15 and approval.admitted.session_id == 16
        assert approval.prior_launch_id == _LAUNCH
        assert approval.expected_facts_sha256 == "a" * 64
        events.append("confirm")
        return fault != "deny"

    def verify(approval):
        nonlocal clock
        assert approval.reservation.enrollment == live.catalog
        assert not {"release-writer", "release-intent", "release-witness"}.intersection(events)
        events.append("verify")
        if fault == "witness-mismatch":
            raise ValueError("committed Facts digest mismatch")
        if fault == "expired-after-proof":
            clock += 101

    def write(handle, payload):
        nonlocal grant
        assert handle == "grant" and not grant
        assert not {"release-writer", "release-intent", "release-witness"}.intersection(events)
        events.append("publish")
        if fault == "flush":
            grant = payload[:5]
            raise OSError("flush failed")
        grant = payload

    monkeypatch.setattr(storage, "_protected_profile", pinned)
    monkeypatch.setattr(issuer, "time", lambda: clock)
    monkeypatch.setattr(issuer, "read_fixed_catalog_selection", lambda _path: f.selection)
    monkeypatch.setattr(issuer, "read_approved_catalog_receipt", lambda *_args, **_kwargs: f.receipt)
    monkeypatch.setattr(issuer, "read_completed_quick_ping_history", verify)
    monkeypatch.setattr(issuer, "_write_marker_handle", write)
    if fault is not None:
        with pytest.raises((PermissionError, ValueError, OSError)):
            issuer.approve_fixed_product_quick_ping_history(f.operator, confirm=confirm)
        if fault == "flush":
            assert events.count("publish") == 1 and len(grant) == 5
            with pytest.raises(PermissionError):
                issuer.approve_fixed_product_quick_ping_history(f.operator, confirm=confirm)
            assert events.count("publish") == 1 and len(grant) == 5 and "rewind" not in events
        else:
            assert "publish" not in events and grant == (b"older grant" if fault == "existing" else b"")
        return
    approved = issuer.approve_fixed_product_quick_ping_history(f.operator, confirm=confirm)
    assert events.index("confirm") < events.index("verify") < events.index("publish") < events.index("rewind") < events.index("release-writer")
    assert json.loads(grant).keys() == issuer._HISTORY_FIELDS
    assert b"destination_file_id" not in grant and b"expires_at_unix" not in grant
    from netconsole.backend.v2_product_quick_ping_approval import _hold_product_quick_ping_history_approval

    with _hold_product_quick_ping_history_approval(f.selection, f.receipt, "4" * 32) as read_approval:
        assert read_approval.completed == approved



@pytest.mark.parametrize("change", ["none", "absent", "occupied", "static", "launch", "slot", "readback"])
def test_protected_completion_witness_never_overwrites_or_issues_read_grant(enrolled, monkeypatch, change):
    f = enrolled
    execution, live = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)
    destination = "e" * 32
    completion = PublishedQuickPingCompletion(execution.start.approved_admission, _LAUNCH, "a" * 64, 3)
    intent = {key: value for key, value in f.fields.items() if key in witness._INTENT_FIELDS}
    intent.update(kind=witness._INTENT_KIND, destination_file_id=destination, prior_launch_id=_LAUNCH,
                  static_snapshot_sha256=f.receipt.static_snapshot_sha256)
    if change == "static":
        intent["static_file_id"] = "8" * 32
    if change == "launch":
        intent["prior_launch_id"] = "6" * 32
    payloads = []
    native_handle = SimpleNamespace(offset=0)

    def open_checked(path, _stack, **kwargs):
        assert path == f.selection.location.directory / witness._WITNESS_FILENAME
        assert kwargs == dict(directory=False, read_control=True, raw_writer=True)
        pinned_id = "9" * 32 if change == "slot" else destination
        return native_handle, SimpleNamespace(volume=1, file_id=bytes.fromhex(pinned_id))

    @contextmanager
    def hold(_selection, _receipt, **keywords):
        assert keywords == dict(filename=witness._INTENT_FILENAME, kind=witness._INTENT_KIND,
                                fields=witness._INTENT_FIELDS)
        if change == "absent":
            raise FileNotFoundError
        yield intent, SimpleNamespace(volume_id=_VOLUME, acl=SimpleNamespace(check=lambda *a, **k: None),
                                      api=SimpleNamespace(
                                          open_checked=open_checked,
                                          snapshot_length=lambda _, limit: (len(payloads[0]) if payloads else
                                                                             int(change == "occupied")),
                                          rewind=lambda handle: setattr(handle, "offset", 0),
                                          read_snapshot=lambda handle, length: (
                                              b"partial" if change == "readback" else
                                              payloads[0][handle.offset:handle.offset + length]
                                          ),
                                      ))

    monkeypatch.setattr(witness, "_hold_product_grant", hold)
    def write(handle, data):
        assert handle is native_handle
        payloads.append(data)
        handle.offset = len(data)

    monkeypatch.setattr(witness, "_write_marker_handle", write)

    def persist():
        return witness.persist_product_quick_ping_completion(
            f.selection, f.receipt, execution, completion, static_file_id=live.approved_static_file_id,
        )

    if change == "absent":
        assert not persist() and not payloads
    elif change in {"occupied", "slot", "static", "launch"}:
        with pytest.raises(PermissionError):
            persist()
        assert not payloads
    elif change == "readback":
        with pytest.raises(RuntimeError, match="unconfirmed"):
            persist()
        with pytest.raises(PermissionError):
            persist()
        assert len(payloads) == 1
    else:
        assert persist() is True
        row = json.loads(payloads[0])
        assert row.keys() == witness._HISTORY_FIELDS
        assert row["kind"] == witness._WITNESS_KIND
        assert row["prior_launch_id"] == _LAUNCH and row["expected_facts_sha256"] == "a" * 64
        with pytest.raises(PermissionError):
            persist()
        assert len(payloads) == 1


def test_operator_completion_stage_to_real_writer_without_renderer_or_read_grant(enrolled, monkeypatch):
    from netconsole.backend import v2_product_quick_ping_completion_stage as stage

    f = enrolled
    request, live = read_product_quick_ping_approval(f.selection, f.receipt, _LAUNCH)
    names = (witness._INTENT_FILENAME, witness._WITNESS_FILENAME)
    ids = ("ce" * 16, "ec" * 16)
    slots = {name: SimpleNamespace(native_id=file_id, data=b"", offset=0) for name, file_id in zip(names, ids)}

    def open_checked(path, _stack, **options):
        assert options == dict(directory=False, read_control=True, raw_writer=True)
        slot = slots[path.name]
        return slot, SimpleNamespace(volume=1, file_id=bytes.fromhex(slot.native_id))

    def snapshot_length(handle, limit):
        if len(handle.data) > limit:
            raise ValueError("read limit")
        return len(handle.data)

    def write(handle, data):
        assert not handle.data
        handle.data, handle.offset = data, len(data)

    @contextmanager
    def pin(directory):
        assert directory == f.selection.location.directory
        yield SimpleNamespace(
            volume_id=_VOLUME, file_id=f.selection.location.file_id,
            acl=SimpleNamespace(check=lambda *a, **kw: None),
            api=SimpleNamespace(open_checked=open_checked, snapshot_length=snapshot_length,
                                read_snapshot=lambda h, n: h.data[h.offset:h.offset + n],
                                rewind=lambda h: setattr(h, "offset", 0)),
        )

    @contextmanager
    def hold(selection, receipt, *, filename, kind, fields):
        assert (selection, receipt) == (f.selection, f.receipt)
        record = json.loads(slots[filename].data)
        assert record.keys() == fields and record["kind"] == kind
        with pin(selection.location.directory) as control:
            yield record, control

    monkeypatch.setattr(stage, "read_fixed_catalog_selection", lambda _: f.selection)
    monkeypatch.setattr(stage, "read_approved_catalog_receipt", lambda *a, **k: f.receipt)
    monkeypatch.setattr(stage, "pin_operator_private_windows_profile", pin)
    monkeypatch.setattr(stage, "_write_marker_handle", write)
    monkeypatch.setattr(witness, "_write_marker_handle", write)
    monkeypatch.setattr(witness, "_hold_product_grant", hold)
    args = dict(launch_id=_LAUNCH, intent_file_id=ids[0], witness_file_id=ids[1])
    with pytest.raises(PermissionError, match="explicit operator confirmation"):
        stage.stage_product_quick_ping_completion(f.selection.location.directory, **args, confirm=lambda _: False)
    assert all(not slot.data for slot in slots.values())
    stage.stage_product_quick_ping_completion(
        f.selection.location.directory, **args, confirm=lambda approved: approved == request,
    )
    assert not slots[names[1]].data
    completion = PublishedQuickPingCompletion(request.start.approved_admission, _LAUNCH, "7" * 64, 3)
    assert witness.persist_product_quick_ping_completion(
        f.selection, f.receipt, request, completion, static_file_id=live.approved_static_file_id,
    )
    record = json.loads(slots[names[1]].data)
    assert record["kind"] == witness._WITNESS_KIND and record["expected_facts_sha256"] == "7" * 64
    assert record["site_id"] == str(f.receipt.site_id)
