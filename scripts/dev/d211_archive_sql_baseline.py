"""Measure read-only Ground archive SQL on three verified D2.1.1 copies."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from statistics import median
from time import perf_counter

from d211_archive_copy_check import RUNS, fingerprint
from d211_archive_inventory import check_parents

GROUND = 'files/rail_transit/ground_unattended/index.sqlite'
SITES = ('hzl10', '宁波地铁12号线', 'hzdt-09')
REPEAT = 20
PING_WINDOW = '''
    SELECT bucket_start, SUM(success_count), SUM(loss_count)
    FROM ground_unattended_ping_summaries
    WHERE site_id=? AND bucket_kind='1m'
      AND julianday(bucket_end)>=julianday(?, '-1 hour')
      AND julianday(bucket_start)<=julianday(?)
    GROUP BY bucket_start ORDER BY bucket_start
'''
RANGE = '''
    SELECT MIN(bucket_start), MAX(bucket_start)
    FROM ground_unattended_ping_summaries WHERE site_id=?
'''


def measure(db, sql, params):
    samples = []
    for index in range(REPEAT + 1):
        started = perf_counter()
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
            rows = conn.execute(sql, params).fetchall()
        elapsed = (perf_counter() - started) * 1000
        if index:
            samples.append(elapsed)
    return {'rows': len(rows), 'p50_ms': round(median(samples), 3),
            'p95_ms': round(sorted(samples)[math.ceil(0.95 * REPEAT) - 1], 3)}


def main():
    root = RUNS / 'canonical-v1'
    check_parents(root / 'schema.jsonl')
    receipts = [json.loads(line) for line in (root / 'schema.jsonl').read_text(encoding='utf-8').splitlines()]
    for site in SITES:
        receipt, = [row for row in receipts if (row['source'], row['site'], row['path']) == ('primary', site, GROUND)]
        if receipt.get('quick_check') != 'ok' or any(
            row['size'] for suffix, row in receipt['source_family'].items() if suffix in ('-wal', '-journal')
        ):
            raise ValueError(f'Not verified for immutable read: {site}')
        db = root / 'primary' / site / GROUND
        check_parents(db)
        if fingerprint(db)['sha256'] != receipt['source_family']['']['sha256']:
            raise ValueError(f'Copy diverged: {site}')
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
            groups = conn.execute('''SELECT site_id, COUNT(*), MIN(bucket_start), MAX(bucket_start)
                FROM ground_unattended_ping_summaries GROUP BY site_id''').fetchall()
            key, count, low, high = max(groups, key=lambda row: row[1])
            anchor, = conn.execute('''SELECT MAX(bucket_start) FROM ground_unattended_ping_summaries
                WHERE site_id=? AND bucket_kind='1m' ''', (key,)).fetchone()
            if not anchor:
                raise ValueError(f'No 1m records: {site}')
            plan = conn.execute('EXPLAIN QUERY PLAN ' + PING_WINDOW, (key, anchor, anchor)).fetchall()
        out = {'site': site, 'records': count, 'min': low, 'max': high, 'anchor': anchor,
               'range': measure(db, RANGE, (key,)), 'one_hour_1m': measure(db, PING_WINDOW, (key, anchor, anchor)),
               'window_plan': [row[3] for row in plan]}
        if not out['one_hour_1m']['rows']:
            raise ValueError(f'Empty 1m window: {site}')
        print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
