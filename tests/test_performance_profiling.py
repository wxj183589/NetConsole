from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from netconsole.core.performance_profiling import (
    begin_request_profile,
    current_request_profile,
    end_request_profile,
    profile_repository,
)
from netconsole.core.sqlite_utils import connect_sqlite


def test_request_profile_collects_sql_and_repository_duration(tmp_path: Path) -> None:
    profile, token = begin_request_profile("request-1", "GET", "/api/example")
    try:
        with profile_repository("example.list"):
            with connect_sqlite(tmp_path / "profile.sqlite") as connection:
                connection.execute("CREATE TABLE values_table (value INTEGER)")
                connection.executemany(
                    "INSERT INTO values_table(value) VALUES (?)",
                    [(1,), (2,)],
                )
                cursor = connection.cursor()
                assert cursor.execute("SELECT COUNT(*) FROM values_table").fetchone()[0] == 2
        assert current_request_profile() is profile
        # Connection PRAGMAs are intentionally included in request SQL cost.
        assert profile.sql_count >= 3
        assert profile.sql_ms >= 0
        assert profile.repository_ms >= 0
        assert "example.list" in profile.repository_calls
    finally:
        end_request_profile(token)
    assert current_request_profile() is None


def test_sql_errors_are_still_counted_and_propagated(tmp_path: Path) -> None:
    profile, token = begin_request_profile("request-2", "GET", "/api/example")
    try:
        with connect_sqlite(tmp_path / "profile.sqlite") as connection:
            try:
                connection.execute("SELECT * FROM missing_table")
            except sqlite3.OperationalError as exc:
                assert "missing_table" in str(exc)
            else:
                raise AssertionError("missing table query must fail")
        assert profile.sql_count >= 1
    finally:
        end_request_profile(token)


def test_connect_sqlite_context_commits_and_closes_connection(tmp_path: Path) -> None:
    path = tmp_path / "commit.sqlite"
    connection = connect_sqlite(path)
    with connection:
        connection.execute("CREATE TABLE values_table (value INTEGER)")
        connection.execute("INSERT INTO values_table(value) VALUES (1)")

    with closing(sqlite3.connect(path)) as check:
        assert check.execute("SELECT value FROM values_table").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


def test_connect_sqlite_context_rolls_back_and_closes_after_failure(tmp_path: Path) -> None:
    path = tmp_path / "rollback.sqlite"
    with closing(sqlite3.connect(path)) as setup:
        setup.execute("CREATE TABLE values_table (value INTEGER)")
        setup.commit()
    connection = connect_sqlite(path)
    with pytest.raises(RuntimeError, match="abort transaction"):
        with connection:
            connection.execute("INSERT INTO values_table(value) VALUES (1)")
            raise RuntimeError("abort transaction")

    with closing(sqlite3.connect(path)) as check:
        assert check.execute("SELECT COUNT(*) FROM values_table").fetchone()[0] == 0
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


def test_repeated_connect_sqlite_contexts_close_independently(tmp_path: Path) -> None:
    path = tmp_path / "repeated.sqlite"
    for value in range(8):
        connection = connect_sqlite(path)
        with connection:
            connection.execute("CREATE TABLE IF NOT EXISTS values_table (value INTEGER)")
            connection.execute("INSERT INTO values_table(value) VALUES (?)", (value,))
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    with closing(sqlite3.connect(path)) as check:
        assert check.execute("SELECT COUNT(*) FROM values_table").fetchone()[0] == 8
