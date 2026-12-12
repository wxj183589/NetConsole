"""Inventory the two authorized D2.1.1 archives without opening SQLite on source.

This diagnostic emits file metadata and SQLite candidates, not Raw contents or
business records. Only the first 16 bytes of database candidates are read.
"""

from __future__ import annotations

import argparse
import json
import stat
from collections import Counter
from pathlib import Path


PRIMARY = Path('D:/NetConsoleData.pre-1.5.24-20261209/sites')
CONTROL = Path('D:/NetConsoleData-Backup-1.5.23-20261208-2220/sites/hzl10')
SQLITE_HEADER = b'SQLite format 3\x00'


def checked_stat(path: Path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError(f'Reparse point refused: {path}')
    return info


def check_parents(path: Path) -> None:
    for component in [*reversed(path.parents), path]:
        checked_stat(component)


def inventory(site: Path) -> dict:
    extensions: Counter = Counter()
    volumes: Counter = Counter()
    databases = {}
    sidecars = {}
    todo = [site]
    while todo:
        directory = todo.pop()
        for path in directory.iterdir():
            info = checked_stat(path)
            if stat.S_ISDIR(info.st_mode):
                todo.append(path)
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f'Unexpected file type: {path}')
            rel = path.relative_to(site).as_posix()
            ext = path.suffix.casefold() or '<none>'
            extensions[ext] += 1
            volumes[ext] += info.st_size
            name = path.name.casefold()
            metadata = {'bytes': info.st_size, 'mtime_ns': info.st_mtime_ns}
            if name.endswith(('-wal', '-shm', '-journal')):
                sidecars[rel] = metadata
            elif ext in {'.db', '.sqlite', '.sqlite3', '.db3'} or any(
                marker in name for marker in ('.sqlite.', '.db.', '.sqlite3.')
            ):
                with path.open('rb') as stream:
                    header = stream.read(len(SQLITE_HEADER))
                databases[rel] = {**metadata, 'sqlite_header': header == SQLITE_HEADER}
    return {
        'site': site.name,
        'files': sum(extensions.values()),
        'bytes': sum(volumes.values()),
        'extensions': {ext: {'files': n, 'bytes': volumes[ext]} for ext, n in extensions.items()},
        'database_candidates': databases,
        'sidecars': sidecars,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--summary', action='store_true', help='Print one summary row per site')
    args = parser.parse_args()
    check_parents(PRIMARY)
    check_parents(CONTROL)
    sites = sorted(p for p in PRIMARY.iterdir() if stat.S_ISDIR(checked_stat(p).st_mode))
    if len(sites) != 9:
        raise ValueError(f'Expected nine primary sites, found {len(sites)}')
    sources = {'primary': [inventory(p) for p in sites], 'control': [inventory(CONTROL)]}
    if args.summary:
        for label, rows in sources.items():
            for row in rows:
                dbs = row['database_candidates']
                print(label, row['site'], row['files'], row['bytes'], len(dbs),
                      sum(d['sqlite_header'] for d in dbs.values()), len(row['sidecars']))
    else:
        print(json.dumps(sources, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
