"""Observe committed source changes through independent clients of a single Core."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing, contextmanager
from multiprocessing import get_context
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4
import socket

import httpx
import uvicorn

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.models.api.rail_ap_design import DesignAssociationRequest, DesignData
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.ap_design_repository import ApDesignRepository
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.services.ap_identity import ApIdentityMapService
from tests.test_rail_ap_design_repository import point, _publish


_TOKEN = "isolated-runtime-test-session"
_EXACT = "/api/rail-transit/infrastructure/ap-runtime-context/exact"


def _serve(paths, channel):
    app = create_app(RuntimeMode.DESKTOP, paths=paths, desktop_session_token=_TOKEN)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        while thread.is_alive() and not server.started:
            sleep(0.01)
        channel.send(sock.getsockname()[1])
        try:
            channel.recv()
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            app.state.rail_infrastructure_application_service.close_runtime_contexts()


@contextmanager
def _core(paths):
    ctx = get_context("spawn")
    with _server_process(ctx, paths) as url:
        with httpx.Client(base_url=url, headers={"X-NetConsole-Session": _TOKEN}, trust_env=False) as client:
            yield client


@contextmanager
def _server_process(ctx, paths):
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_serve, args=(paths, child))
    process.start()
    child.close()
    try:
        assert parent.poll(25), "Core startup timed out"
        yield f"http://127.0.0.1:{parent.recv()}"
    finally:
        if process.is_alive():
            parent.send("stop")
        parent.close()
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(5)
        assert process.exitcode == 0


def _observe(url, site, expected):
    start = monotonic()
    with httpx.Client(base_url=url, headers={"X-NetConsole-Session": _TOKEN}, trust_env=False) as client:
        query = {"kind": "serial", "value": "SER100", "site_id": site}
        while monotonic() - start < 9:
            response = client.get(_EXACT, params=query)
            response.raise_for_status()
            data = response.json()
            context = data["contexts"].get("ser100", {})
            values = {**context.get("identity", {}), **context}
            if data["status"] == "ready" and all(values.get(k) == v for k, v in expected.items()):
                return context, round((monotonic() - start) * 1000)
            sleep(0.04)
    raise AssertionError((expected, data))


def test_committed_runtime_changes_reach_independent_clients_and_survive_restart(tmp_path):
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    db = Database(paths.site_db_path("demo"))
    db.initialize()
    repo = AcRepository(db)
    resource = dict(ap_uuid="physical-ap", ap_name="AP-one", serial_number="SER100", ap_mac="0011-2233-4450")
    repo.replace_fit_ap_resources("ac-a", [resource])
    identity = ApIdentityMapService(db)
    identity.ensure_index("ac_resources")
    ap_id = repo.list_fit_ap_resources("ac-a")[0]["ap_uuid"]
    with closing(db.connect()) as conn, conn:
        conn.execute("INSERT INTO devices(device_uuid,name,device_type,primary_address,created_at,updated_at) "
                     "VALUES ('switch','Switch','SW','192.0.2.1','t','t')")
        conn.execute("INSERT OR REPLACE INTO schema_metadata(key,value,created_at,updated_at) "
                     "VALUES ('rail_organization_initialized_v1','device_groups','t','t')")
        conn.execute("INSERT INTO rail_infra_node(node_uid,node_type,code,official_name) "
                     "VALUES ('station','station','01','Station')")
        conn.execute("INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES ('station','switch')")
        conn.execute("INSERT INTO ap_extension_points(site_id,belong_type,station_id,station_name,ap_point_code,"
                     "raw_payload_json,created_at,updated_at) VALUES ('demo','__base_station__','base-a','Station',"
                     "'-',?, 't','t')", ('{"node_uid":"station","node_type":"station"}',))
    identity.ensure_index("fixture_initialized")
    timings = {}
    with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as observer:
        def verify(client, label, expected, site="demo"):
            url = str(client.base_url)
            remote = observer.submit(_observe, url, site, expected)
            first, elapsed = _observe(url, site, expected)
            second, remote_elapsed = remote.result(timeout=12)
            assert first == second
            timings[label] = max(elapsed, remote_elapsed)

        with _core(paths) as client:
            verify(client, "initial", {"ap_uuid": ap_id, "effective_ap_name": "AP-one"})
            resource.update(ap_uuid=ap_id, ap_name="AP-two")
            repo.replace_fit_ap_resources("ac-a", [resource])
            identity.ensure_index("ac_resources")
            verify(client, "rename", {"ap_uuid": ap_id, "effective_ap_name": "AP-two"})
            resource["ap_mac"] = "0011-2233-4460"
            repo.replace_fit_ap_resources("ac-a", [resource])
            identity.ensure_index("ac_resources")
            verify(client, "mac", {"ap_uuid": ap_id, "effective_ap_mac": resource["ap_mac"]})
            repo.replace_fit_ap_resources("ac-b", [resource])
            repo.replace_fit_ap_resources("ac-a", [])
            identity.ensure_index("ac_resources")
            verify(client, "controller", {"ap_uuid": ap_id, "ac_uuid": "ac-b"})
            DeviceFactRepository(db).replace_lldp_neighbors("switch", [
                {"local_interface": "GE1/0/2", "neighbor_mac": resource["ap_mac"]}
            ])
            identity.ensure_index("switch_lldp_refresh")
            verify(client, "lldp", {"switch_uuid": "switch", "switch_port": "GE1/0/2", "access_station": "base-a"})
            design = ApDesignRepository(db)
            point_id = str(uuid4())
            draft = design.create_project("Test", DesignData())
            draft = design.save(draft.project.id, draft.version.id, 0, DesignData(
                stations=[{"id": "design-a", "name": "Design station"}], points=[point(point_id)]
            ))
            _publish(design, draft)
            design.change_association(ap_id, DesignAssociationRequest(
                action="link", point_id=point_id, expected_published_version_id=draft.version.id, explicit_confirmation=True,
            ))
            expected = {"ap_uuid": ap_id, "design_point_id": point_id, "ac_uuid": "ac-b"}
            # A cache miss may be the first observer of a new design association.
            client.get(_EXACT, params={"kind": "ap_id", "value": ap_id, "site_id": "demo"}).raise_for_status()
            verify(client, "design", expected)
            response = client.post("/api/v1/sites", json={"site_id": "other", "display_name": "Other", "activate": False})
            response.raise_for_status()
            other = Database(paths.site_db_path("other"))
            AcRepository(other).replace_fit_ap_resources("ac-a", [dict(resource, ap_name="Other-site")])
            ApIdentityMapService(other).ensure_index("ac_resources")
            for site, values in (("other", {"effective_ap_name": "Other-site", "design_point_id": ""}), ("demo", expected)):
                client.post(f"/api/v1/sites/{site}/activate", json={"confirmed": True}).raise_for_status()
                verify(client, f"switch-{site}", values, site="")
        with _core(paths) as restarted:
            verify(restarted, "restart", expected, site="")
    print("Core cross-process visibility (ms)", timings)
