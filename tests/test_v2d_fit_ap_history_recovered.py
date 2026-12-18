"""Product HTTP proof for the recovered, opt-in FIT-AP history reader."""

from collections import Counter
from hashlib import file_digest
from pathlib import Path
import socket

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.runtime_mode import RuntimeMode
from tests.support.ac_management_web_fixture import build_ac_management_fixture


def _digest(db: Path):
    files = (db, db.with_name(db.name + "-wal"))
    result = []
    for item in files:
        if item.is_file():
            with item.open("rb") as handle:
                result.append((item.stat().st_mtime_ns, file_digest(handle, "sha256").hexdigest()))
        else:
            result.append(None)
    return result


def test_existing_history_api_is_byte_identical_with_one_target_projection(tmp_path, monkeypatch):
    def no_network(*_args, **_kwargs):
        pytest.fail("isolated history test must not use networks or devices")

    for name in ("bind", "connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path))
    paths, db, _ = build_ac_management_fixture(tmp_path)
    stamp = "2025-01-02T00:00:00+00:00"
    with Database(db).connect() as conn:
        conn.executemany(
            "INSERT INTO ac_fit_ap_resources(ac_device_uuid,ap_uuid,ap_name,ap_ip,ap_mac,model,state,site,collected_at,updated_at) "
            "VALUES ('ac-1',?,?,?,?,'WA-Test','Run','Fixture',?,?)",
            [(f"recovered-ap-{i}", f"Fixture {i}", f"192.0.2.{100+i}", f"0201-0000-{i:04x}", stamp, stamp)
             for i in range(40)],
        )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    with pytest.raises(ValueError, match="requires the TEST product factory"):
        create_app(RuntimeMode.SERVER, paths=paths, ac_history_single_ap_reader=True)
    common = dict(paths=paths, frontend_dist=tmp_path / "absent-dist")
    old = create_app(RuntimeMode.TEST, **common)
    new = create_app(RuntimeMode.TEST, **common, ac_history_single_ap_reader=True)
    before = _digest(db)
    counters = Counter()
    for label, app in (("old", old), ("new", new)):
        svc = app.state.ac_management_query_service
        original = svc._ap_dto

        def counted(*args, _label=label, _original=original, **kwargs):
            counters[_label] += 1
            return _original(*args, **kwargs)

        monkeypatch.setattr(svc, "_ap_dto", counted)
    with_clients = TestClient(old), TestClient(new)

    def compare(device, kind, expect, **params):
        path = f"/api/ac-management/aps/{device}/history/{kind}"
        answers = [client.get(path, params=params) for client in with_clients]
        assert [r.status_code for r in answers] == [expect, expect], [r.text for r in answers]
        assert answers[0].content == answers[1].content
        return answers[0]

    compare("ap-online", "optical", 200, expected_site_id="demo")
    assert counters["new"] == 1 and counters["old"] > 40
    compare("ap-online", "radio", 200, expected_site_id="demo", page_size=100)
    compare("ap-online", "lldp", 200, expected_site_id="demo")
    compare("AP-Online", "optical", 404, expected_site_id="demo")
    compare("ap-online", "optical", 409, expected_site_id="other-site")
    assert _digest(db) == before
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "different"))
    refused = with_clients[1].get("/api/ac-management/aps/ap-online/history/optical")
    assert refused.status_code == 422 and "isolated TEST authority" in refused.text


def test_exact_identity_precedence_is_not_name_aliasing():
    from netconsole.services.ac.query_service import AcManagementQueryService

    identify = AcManagementQueryService._ap_identity_id
    assert identify({"ap_uuid": "ABC", "id": 7, "ap_name": "ap"}) == "ABC"
    assert identify({"ap_uuid": "", "id": 7, "ap_name": "ap"}) == "unauth-7"
    assert identify({"ap_uuid": None, "id": None}) == "unauth-unknown"
