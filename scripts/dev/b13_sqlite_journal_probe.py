"""B13 synthetic SQLite DELETE/FULL vs WAL/FULL; never opens a product store."""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path

_FILE = "b13-journal.sqlite"
_MODES = ("DELETE", "WAL")
_SUFFIXES = ("", "-journal", "-wal", "-shm")


def _scope() -> Path:
    active = os.environ.get("NETCONSOLE_DATA_ROOT")
    if (
        platform.system() != "Linux"
        or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or not active
        or not Path(active).is_absolute()
    ):
        raise ValueError(
            "journal probe requires explicit Linux TEST/write denial/DataRoot"
        )
    base = safe_path(
        repository_workspace_root()
        / "test-data"
        / "NetConsole"
        / "_runs"
        / "v2-b13-journal"
    )
    active_path = Path(active).resolve()
    if active_path.is_relative_to(base) or base.is_relative_to(active_path):
        raise ValueError("journal probe overlaps active DataRoot")
    return base


def _connect(path: Path, access: str, *, initial=False):
    # All calls come from workers' exclusive tempfile-owned private directories.
    base = _scope()
    if (
        access not in {"ro", "rw"}
        or path != safe_path(path)
        or (
            path.name != _FILE
            or path.parent.parent != base
            or not path.parent.name.startswith("journal-")
        )
    ):
        raise ValueError("outside exact journal benchmark fixture")
    owner = path.parent.stat()
    if owner.st_uid != os.getuid() or owner.st_mode & 0o077:
        raise ValueError("benchmark directory is not private")
    for ext in _SUFFIXES:
        p = safe_path(Path(str(path) + ext))
        try:
            info = p.stat()
        except FileNotFoundError:
            continue
        if (
            initial
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
        ):
            raise ValueError("unsafe benchmark fixture family")
    if initial:
        # Reserve the exact file; all SQLite opens are then mode=rw (never rwc).
        os.close(
            os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        )
    con = sqlite3.connect(
        path.as_uri() + "?mode=" + access, uri=True, isolation_level=None, timeout=1
    )
    try:
        if access == "ro":
            con.execute("PRAGMA query_only=ON")
        else:
            con.execute("PRAGMA synchronous=FULL")
            con.execute("PRAGMA wal_autocheckpoint=0")
        return con
    except BaseException:
        con.close()
        raise


def _timed():
    return time.perf_counter_ns()


def _elapsed(start):
    return (_timed() - start) / 1e6


def _summary(samples):
    # Do not estimate quantiles from fewer than the tail resolution.
    return {
        "n": len(samples),
        **{
            f"p{q}": round(sorted(samples)[(len(samples) * q + 99) // 100 - 1], 4)
            if len(samples) >= minimum
            else None
            for q, minimum in ((50, 2), (95, 20), (99, 100))
        },
    }


def _row(number):
    return (number, number * 7 % 1009, sha256(str(number).encode("ascii")).hexdigest())


def _size(path, suffix):
    try:
        return Path(str(path) + suffix).stat().st_size
    except FileNotFoundError:
        return 0


def _sizes(path):
    return {_FILE + ext: _size(path, ext) for ext in _SUFFIXES}


@contextmanager
def _reader(path: Path, expected: int, hold_ms: int | None):
    ready, commit_start, release = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )
    failures = []

    def pin():
        try:
            with closing(_connect(path, "ro")) as db:
                db.execute("BEGIN")
                if db.execute("SELECT count(*) FROM fixture").fetchone() != (expected,):
                    raise ValueError("reader snapshot unexpectedly stale")
                ready.set()
                if hold_ms is not None:
                    if not commit_start.wait(5):
                        raise ValueError("writer failed to enter commit phase")
                    time.sleep(hold_ms / 1000)
                elif not release.wait(5):
                    raise ValueError("reader failed to release")
                if db.execute("SELECT count(*) FROM fixture").fetchone() != (expected,):
                    raise ValueError("reader snapshot changed across writer")
                db.execute("ROLLBACK")
        except Exception as exc:
            failures.append(exc)
            ready.set()

    thread = threading.Thread(target=pin, daemon=True)
    thread.start()
    try:
        if not ready.wait(5) or failures:
            raise ValueError("reader snapshot unavailable")
        yield commit_start
    finally:
        commit_start.set()
        release.set()
        thread.join(5)
        if thread.is_alive() or failures:
            raise ValueError("controlled reader failed") from (
                failures[0] if failures else None
            )


def _write(connection, path, begin, count, barrier, high):
    start = _timed()
    connection.execute("BEGIN IMMEDIATE")
    acquired = _elapsed(start)
    connection.executemany(
        "INSERT INTO fixture VALUES(?,?,?)",
        (_row(i) for i in range(begin, begin + count)),
    )
    for name, value in _sizes(path).items():
        high[name] = max(value, high[name])
    before_commit = _timed()
    if barrier is not None:
        barrier.set()
    connection.execute("COMMIT")
    commit = _elapsed(before_commit)
    wall = _elapsed(start)
    after = _sizes(path)
    for name, value in after.items():
        high[name] = max(high[name], value)
    return (acquired, commit, wall)


def _block_writer(path, db, repeats=12, timeout=20):
    waits = []
    with closing(_connect(path, "rw")) as contender:
        contender.execute(f"PRAGMA busy_timeout={timeout}")
        db.execute("BEGIN IMMEDIATE")
        try:
            for _ in range(repeats):
                start = _timed()
                try:
                    contender.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                        raise
                    waits.append(_elapsed(start))
                else:
                    contender.execute("ROLLBACK")
                    raise ValueError(
                        "contending write unexpectedly acquired reserved lock"
                    )
        finally:
            db.execute("ROLLBACK")
    return {
        "sqlite_busy_count": len(waits),
        "configured_timeout_ms": timeout,
        "wait_ms": _summary(waits),
    }


def _verify(db, count):
    actual = sha256()
    reference = sha256()
    stream = db.execute("SELECT id,value,tag FROM fixture ORDER BY id")
    seen = 0
    for ix, row in enumerate(stream, 1):
        expected = _row(ix)
        if row != expected:
            raise ValueError("row or field parity mismatch")
        for digest, item in ((actual, row), (reference, expected)):
            digest.update(
                json.dumps(item, separators=(",", ":")).encode("ascii") + b"\n"
            )
        seen = ix
    if seen != count or actual.digest() != reference.digest():
        raise ValueError("row count/hash parity mismatch")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity failure")
    return actual.hexdigest()


def _hard_exit(path, first, rows):
    # Called only after closing the worker's connections; no live SQLite FD inherited.
    child = os.fork()
    if child == 0:
        try:
            db = _connect(path, "rw")
            db.execute("BEGIN IMMEDIATE")
            db.executemany(
                "INSERT INTO fixture VALUES(?,?,?)",
                (_row(i) for i in range(first, first + rows)),
            )
            db.execute("COMMIT")
            db.execute("BEGIN IMMEDIATE")
            db.execute("PRAGMA cache_size=5")
            db.executemany(
                "INSERT INTO fixture VALUES(?,?,?)",
                (_row(i) for i in range(first + rows, first + rows * 2)),
            )
            os._exit(77)
        except BaseException:
            os._exit(78)
    _, status = os.waitpid(child, 0)
    if os.waitstatus_to_exitcode(status) != 77:
        raise ValueError("recovery child did not reach uncommitted tail")
    crash_family = _sizes(path)
    recovered_start = _timed()
    with closing(_connect(path, "rw")) as db:
        proof = _verify(db, first + rows - 1)
    return {
        "exit_code": 77,
        "kept_committed_rows": rows,
        "discarded_uncommitted_rows": rows,
        "verified_rows_sha256": proof,
        "family_bytes_after_exit_before_recovery": crash_family,
        "reopen_full_verify_ms": round(_elapsed(recovered_start), 4),
    }


def _worker(path, journal, rounds, batch, hold_ms):
    high = _sizes(path)
    metrics = {name: [] for name in ("idle", "overlap")}
    first = 1
    with closing(_connect(path, "rw", initial=True)) as db:
        if db.execute("PRAGMA journal_mode=" + journal).fetchone() != (
            journal.lower(),
        ):
            raise ValueError("SQLite refused requested journal mode")
        if db.execute("PRAGMA synchronous").fetchone() != (2,):
            raise ValueError("SQLite connection not FULL")
        db.execute(
            "CREATE TABLE fixture(id INTEGER PRIMARY KEY,value INTEGER NOT NULL,tag TEXT NOT NULL)"
        )
        db.execute("PRAGMA busy_timeout=500")
        cpu = time.process_time_ns()
        wall = _timed()
        for i in range(rounds):
            for state in ("idle", "overlap") if i % 2 == 0 else ("overlap", "idle"):
                if state == "overlap":
                    with _reader(path, first - 1, hold_ms) as barrier:
                        metrics[state].append(
                            _write(db, path, first, batch, barrier, high)
                        )
                else:
                    metrics[state].append(_write(db, path, first, batch, None, high))
                first += batch
        batch_wall = _elapsed(wall)
        batch_cpu = (time.process_time_ns() - cpu) / 1e6
        wait = _block_writer(path, db)
        proof = _verify(db, first - 1)
        checkpoint = None
        if journal == "WAL":
            db.execute("PRAGMA busy_timeout=20")
            with _reader(path, first - 1, None):
                start = _timed()
                busy = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                busy_ms = _elapsed(start)
                before = _size(path, "-wal")
            start = _timed()
            clean = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            clean_ms = _elapsed(start)
            reclaimed = _size(path, "-wal")
            if not (
                busy[0] == 1 and clean == (0, 0, 0) and reclaimed == 0 and before > 0
            ):
                raise ValueError("WAL did not demonstrate busy and successful reclaim")
            checkpoint = {
                "while_reader_busy_log_ckpt": busy,
                "while_reader_ms": round(busy_ms, 4),
                "after_release_busy_log_ckpt": clean,
                "after_release_ms": round(clean_ms, 4),
                "before_wal_bytes": before,
                "after_wal_bytes": reclaimed,
            }
    closed = _sizes(path)
    recovery = _hard_exit(path, first, batch)
    return {
        "journal_mode": journal,
        "synchronous": "FULL",
        "sqlite": sqlite3.sqlite_version,
        "committed_rows": first - 1,
        "rows_sha256": proof,
        "observed_family_high_water_bytes": high,
        "closed_family_bytes": closed,
        "write_phase_wall_ms": round(batch_wall, 4),
        "write_phase_process_cpu_ms": round(batch_cpu, 4),
        "worker_process_peak_rss_kib_excludes_recovery_child": resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss,
        "reader_hold_ms": hold_ms,
        "wal_auto_checkpoint_pages": 0 if journal == "WAL" else None,
        "checkpoint": checkpoint,
        "competing_write_begin": wait,
        "hard_exit": recovery,
        "write_phases": {
            name: {
                label: _summary([v[ix] for v in obs])
                for ix, label in enumerate(
                    ("begin_ms", "commit_ms_includes_wait_and_sync", "batch_ms")
                )
            }
            for name, obs in metrics.items()
        },
    }


def run(rounds, batch, hold_ms, worker=None):
    base = _scope()
    if not 2 <= rounds <= 250 or not 8 <= batch <= 256 or not 4 <= hold_ms <= 30:
        raise ValueError("outside bounded journal experiment scale")
    if worker is not None:
        if worker not in _MODES:
            raise ValueError("unsupported SQLite journal mode")
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base, prefix="journal-") as case:
            return _worker(Path(case) / _FILE, worker, rounds, batch, hold_ms)
    results = {}
    for name in _MODES:
        proc = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--worker",
                name,
                "--rounds",
                str(rounds),
                "--batch",
                str(batch),
                "--hold-ms",
                str(hold_ms),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=180,
        )
        results[name] = json.loads(proc.stdout)
    delete, wal = (results[name] for name in _MODES)
    if any(
        delete[field] != wal[field] for field in ("committed_rows", "rows_sha256")
    ) or (
        delete["hard_exit"]["verified_rows_sha256"]
        != wal["hard_exit"]["verified_rows_sha256"]
    ):
        raise ValueError("journal modes produced different evidence")
    return {
        "same_business_result": True,
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "rounds_per_phase": rounds,
        "batch_size": batch,
        "results": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=128)
    parser.add_argument("--batch", type=int, default=128)
    parser.add_argument("--hold-ms", type=int, default=12)
    parser.add_argument("--worker", choices=_MODES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    print(json.dumps(run(args.rounds, args.batch, args.hold_ms, args.worker), indent=2))
