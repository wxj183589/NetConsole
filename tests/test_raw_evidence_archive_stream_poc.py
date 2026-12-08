import errno
import gzip
import io
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts.dev import raw_evidence_archive_stream_poc as stream
from scripts.dev.raw_evidence_archive_poc import SOURCES, fixture_evidence

METADATA = {
    "site": "A",
    "origin": "train-001",
    "source": "mr",
    "parser": "fixture/1",
    "started": 10,
    "ended": 20,
    "first_seq": 1,
    "last_seq": 1,
}


def replay(root, site, source, start=0, end=100):
    output = io.BytesIO()
    stream.replay(root, site=site, source=source, started=start, ended=end, sink=output)
    return output.getvalue()


def test_five_sources_rotation_and_site_time_replay(tmp_path):
    fixtures = fixture_evidence()
    for source in SOURCES:
        records = ((i, i * 10, fixtures[source]) for i in range(3))
        segments = list(
            stream.write_segments(
                tmp_path,
                records,
                site="A",
                origin="1",
                source=source,
                parser="fixture/1",
                codec="deflate",
                limit=2,
            )
        )
        assert len(segments) == 2
        assert replay(tmp_path, "A", source) == fixtures[source] * 3
        assert replay(tmp_path, "A", source, 20, 21) == fixtures[source]
        assert replay(tmp_path, "B", source) == b""
    with sqlite3.connect(tmp_path / "stream_index.sqlite") as db:
        assert db.execute(
            "SELECT COUNT(*) FROM segments WHERE status='READY'"
        ).fetchone() == (10,)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_large_stream_and_gzip_verbatim(tmp_path):
    chunk = b"A" * stream.CHUNK_SIZE
    stream.publish(
        tmp_path, (chunk for _ in range(512)), metadata=METADATA, codec="deflate"
    )

    class Count:
        size = 0

        def write(self, data):
            assert len(data) <= stream.CHUNK_SIZE
            self.size += len(data)

    sink = Count()
    assert (
        stream.replay(tmp_path, site="A", source="mr", started=10, ended=20, sink=sink)
        == 1
    )
    assert sink.size == 32 * 1024 * 1024
    gzip_file = tmp_path / "existing.gz"
    gzip_file.write_bytes(gzip.compress(b"original evidence", mtime=0))
    stream.preserve_gzip(tmp_path, gzip_file, metadata={**METADATA, "site": "B"})
    assert replay(tmp_path, "B", "mr") == gzip_file.read_bytes()


@pytest.mark.parametrize("cut", ["writing", "published"])
def test_real_process_kill_and_restart(tmp_path, cut):
    child = r"""
import sys,time
from pathlib import Path
from scripts.dev.raw_evidence_archive_stream_poc import publish
root = Path(sys.argv[1])
def pause():
    (root / "waiting").touch()
    time.sleep(120)
def chunks():
    yield b"known original"
    if sys.argv[2] == "writing":
        pause()
publish(root, chunks(), metadata=dict(site="A",origin="train",source="mr",started=10,ended=20,
        first_seq=1,last_seq=1,parser="fixture/1"), codec="deflate",
        checkpoint=pause if sys.argv[2] == "published" else None)
"""
    repository = Path(__file__).resolve().parents[1]
    process = subprocess.Popen(
        [sys.executable, "-c", child, str(tmp_path), cut], cwd=repository
    )
    try:
        until = time.monotonic() + 8
        while not (tmp_path / "waiting").exists() and time.monotonic() < until:
            time.sleep(0.025)
        assert (tmp_path / "waiting").exists()
    finally:
        process.kill()
        process.wait(timeout=8)
    assert list(tmp_path.glob("*.part"))
    if cut == "published":
        assert stream.recover(tmp_path) == 1
        assert stream.recover(tmp_path) == 1
        assert replay(tmp_path, "A", "mr") == b"known original"
    else:
        assert stream.recover(tmp_path) == 0
        assert replay(tmp_path, "A", "mr") == b""


def test_enospc_before_publication_preserves_acknowledged_segment(
    tmp_path, monkeypatch
):
    prior = stream.publish(tmp_path, [b"confirmed"], metadata=METADATA, codec="deflate")

    def space_exhausted(*_args):
        raise OSError(errno.ENOSPC, "disk full")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", space_exhausted)
        with pytest.raises(OSError, match="disk full"):
            stream.publish(
                tmp_path, [b"not acknowledged"], metadata=METADATA, codec="deflate"
            )
    assert [path.stem for path in tmp_path.glob("*.segment")] == [prior]
    assert not list(tmp_path.glob("*.part"))
    assert stream.recover(tmp_path) == 1
    assert replay(tmp_path, "A", "mr") == b"confirmed"


def test_recovery_rejects_missing_or_damaged_file(tmp_path):
    segment = stream.publish(
        tmp_path, [b"confirmed"], metadata=METADATA, codec="deflate"
    )
    path = tmp_path / f"{segment}.segment"
    path.rename(path.with_suffix(".missing"))
    with pytest.raises(FileNotFoundError, match="indexed archive missing"):
        stream.recover(tmp_path)
    path.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="SHA-256"):
        stream.recover(tmp_path)
    with pytest.raises(ValueError, match="SHA-256"):
        replay(tmp_path, "A", "mr")


def test_failed_index_commit_leaves_recoverable_segment(tmp_path, monkeypatch):
    register = stream._register

    def reject_transaction(connection, row):
        register(connection, row)
        raise sqlite3.OperationalError("simulated commit failure")

    with monkeypatch.context() as patch:
        patch.setattr(stream, "_register", reject_transaction)
        with pytest.raises(sqlite3.OperationalError):
            stream.publish(
                tmp_path, [b"recover me"], metadata=METADATA, codec="deflate"
            )
    with sqlite3.connect(tmp_path / "stream_index.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM segments").fetchone() == (0,)
    assert stream.recover(tmp_path) == 1
    assert replay(tmp_path, "A", "mr") == b"recover me"


def test_missing_index_requires_recovery_before_replay(tmp_path):
    stream.publish(tmp_path, [b"confirmed"], metadata=METADATA, codec="deflate")
    database = tmp_path / "stream_index.sqlite"
    database.rename(database.with_suffix(".offline"))
    with pytest.raises(sqlite3.OperationalError):
        replay(tmp_path, "A", "mr")
    assert stream.recover(tmp_path) == 1
    assert replay(tmp_path, "A", "mr") == b"confirmed"


def test_sqlite_page_limit_returns_full_and_preserves_orphan_for_recovery(
    tmp_path, monkeypatch
):
    stream.publish(tmp_path, [b"confirmed"], metadata=METADATA, codec="deflate")
    open_index = stream._index

    def limited_index(directory):
        connection = open_index(directory)
        (pages,) = connection.execute("PRAGMA page_count").fetchone()
        connection.execute(f"PRAGMA max_page_count={pages}")
        return connection

    metadata = {**METADATA, "origin": "B" * 32768, "first_seq": 2, "last_seq": 2}
    with monkeypatch.context() as patch:
        patch.setattr(stream, "_index", limited_index)
        with pytest.raises(sqlite3.OperationalError) as failure:
            stream.publish(
                tmp_path, [b"recover me"], metadata=metadata, codec="deflate"
            )
    assert failure.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    assert replay(tmp_path, "A", "mr") == b"confirmed"
    assert stream.recover(tmp_path) == 2
    assert replay(tmp_path, "A", "mr") == b"recover meconfirmed"


def test_stream_rolls_at_size_and_time_and_checks_sequence_across_segments(tmp_path):
    options = dict(
        site="A",
        origin="1",
        source="mr",
        parser="v1",
        codec="deflate",
        limit=10,
        max_bytes=3,
        max_seconds=5,
    )
    rows = [(0, 0, b"aa"), (1, 1, b"bb"), (2, 6, b"c"), (3, 7, b"d")]
    assert len(list(stream.write_segments(tmp_path, rows, **options))) == 3
    assert replay(tmp_path, "A", "mr") == b"aabbcd"
    with pytest.raises(ValueError, match="contiguous"):
        list(
            stream.write_segments(
                tmp_path,
                [(0, 0, b"a"), (2, 1, b"b")],
                **{**options, "site": "B", "limit": 1},
            )
        )
