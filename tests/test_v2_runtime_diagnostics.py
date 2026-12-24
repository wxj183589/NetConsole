"""Actual formal runtime routes emit bounded metadata only; no real data or device."""
from contextlib import contextmanager
from threading import Event
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.desktop_session import DesktopSessionMiddleware, DESKTOP_SESSION_HEADER
from netconsole.backend.v2_runtime_diagnostics import install_runtime_request_diagnostics
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa:F401
from test_v2_product_runtime_optical import ordinary  # noqa:F401


def test_actual_product_catalog_diagnostic_scope_and_redaction(ordinary,monkeypatch):
    from netconsole.backend import v2_persistent_catalog as product
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    @contextmanager
    def live_scope(enrollment,**kwargs):
        site=_ReadOnlySite(ordinary.site.directory,ordinary.site.site_id,Event(),domains=("static",))
        try: yield site
        finally: site.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    params={"site_id":str(ordinary.site.site_id),"requested_launch_id":ordinary.launch}
    diagnostic="/api/v2/integer/diagnostics/requests"
    devices="/api/v2/integer/catalog/devices"
    with product.open_v2_persistent_catalog(ordinary.runtime.enrollment,session_token="b"*32,
        launch_id=ordinary.launch,live_static_enrollment=ordinary.runtime.live_static_enrollment,
        runtime_admission=ordinary.runtime) as app, TestClient(app) as client:
        assert client.get(diagnostic,params=params).status_code==401
        assert client.get(diagnostic,params=params|{"site_id":"999"},headers=headers).status_code==409
        assert client.get(diagnostic,params=params|{"leak":"SECRET_QUERY"},headers=headers).status_code==400
        assert client.get(devices,params={"site_id":params["site_id"],"name":"SECRET_NAME"},headers=headers).status_code==200
        assert client.get(devices+"/999999",params={"site_id":params["site_id"]},headers=headers).status_code==404
        result=client.get(diagnostic,params=params,headers=headers)
        assert result.status_code==200 and result.headers["cache-control"]=="no-store",result.text
        snapshot=result.json()
        assert snapshot["retention"]=="CURRENT_LAUNCH_BOUNDED" and snapshot["runtime_kind"]=="PRODUCT"
        assert [item["route_template"] for item in snapshot["items"]]==[devices+"/{device_id}",devices]
        assert [item["http_status"] for item in snapshot["items"]]==[404,200]
        assert all(item["completed"] for item in snapshot["items"])
        assert all(secret not in result.text for secret in ["SECRET_QUERY","SECRET_NAME","999999","b"*32])
        assert client.get(diagnostic,params=params,headers=headers).json()==snapshot


def test_bounded_auth_metadata_journal_evicts_and_never_reads_body_or_actual_path():
    class Site:
        site_id=3
        def active(self):return True
    app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="a"*32)
    install_runtime_request_diagnostics(app,Site(),"d"*32)
    @app.post("/api/v2/integer/synthetic/{private}")
    def action(private:str):return {"private":private}
    params={"site_id":"3","requested_launch_id":"d"*32}; headers={DESKTOP_SESSION_HEADER:"a"*32}
    with TestClient(app) as client:
        for _ in range(205):
            assert client.post("/api/v2/integer/synthetic/PRIVATE_LITERAL?SECRET_QUERY=VALUE",headers=headers,content="SECRET_BODY").status_code==200
        assert client.post("/api/v2/integer/synthetic/UNAUTHENTICATED").status_code==401
        response=client.get("/api/v2/integer/diagnostics/requests",params=params,headers=headers)
        snapshot=response.json()
        assert snapshot["total_observed"]==205 and len(snapshot["items"])==snapshot["capacity"]==200
        assert snapshot["items"][0]["sequence"]==205 and snapshot["items"][-1]["sequence"]==6
        assert {item["route_template"] for item in snapshot["items"]}=={"/api/v2/integer/synthetic/{private}"}
        assert all(secret not in response.text for secret in ["SECRET_QUERY","SECRET_BODY","PRIVATE_LITERAL","UNAUTHENTICATED","a"*32])
