from __future__ import annotations

import json

from netconsole.core.startup_detailed_profile import (
    reset_startup_profile_for_tests,
    startup_profile,
)


def test_detailed_profile_is_opt_in_and_emits_jsonl(monkeypatch, capsys) -> None:
    monkeypatch.setenv("NETCONSOLE_STARTUP_DETAILED_PROFILE", "1")
    monkeypatch.setenv("NETCONSOLE_STARTUP_CORRELATION_ID", "phase-c-test-01")
    reset_startup_profile_for_tests()

    profiler = startup_profile()
    profiler.mark("test.mark", duration_ms=1.25, rows=3)
    with profiler.stage("test.stage", source="fixture"):
        pass

    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [event["status"] for event in events] == ["mark", "start", "complete"]
    assert all(event["correlation_id"] == "phase-c-test-01" for event in events)
    assert events[0]["duration_ms"] == 1.25
    assert events[0]["rows"] == 3


def test_detailed_profile_disabled_is_silent(monkeypatch, capsys) -> None:
    monkeypatch.delenv("NETCONSOLE_STARTUP_DETAILED_PROFILE", raising=False)
    reset_startup_profile_for_tests()

    startup_profile().mark("test.disabled")

    assert capsys.readouterr().out == ""
