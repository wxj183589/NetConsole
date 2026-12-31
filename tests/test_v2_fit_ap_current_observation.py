"""Real split-store reconciliation; native handle adapter is synthetic, not Product proof."""

from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
import json
import sqlite3
from threading import Event, RLock
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit.v2_fit_ap_current_observation import read_verified_fit_ap_current_observations
from netconsole.application.rail_transit.v2_fit_ap_observation_rows import original_inventory_rows
from netconsole.application.rail_transit.v2_persistent_ac_resources import _receipt
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import IntegerAcResourceCapture, _raw_payload, _resource_rows
from netconsole.core.v2_collection_targets import FitApObservationSubject
from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, bind_collection_fit_ap_subject, finish_collection_task, transition_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import _write_snapshot
from test_v2_product_runtime_ac_resources import _OUTPUTS


@pytest.fixture
def current_site(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / 'static.sqlite3')) as db, db:
        db.execute("INSERT INTO devices(name,kind) VALUES ('AC','ac')")
        db.execute("INSERT INTO devices(name,kind) VALUES ('other AC','ac')")
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (1,'PRIMARY','192.0.2.1')")
        db.execute("INSERT INTO fit_ap_devices(ac_id,name) VALUES (1,'AP')")
        db.execute("INSERT INTO sources(name) VALUES ('source')")
        db.execute("INSERT INTO source_generations VALUES (1,1)")
        db.execute("INSERT INTO source_device_bindings VALUES (1,1,1,1)")
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4, _transaction_gate=RLock())
    admission = admit_collection_task(view, operation='AC_FIT_AP_RESOURCES', session_id=None,
        source_id=1, generation_id=1, device_id=1, address_id=1, role='PRIMARY')
    payload = _raw_payload(dict(_OUTPUTS))
    locations = original_inventory_rows(payload)
    kind, ordinal = next(iter(locations))
    subject = FitApObservationSubject(1, 1, kind, ordinal)
    bind_collection_fit_ap_subject(view, admission, subject)
    transition_collection_task(view, admission, expected='ADMITTED', state='DISPATCH_CLAIMED')
    transition_collection_task(view, admission, expected='DISPATCH_CLAIMED', state='RUNNING')
    fields = {'task_id': admission.task_id, 'fit_ap_subjects': [asdict(subject)], 'observation_locations': [
        {'observation_kind': kind, 'observation_ordinal': ordinal, **locations[kind, ordinal]},
    ]}
    capture = IntegerAcResourceCapture(1, 1, 1, 1, 1, 'PRIMARY', '192.0.2.1')
    receipt = _receipt(capture, admission.session_id, payload, 100, subject_fields=fields)
    path = folder / 'raw' / 'ac_fit_ap_resources' / f'session-{admission.session_id}' / '1.raw'
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    path.with_suffix('.receipt').write_bytes(receipt)
    resources = list(_resource_rows(dict(_OUTPUTS), 1, 100))
    finish_collection_task(view, admission, outcome='OBSERVED', fact_count=len(resources), observed_at_ns=100,
        raw_locator=path.relative_to(folder / 'raw').as_posix(), raw_receipt_sha256=sha256(receipt).hexdigest(),
        raw_file_id='b' * 32, receipt_file_id='c' * 32)
    with closing(sqlite3.connect(folder / 'history.sqlite3')) as db, db:
        db.execute('ATTACH DATABASE ? AS dynamic_db', (str(folder / 'dynamic.sqlite3'),))
        row = (1, 1, 1, 1, 100, sha256(payload).hexdigest(), json.dumps(resources, ensure_ascii=True, sort_keys=True, separators=(',', ':')))
        _write_snapshot(db, 'main', (admission.task_id, admission.session_id, 1, *row), row)

    class Handles:
        def open_checked(self, selected, _held, **_kwargs):
            identity = 'b' * 32 if selected == path else 'c' * 32 if selected == path.with_suffix('.receipt') else 'd' * 32
            return selected, SimpleNamespace(volume=1, file_id=bytes.fromhex(identity))

        def snapshot_length(self, selected, limit):
            size = selected.stat().st_size
            assert size <= limit
            return size

        def read_snapshot(self, selected, size):
            return selected.read_bytes()[:size]

    root = SimpleNamespace(api=Handles(), volume_id='0000000000000001', acl=SimpleNamespace(check=lambda *_a, **_k: None))
    query = dict(ac_id=1, execution_address_id=1, fit_ap_id=1, expected_task_id=admission.task_id,
                 expected_session_id=admission.session_id, expected_receipt_sha256=sha256(receipt).hexdigest())
    return folder, view, root, query, path


def test_current_requires_actual_snapshot_native_raw_and_persisted_subject(current_site):
    folder, site, root, query, _ = current_site
    before = {p: p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    row, = read_verified_fit_ap_current_observations(site, root, **query)
    assert row.entity_kind == 'FIT_AP' and row.fit_ap_id == row.ac_id == 1
    assert row.task_id == query['expected_task_id'] and row.line_sha256
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize('fault', ['wrong_ac', 'stale', 'failed', 'missing_subject', 'reassigned', 'missing_row', 'raw_changed'])
def test_current_negative_evidence_never_falls_back_to_history(current_site, fault):
    folder, site, root, query, path = current_site
    if fault == 'wrong_ac':
        query = query | {'ac_id': 2}
    elif fault == 'stale':
        query = query | {'expected_task_id': 999}
    elif fault == 'raw_changed':
        path.write_bytes(path.read_bytes() + b' ')
    else:
        domain = 'static' if fault == 'reassigned' else 'history' if fault in {'missing_subject', 'failed'} else 'dynamic'
        with closing(sqlite3.connect(folder / f'{domain}.sqlite3')) as db, db:
            if fault == 'reassigned':
                db.execute('UPDATE fit_ap_devices SET ac_id=2 WHERE fit_ap_id=1')
            elif fault == 'missing_subject':
                db.execute('DELETE FROM collection_fit_ap_subjects')
            elif fault == 'failed':
                db.execute("UPDATE collection_history_index SET outcome='FAILED'")
            else:
                db.execute("UPDATE fit_ap_resource_current SET resources_json='[]'")
    before = {p: p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    with pytest.raises((ValueError, PermissionError, LookupError)):
        read_verified_fit_ap_current_observations(site, root, **query)
    assert {p: p.read_bytes() for p in before} == before


def test_current_rejects_assignment_change_during_native_verification(current_site, monkeypatch):
    from netconsole.application.rail_transit import v2_fit_ap_current_observation as reader

    folder, site, root, query, _ = current_site
    verify = reader.verify_native_ac_current

    def change_after_verification(*args, **kwargs):
        payload = verify(*args, **kwargs)
        with closing(sqlite3.connect(folder / 'static.sqlite3')) as db, db:
            db.execute('UPDATE fit_ap_devices SET ac_id=2 WHERE fit_ap_id=1')
        return payload

    monkeypatch.setattr(reader, 'verify_native_ac_current', change_after_verification)
    with pytest.raises(ValueError, match='ownership changed'):
        reader.read_verified_fit_ap_current_observations(site, root, **query)
