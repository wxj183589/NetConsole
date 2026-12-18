"""The Desktop MR database summary exposes its existing structured states over HTTP."""
from __future__ import annotations

from hashlib import sha256

import pytest

from tests.test_online_mr_web_contract import (
    _mark_online_mr_parsed_ready,
    _online_mr_session,
)
from tests.test_site_storage_api import _client


@pytest.mark.parametrize("state", ["missing", "ready"])
def test_online_mr_database_summary_http_keeps_query_dto_and_source_bytes(
    tmp_path, monkeypatch, state,
):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.delenv("NETCONSOLE_ACTIVE_SITE_ID", raising=False)
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    with _client(tmp_path) as client:
        paths = client.app.state.paths
        assert paths.data_environment.mode.value == "test"
        assert paths.data_root.is_relative_to(tmp_path)
        session_id = f"d30-summary-{state}"
        session = _online_mr_session(paths, session_id)
        if state == "ready":
            _mark_online_mr_parsed_ready(session, session_id)

        def sources():
            return {
                path.relative_to(session): sha256(path.read_bytes()).hexdigest()
                for path in session.rglob("*")
                if path.is_file()
            }

        before = sources()
        query = client.app.state.online_mr_query_service
        expected = query.get_database_summary("demo", session_id)
        assert expected.status == state
        response = client.get(f"/api/online-mr/sessions/{session_id}/database-summary")
        assert response.status_code == 200, response.text
        assert response.json() == {"ok": True, "data": expected.model_dump(mode="json")}
        assert sources() == before
