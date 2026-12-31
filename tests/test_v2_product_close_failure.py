"""Real Product shutdown+EOF with released Syslog resources and failed archive."""
from contextlib import closing
import json
import os
from queue import Empty
import socket
import subprocess
import sys
from textwrap import dedent
from time import monotonic, sleep

import pytest

from netconsole.repositories.v2_integer_foundation import initialize_integer_site, PersistentIntegerSite
from test_v2_device_replacement_publication_recovery import _CHILD, _call, _native_publication_product
from test_v2_product_quick_ping_native_control import control_temp  # noqa: F401
from test_v2_product_runtime_syslog import _port


_SETUP = dedent("""
    from contextlib import contextmanager
    from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as syslog

    if mode == 'archive-failed':
        def fail_archive(*args, **kwargs):
            raise ValueError('synthetic durable Syslog archive failure')
        syslog.publish_closed_syslog_history = fail_archive
        syslog.publish_closed_syslog_history_group = fail_archive

    @contextmanager
    def observed_app(enrollment, **kwargs):
        runtime = kwargs['runtime_admission']
        runtime.register_local_source(1, 1)
        with open_v2_persistent_catalog(enrollment, **kwargs) as app:
            probe = app.state.probe_owned_shutdown
            def observed_probe():
                result = probe()
                arm.with_name('shutdown-result').write_text(result, encoding='utf-8')
                return result
            app.state.probe_owned_shutdown = observed_probe
            yield app
""")


@pytest.mark.skipif(os.name != 'nt', reason='requires native Windows Product CONTROL')
@pytest.mark.parametrize('archive_failed', [False, True], ids=['normal', 'archive-failed'])
@pytest.mark.parametrize('dual_protocol', [False, True], ids=['udp', 'tcp-udp'])
def test_product_shutdown_reports_syslog_archive_failure(
    control_temp, tmp_path, archive_failed, dual_protocol, record_property,  # noqa: F811
):
    root = tmp_path / 'source'
    root.mkdir()
    source = initialize_integer_site(root, 1)
    line = source.register_organization('Synthetic line', 'line')
    source.register_site_profile('Synthetic close failure', line)
    device = source.register_device('Synthetic switch', kind='switch')
    assert source.register_management_address(device, 'PRIMARY', '192.0.2.33') == 1
    port = _port()
    source.set_syslog_settings(bind_address='127.0.0.1', port=port, tcp_enabled=dual_protocol, udp_enabled=True)
    child_source = _CHILD.replace('raise SystemExit(managed.serve_from_parent(',
                                  _SETUP + '\nraise SystemExit(managed.serve_from_parent(').replace(
                                      'sys.stdin, sys.stdout, fixed_operator_directory=',
                                      'sys.stdin, sys.stdout, app_owner=observed_app, fixed_operator_directory=')
    start, arm, receipt, selection = _native_publication_product(
        control_temp, snapshot=source._export_complete_static_snapshot(),
        child_source=child_source, executable=sys._base_executable,
    )
    site = PersistentIntegerSite(receipt().root, 1)
    payload = b'<34>Dec 31 12:00:00 synthetic-close fixture'
    tcp_payload = b'<34>Dec 31 12:00:00 synthetic-close TCP fixture'
    with start('archive-failed' if archive_failed else 'current') as (child, announced, events):
        assert announced['event'] == 'listening', announced
        query = f'?site_id=1&launch_id={announced["launch_id"]}'
        code, reopened = _call(announced, 'POST', '/api/v2/integer/syslog/reopen' + query)
        assert code == 200, reopened
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(payload, ('127.0.0.1', port))
        if dual_protocol:
            with socket.create_connection(('127.0.0.1', port), timeout=2) as sender:
                sender.sendall(str(len(tcp_payload)).encode('ascii') + b' ' + tcp_payload)
        deadline = monotonic() + 10
        while True:
            code, status = _call(announced, 'GET', '/api/v2/integer/syslog/status' + query)
            assert code == 200, status
            if (status['traffic']['UDP']['raw_confirmed_records'] == 1
                    and (not dual_protocol or status['traffic']['TCP']['raw_confirmed_records'] == 1)):
                break
            assert monotonic() < deadline, status
            sleep(0.025)
        before_raw = {p: p.read_bytes() for p in (site.directory / 'raw').rglob('*.raw')}
        assert before_raw and any(payload in body for body in before_raw.values())
        if dual_protocol:
            assert any(tcp_payload in body for body in before_raw.values())
        child.stdin.write(json.dumps({'command': 'shutdown'}) + '\n')
        child.stdin.flush()
        child.stdin.close()
        exit_code = child.wait(timeout=20)
        frames = []
        while True:
            try:
                frames.append(events.get(timeout=0.2))
            except Empty:
                break
        result = arm.with_name('shutdown-result').read_text(encoding='utf-8')
        record_property('product_exit', json.dumps({'probe': result, 'exit_code': exit_code, 'frames': frames}))
        assert result == ('failed' if archive_failed else 'closed')
        assert all(path.read_bytes() == body for path, body in before_raw.items())
        with closing(site._open('tasks')) as db:
            tasks = db.execute('SELECT task_id,state FROM tasks ORDER BY task_id').fetchall()
            sessions = db.execute('SELECT session_id FROM sessions ORDER BY session_id').fetchall()
            assert tasks and sessions
        with closing(site._open('history')) as db:
            facts = db.execute('SELECT count(*) FROM syslog_facts').fetchone()[0]
        assert facts == (0 if archive_failed else 1 + int(dual_protocol))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as released:
            released.bind(('127.0.0.1', port))
        if dual_protocol:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as released_tcp:
                released_tcp.bind(('127.0.0.1', port))
        with socket.socket() as released_http:
            released_http.bind(('127.0.0.1', announced['port']))
        closed_proof = selection.location.directory / f'product-native-launch-{announced["launch_id"]}-closed.proof'
        assert closed_proof.exists() is (not archive_failed)
        assert (exit_code, frames) == ((1, [{'event': 'shutdown-unconfirmed'}]) if archive_failed
                                      else (0, [{'event': 'closed'}]))
        if dual_protocol:
            # A new interpreter reopens persisted evidence only after Product
            # exit. No live owner, listener, or in-memory projection is reused.
            cold_source = dedent('''
                from contextlib import closing
                from hashlib import sha256
                import json
                from pathlib import Path
                import sqlite3
                import sys
                folder = Path(sys.argv[1])
                result = {}
                for domain, query in (
                    ('tasks', 'SELECT task_id,session_id,outcome,raw_receipt_sha256,raw_locator '
                              'FROM collection_admissions ORDER BY task_id'),
                    ('history', 'SELECT task_id,session_id,outcome,raw_receipt_sha256,raw_locator '
                                'FROM collection_history_index ORDER BY task_id'),
                ):
                    with closing(sqlite3.connect((folder / (domain + '.sqlite3')).as_uri() + '?mode=ro', uri=True)) as db:
                        result[domain] = db.execute(query).fetchall()
                        if domain == 'history':
                            result['transports'] = db.execute(
                                'SELECT transport,count(*) FROM syslog_facts GROUP BY transport ORDER BY transport'
                            ).fetchall()
                result['raw'] = {str(p.relative_to(folder)): sha256(p.read_bytes()).hexdigest()
                                 for p in (folder / 'raw').rglob('*.raw')}
                print(json.dumps(result))
            ''')
            cold = subprocess.run([sys.executable, '-B', '-c', cold_source, str(site.directory)],
                                  check=True, capture_output=True, text=True, timeout=10)
            saved = json.loads(cold.stdout)
            from hashlib import sha256

            assert saved['raw'] == {str(p.relative_to(site.directory)): sha256(body).hexdigest()
                                    for p, body in before_raw.items()}
            assert saved['tasks'] and saved['tasks'] == saved['history']
            assert all(row[3] and row[4] for row in saved['tasks'])
            assert saved['transports'] == ([] if archive_failed else [['TCP', 1], ['UDP', 1]])
            record_property('cold_dual_protocol', json.dumps(saved, sort_keys=True))
