"""Per-statement SQLite read accounting (bytes via /proc/thread-self/io rchar)."""
import atexit, json, os, re, sqlite3, threading, time
from pathlib import Path

_stats: dict[str, list] = {}
_lock = threading.Lock()
_local = threading.local()

def _rchar() -> tuple[int, int]:
    fd = getattr(_local, "fd", None)
    if fd is None:
        fd = _local.fd = os.open("/proc/thread-self/io", os.O_RDONLY)
    data = os.pread(fd, 512, 0)
    return int(data.split(b"\n", 1)[0].split()[1]), len(data)

def _key(sql) -> str:
    return re.sub(r"\s+", " ", str(sql)).strip()[:6000]

def _measure(key, fn, *args):
    before, size = _rchar()
    started = time.perf_counter()
    try:
        return fn(*args)
    finally:
        elapsed = time.perf_counter() - started
        after, _ = _rchar()
        delta = max(0, after - before - size)
        with _lock:
            slot = _stats.setdefault(key, [0, 0, 0.0])
            slot[1] += delta
            slot[2] += elapsed

def install(module) -> None:
    base_cursor = module.ProfilingCursor
    base_connection = module.ProfilingConnection

    class MeterCursor(base_cursor):
        _sql = "?"
        def execute(self, sql, parameters=(), /):
            self._sql = _key(sql)
            with _lock:
                _stats.setdefault(self._sql, [0, 0, 0.0])[0] += 1
            return _measure(self._sql, super().execute, sql, parameters)
        def executemany(self, sql, seq, /):
            self._sql = _key(sql)
            with _lock:
                _stats.setdefault(self._sql, [0, 0, 0.0])[0] += 1
            return _measure(self._sql, super().executemany, sql, seq)
        def fetchone(self):
            return _measure(self._sql, super().fetchone)
        def fetchmany(self, size=None):
            return _measure(self._sql, super().fetchmany, size or self.arraysize)
        def fetchall(self):
            return _measure(self._sql, super().fetchall)
        def __next__(self):
            return _measure(self._sql, super().__next__)

    class MeterConnection(base_connection):
        def cursor(self, factory=MeterCursor):
            return super().cursor(factory)
        def execute(self, sql, parameters=(), /):
            cur = self.cursor()
            cur.execute(sql, parameters)
            return cur
        def executemany(self, sql, seq, /):
            cur = self.cursor()
            cur.executemany(sql, seq)
            return cur
        def commit(self):
            return _measure("<commit>", super().commit)
        def close(self):
            return _measure("<close>", super().close)

    module.ProfilingCursor = MeterCursor
    module.ProfilingConnection = MeterConnection

def _dump() -> None:
    target = os.environ.get("NC_SQLSTATS")
    if not target or not _stats:
        return
    Path(target).mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        total = int(Path("/proc/self/io").read_text().split()[1])
    except OSError:
        pass
    (Path(target) / f"sql-{os.getpid()}.json").write_text(json.dumps(
        {"pid": os.getpid(), "process_rchar": total, "statements": _stats}, ensure_ascii=False))

atexit.register(_dump)
