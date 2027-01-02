"""Split optical binding over real isolated SQLite and files, with a native pin double."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from threading import Lock
from types import SimpleNamespace
import sqlite3

import pytest

from netconsole.backend import v2_product_fit_ap_optical_binding as binding
from netconsole.repositories.v2_integer_foundation import export_fit_ap_split_test_snapshot
from test_v2_typed_fit_ap_target import target  # noqa: F401

_PAYLOAD = (
    b"GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
    b"Current diagnostic parameters:\r\n"
    b"Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
    b"43       3.31       6.10     -7.55         -6.09\r\n"
)


@pytest.fixture
def pair(target, monkeypatch):  # noqa: F811
    folder, site, request = target
    volume = "01" * 8
    snapshot = export_fit_ap_split_test_snapshot(folder.parent, site.site_id)
    scope = binding._OpticalScope("10" * 16, volume, "20" * 16, "30" * 16, sha256(snapshot).hexdigest())
    operation = binding._OpticalOperation(
        "50" * 16, scope, request, "192.0.2.11", 100, 200, 17, 23,
        "60" * 16, "70" * 16, "80" * 16, None,
    )
    session = folder / "raw" / "fit_ap_optical" / "session-17"
    session.mkdir(parents=True)
    raw, receipt = session / "23.raw", session / "23.receipt"
    ids = {folder / "static.sqlite3": scope.static_file_id, session: operation.raw_directory_id,
           raw: operation.raw_file_id, receipt: operation.receipt_file_id}

    class Api:
        def open_checked(self, path, held, *, directory, read_control, raw_writer, snapshot_reader):
            assert path.is_dir() if directory else path.is_file()
            assert not raw_writer and read_control and snapshot_reader is not directory
            return path, SimpleNamespace(volume=int(volume, 16), file_id=bytes.fromhex(ids.get(path, "90" * 16)))

        def snapshot_length(self, path, limit):
            size = path.stat().st_size
            if size > limit:
                raise ValueError("snapshot too large")
            return size

        def read_snapshot(self, path, size):
            return path.read_bytes()[:size]

    root = SimpleNamespace(volume_id=volume, file_id=scope.root_file_id, canonical_root=folder.parent,
                           api=Api(), acl=SimpleNamespace(check=lambda *args, **kwargs: None))
    monkeypatch.setattr(binding, "time_ns", lambda: 150)
    claims = set()
    lock = Lock()

    def claim_once(identity):
        with lock:
            if identity in claims:
                return False
            claims.add(identity)
            return True

    def seal(evidence_for=operation, payload=_PAYLOAD):
        raw.write_bytes(payload)
        data = binding._split_optical_receipt_bytes(evidence_for, task_id=29, observed_at_ns=125, payload=payload)
        receipt.write_bytes(data)
        return binding._OpticalCaptureSeal(request, 29, 17, 23, 125, sha256(data).hexdigest())

    def verify(op=operation, capture=None, **overrides):
        options = dict(current_scope=scope, site=site, root=root, claim_once=claim_once) | overrides
        return binding._verify_split_optical_binding(op, capture or proof, **options)

    proof = seal()
    return SimpleNamespace(operation=operation, proof=proof, verify=verify, seal=seal, claims=claims,
                           site=site, root=root, ids=ids, raw=raw, receipt=receipt)


def test_exact_pair_is_read_only_and_single_use(pair):
    before = {path: path.read_bytes() for path in pair.site.directory.rglob("*") if path.is_file()}
    assert pair.operation.target.ac_id == pair.operation.target.fit_ap_id
    assert pair.verify() == ((1, "ge1/0/2"),)  # Not capture sequence 23.
    with pytest.raises(PermissionError, match="already claimed"):
        pair.verify()
    assert {path: path.read_bytes() for path in pair.site.directory.rglob("*") if path.is_file()} == before


def test_concurrent_validations_allow_one_claim(pair):
    def attempt():
        try:
            return pair.verify()
        except PermissionError as exc:
            assert "already claimed" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert list(workers.map(lambda _: attempt(), range(2))).count(((1, "ge1/0/2"),)) == 1


@pytest.mark.parametrize("state", [False, None, 1])
def test_unknown_or_unclaimed_consumption_never_returns_evidence(pair, state):
    with pytest.raises(PermissionError, match="consumption unavailable"):
        pair.verify(claim_once=lambda _: state)


def test_consumer_failure_does_not_return_evidence(pair):
    def unavailable(_):
        raise OSError("claim store unavailable")

    with pytest.raises(OSError, match="claim store unavailable"):
        pair.verify(claim_once=unavailable)


@pytest.mark.parametrize("now", [99, 124, 200, 201])
def test_not_yet_live_future_observation_and_expiry_reject(pair, monkeypatch, now):
    monkeypatch.setattr(binding, "time_ns", lambda: now)
    with pytest.raises(PermissionError, match="outside its window"):
        pair.verify()
    assert not pair.claims


def test_expiry_during_claim_returns_no_evidence(pair, monkeypatch):
    timestamps = iter((150, 199, 200))
    monkeypatch.setattr(binding, "time_ns", lambda: next(timestamps))
    with pytest.raises(PermissionError, match="outside its window"):
        pair.verify()
    assert pair.claims == {pair.operation.operation_id}


@pytest.mark.parametrize("changes", [dict(launch_id="ab" * 16), dict(static_snapshot_sha256="ab" * 32)])
def test_other_launch_or_snapshot_reject(pair, changes):
    scope = replace(pair.operation.scope, **changes)
    with pytest.raises(PermissionError, match="Host scope"):
        pair.verify(current_scope=scope)
    assert not pair.claims


@pytest.mark.parametrize("changes", [dict(task_id=30), dict(session_id=18), dict(sequence=24), dict(observed_at_ns=126)])
def test_task_capture_slot_and_timestamp_are_exact(pair, changes):
    with pytest.raises(PermissionError, match="approved target or slot|sealed task receipt"):
        pair.verify(capture=replace(pair.proof, **changes))
    assert not pair.claims


@pytest.mark.parametrize("changes", [dict(site_id=2), dict(ac_id=2), dict(fit_ap_id=2),
                                     dict(address_id=2), dict(role="BACKUP")])
def test_wrong_typed_target_never_consumes(pair, changes):
    request = replace(pair.operation.target, **changes)
    operation = replace(pair.operation, target=request)
    capture = replace(pair.proof, target=request)
    with pytest.raises(PermissionError, match="scope|address or binding"):
        pair.verify(operation, capture)
    assert not pair.claims


@pytest.mark.parametrize("sql", ["INSERT INTO source_generations VALUES(1,2)",
    "UPDATE fit_ap_devices SET retired=1", "DELETE FROM source_fit_ap_bindings",
    "UPDATE fit_ap_management_addresses SET address='192.0.2.12'"])
def test_changed_static_binding_rejects_even_with_untouched_receipt(pair, sql):
    with closing(sqlite3.connect(pair.site.directory / "static.sqlite3")) as db, db:
        db.execute(sql)
    with pytest.raises(PermissionError, match="address or binding"):
        pair.verify()
    assert not pair.claims


def test_changed_static_snapshot_with_unchanged_target_and_file_identity_rejects(pair, monkeypatch):
    with closing(sqlite3.connect(pair.site.directory / "static.sqlite3")) as db, db:
        db.execute("UPDATE devices SET name='changed after approval' WHERE device_id=1")

    def unexpected_raw_read(*_):
        pytest.fail("stale Static must be rejected before reading Raw")

    monkeypatch.setattr(pair.root.api, "read_snapshot", unexpected_raw_read)
    with pytest.raises(PermissionError, match="Static snapshot differs"):
        pair.verify()
    assert not pair.claims


def test_closed_lease_rejects(pair):
    pair.site.closed.set()
    with pytest.raises(PermissionError, match="Host scope"):
        pair.verify()
    assert not pair.claims


@pytest.mark.parametrize("member", ["static", "directory", "raw", "receipt"])
def test_pair_and_static_file_identity_are_exact(pair, member):
    path = {"static": pair.site.directory / "static.sqlite3", "directory": pair.raw.parent,
            "raw": pair.raw, "receipt": pair.receipt}[member]
    pair.ids[path] = "ab" * 16
    with pytest.raises(PermissionError, match="identit"):
        pair.verify()
    assert not pair.claims


def test_rewritten_pair_with_recalculated_public_hash_still_rejects(pair):
    original = pair.proof
    forged = pair.seal(payload=_PAYLOAD.replace(b"-7.55", b"-2.55"))
    assert forged.receipt_sha256 != original.receipt_sha256
    with pytest.raises(PermissionError, match="sealed task receipt"):
        pair.verify(capture=original)
    assert not pair.claims


def test_forged_receipt_context_rejects_even_with_matching_digest(pair):
    other = replace(pair.operation, operation_id="ab" * 16)
    forged = pair.seal(evidence_for=other)
    with pytest.raises(PermissionError, match="sealed task receipt"):
        pair.verify(capture=forged)
    assert not pair.claims


@pytest.mark.parametrize("scope", [None, "ge1/0/2", "ge1/0/3"])
def test_interface_scope_is_derived_from_verified_raw(pair, scope):
    operation = replace(pair.operation, interface=scope)
    payload = _PAYLOAD
    if scope is None:
        payload += _PAYLOAD.replace(b"1/0/2", b"1/0/3")
    capture = pair.seal(evidence_for=operation, payload=payload)
    if scope == "ge1/0/3":
        with pytest.raises(PermissionError, match="interfaces exceed"):
            pair.verify(operation, capture)
        assert not pair.claims
    else:
        expected = ((1, "ge1/0/2"), (2, "ge1/0/3")) if scope is None else ((1, "ge1/0/2"),)
        assert pair.verify(operation, capture) == expected


def test_single_interface_approval_rejects_extra_raw_interface(pair):
    operation = replace(pair.operation, interface="ge1/0/2")
    capture = pair.seal(operation, _PAYLOAD + _PAYLOAD.replace(b"1/0/2", b"1/0/3"))
    with pytest.raises(PermissionError, match="interfaces exceed"):
        pair.verify(operation, capture)
    assert not pair.claims
