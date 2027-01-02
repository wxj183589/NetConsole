"""Read stored FIT_AP task/history subjects without inferring current AC ownership."""
from contextlib import closing

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_integer_foundation import _verify_fit_ap_subjects_for_site_schema
from netconsole.repositories.v2_persistent_fit_ap_catalog import _open_static, _require_scope


def read_fit_ap_collection_subjects(site, *, ac_id, fit_ap_id, domain, task_id,
                                    session_id, observation_kind, after_ordinal=None, limit=100):
    ac_id, fit_ap_id = require_id(ac_id), require_id(fit_ap_id)
    task_id, session_id = require_id(task_id), require_id(session_id)
    after = 0 if after_ordinal is None else require_id(after_ordinal)
    if (domain not in ('tasks', 'history') or type(observation_kind) is not str
            or not 1 <= len(observation_kind) <= 64 or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError('invalid FIT-AP subject query')
    if domain not in site.domains:
        raise ValueError('FIT-AP subject domain unavailable')
    with site.transaction_guard():
        with closing(_open_static(site)) as static:
            static.execute('PRAGMA query_only=ON')
            static.execute('BEGIN')
            _require_scope(static, site.site_id, ac_id)
        with closing(site._open(domain)) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            if db.execute('SELECT site_id,domain,version FROM site_meta').fetchall() != [(site.site_id, domain, FIT_AP_SPLIT_SITE_VERSION)]:
                raise ValueError('FIT-AP subject store scope changed')
            _verify_fit_ap_subjects_for_site_schema(db, domain, version=site.site_schema)
            receipt = ',s.raw_receipt_sha256' if domain == 'history' else ''
            parent = 'collection_history_index' if domain == 'history' else 'collection_admissions'
            binding = (' AND p.raw_receipt_sha256=s.raw_receipt_sha256 AND p.site_id=' + str(site.site_id)
                       if domain == 'history' else '')
            # A failed/missing exact parent is corruption, never an empty success.
            invalid = db.execute(f'''SELECT 1 FROM collection_fit_ap_subjects s
                LEFT JOIN {parent} p ON p.task_id=s.task_id AND p.session_id=s.session_id{binding}
                WHERE s.ac_id=? AND s.fit_ap_id=? AND s.task_id=? AND s.session_id=?
                AND s.observation_kind=? AND p.task_id IS NULL LIMIT 1''',
                (ac_id, fit_ap_id, task_id, session_id, observation_kind)).fetchone()
            if invalid or (domain == 'tasks' and db.execute('''SELECT 1 FROM collection_fit_ap_subjects s
                    LEFT JOIN sessions p ON p.task_id=s.task_id AND p.session_id=s.session_id
                    WHERE s.ac_id=? AND s.fit_ap_id=? AND s.task_id=? AND s.session_id=?
                    AND s.observation_kind=? AND p.task_id IS NULL LIMIT 1''',
                    (ac_id, fit_ap_id, task_id, session_id, observation_kind)).fetchone()):
                raise ValueError('FIT-AP subject parent binding changed')
            rows = db.execute(f'''SELECT s.observation_ordinal{receipt}
                FROM collection_fit_ap_subjects s WHERE s.ac_id=? AND s.fit_ap_id=?
                AND s.task_id=? AND s.session_id=? AND s.observation_kind=? AND s.entity_kind='FIT_AP'
                AND s.observation_ordinal>? ORDER BY s.observation_ordinal LIMIT ?''',
                (ac_id, fit_ap_id, task_id, session_id, observation_kind, after, limit + 1)).fetchall()
    if not site.active():
        raise PermissionError('FIT-AP subject lease ended')
    more, rows = len(rows) > limit, rows[:limit]
    return dict(entity_kind='FIT_AP', ac_id=encode_id(ac_id), fit_ap_id=encode_id(fit_ap_id),
                domain=domain, task_id=encode_id(task_id), session_id=encode_id(session_id),
                observation_kind=observation_kind,
                items=[dict(observation_ordinal=encode_id(r[0]), **({'raw_receipt_sha256': r[1]} if domain == 'history' else {})) for r in rows],
                next_after_ordinal=encode_id(rows[-1][0]) if more else None)
