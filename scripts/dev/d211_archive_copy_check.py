"""Verify isolated copies of canonical D2.1.1 databases and report schema cohorts."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from d211_archive_inventory import CONTROL, PRIMARY, check_parents, checked_stat

CANONICAL = (
    'db/devices.db', 'db/tasks.db',
    'files/rail_transit/ground_unattended/index.sqlite',
    'files/rail_transit/mr_raw_mesh/catalog.sqlite',
    'files/rail_transit/online_mr/parsed/vehicle_mr_online.sqlite',
)
SUFFIXES = ('', '-wal', '-shm', '-journal')
BUSINESS = ('ping', 'syslog', 'event', 'snapshot', 'links', 'profile', 'session', 'sources')
RUNS = Path('D:/study/NetConsole-Workspace/test-data/NetConsole/_runs/d211-93ba2e00')


def fingerprint(path: Path) -> dict:
    info = checked_stat(path)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    after = checked_stat(path)
    if (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError(f'File changed during read: {path}')
    return {'size': info.st_size, 'mtime_ns': info.st_mtime_ns, 'sha256': digest}


def members(db: Path) -> dict:
    result = {}
    for suffix in SUFFIXES:
        path = db.with_name(db.name + suffix)
        try:
            checked_stat(path)
        except FileNotFoundError:
            if not suffix:
                raise
        else:
            result[suffix] = fingerprint(path)
    return result


def inspect_copy(source: Path, dest: Path, expected_bytes: int) -> dict:
    check_parents(source)
    before = members(source)
    if sum(f['size'] for f in before.values()) != expected_bytes:
        raise ValueError('Database family size differs from inventory')
    dest.parent.mkdir(parents=True, exist_ok=True)
    for suffix in before:
        with source.with_name(source.name + suffix).open('rb') as stream:
            with dest.with_name(dest.name + suffix).open('xb') as output:
                shutil.copyfileobj(stream, output, length=4 * 1024**2)
    copied = members(dest)
    if members(source) != before or any(
        (copy['size'], copy['sha256']) != (before[s]['size'], before[s]['sha256'])
        for s, copy in copied.items()
    ):
        raise ValueError('Source changed or isolated copy did not match')
    # Normal SQLite handling (including WAL recovery) only on the isolated copy.
    with closing(sqlite3.connect(dest)) as conn:
        conn.execute('PRAGMA query_only=ON')
        quality = [row[0] for row in conn.execute('PRAGMA quick_check')]
        if quality != ['ok']:
            raise ValueError(f'quick_check failed ({len(quality)} findings)')
        schema = conn.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name').fetchall()
        counts = {}
        versions = {}
        table_names = [name for kind, name, _, _ in schema if kind == 'table']
        for name in table_names:
            if any(word in name.casefold() for word in BUSINESS) and not name.startswith('sqlite_'):
                table = '"' + name.replace('"', '""') + '"'
                counts[name] = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
        if 'schema_metadata' in table_names:
            fields = {r[1] for r in conn.execute('PRAGMA table_info(schema_metadata)')}
            if {'key', 'value'} <= fields:
                versions = dict(conn.execute("SELECT key,value FROM schema_metadata WHERE key LIKE '%version%'"))
        return {
            'source_family': before, 'quick_check': 'ok', 'tables': table_names,
            'user_version': conn.execute('PRAGMA user_version').fetchone()[0],
            'schema_versions': versions, 'business_counts': counts,
            'schema_sha256': hashlib.sha256(json.dumps(schema).encode()).hexdigest(),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', choices=('canonical-v1', 'canonical-v2'))
    args = parser.parse_args()
    check_parents(RUNS)
    inventory = RUNS / 'inventory-v1/inventory.json'
    check_parents(inventory)
    sources = json.loads(inventory.read_text(encoding='utf-8'))
    jobs = []
    for label, rows in sources.items():
        for site in rows:
            root = PRIMARY / site['site'] if label == 'primary' else CONTROL
            for rel in CANONICAL:
                db = site['database_candidates'].get(rel)
                if db and db['sqlite_header']:
                    size = db['bytes'] + sum(site['sidecars'].get(rel + s, {}).get('bytes', 0) for s in SUFFIXES[1:])
                    jobs.append((root, rel, label, size))
    total = sum(size for _, _, _, size in jobs)
    disk = shutil.disk_usage(RUNS)
    if total > 23_000_000_000 or disk.free - total < max(80_000_000_000, disk.total * 0.15):
        raise ValueError(f'Insufficient copy budget: {total} bytes')
    output = RUNS / args.run_id
    output.mkdir()
    failures = 0
    with (output / 'schema.jsonl').open('x', encoding='utf-8') as evidence:
        for root, rel, label, size in jobs:
            result = {'source': label, 'site': root.name, 'path': rel}
            try:
                result.update(inspect_copy(root / rel, output / label / root.name / rel, size))
            except (OSError, sqlite3.Error, ValueError) as exc:
                failures += 1
                result['error'] = str(exc)
            print(json.dumps(result, ensure_ascii=False), file=evidence, flush=True)
            print(label, root.name, rel, 'FAIL' if 'error' in result else 'OK', flush=True)
    print(f'canonical={len(jobs)} failures={failures} source_family_bytes={total}')
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
