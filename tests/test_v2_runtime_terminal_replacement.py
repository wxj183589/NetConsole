"""The formal Catalog cannot reassign a terminal endpoint during connect."""
from io import StringIO
import json

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog
from netconsole.backend.v2_product_runtime_terminal import (
    ProductRuntimeTerminal, ProductTerminalPrivateRequests, runtime_terminal_private_command,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from test_v2_product_runtime_terminal import Transport
from test_v2_runtime_metadata_write import admitted  # noqa: F401


@pytest.mark.parametrize("protocol,port", [("SSH", 22), ("TELNET", 23)])
def test_native_terminal_connect_pins_exact_catalog_identity(admitted, protocol, port):  # noqa: F811
    admission = admitted.owner
    token = "a" * 32
    headers = {"x-netconsole-session": token}
    params = {"site_id": "8"}
    launch = admission.launch_id
    base = f"/api/v2/integer/catalog/devices/{admitted.device}"
    attempts = []
    transports = []

    def replace_device(expected_address_id):
        return client.post(base + "/replace", params=params | {"requested_launch_id": launch}, headers=headers, json={
            "name": "before", "kind": "switch", "org_id": str(admitted.line),
            "primary_address": "192.0.2.1", "backup_address": None,
            "expected_primary_address_id": expected_address_id,
        })

    def factory(target, credential):
        if target.device_id == admitted.device:
            retirement = client.delete(base, params=params, headers=headers)
            attempts.append(retirement.status_code)
            if retirement.status_code == 200:
                attempts.append(replace_device(target.address_id).status_code)
        transport = Transport(target, credential)
        transports.append(transport)
        return transport

    budget = ResourceBudget()
    owner = ProductRuntimeTerminal(admission, budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), factory=factory)
    requests = ProductTerminalPrivateRequests(owner)

    def private(message):
        output = StringIO()
        assert runtime_terminal_private_command(message, requests=requests, site_id=admitted.site.site_id,
                                                launch_id=launch, running=lambda: True, output=output)
        assert message == {}
        return json.loads(output.getvalue())

    def prepare(dispatch, device, address):
        prepared = private({"command": "prepare-runtime-terminal", "request_id": dispatch,
            **params, "launch_id": launch, "device_id": str(device), "address_id": str(address), "protocol": protocol})
        assert prepared["status"] == "prepared"
        return prepared["scope"]

    def connect(dispatch, scope):
        return private({"command": "provide-runtime-terminal-credential", "request_id": dispatch,
            "scope": scope, "port": port, "username": "fixture", "password": "synthetic", "cols": 120, "rows": 32})

    with open_v2_persistent_catalog(
        admission.enrollment, session_token=token, launch_id=launch, runtime_admission=admission,
        live_static_enrollment=admission.live_static_enrollment, runtime_terminal=owner,
    ) as app, TestClient(app) as client:
        before = client.get(base, params=params, headers=headers)
        address, = before.json()["addresses"]["items"]
        original = address["address_id"]
        opened = connect("b" * 32, prepare("b" * 32, admitted.device, original))
        assert transports[0].calls[0] == ("connect", 120, 32)
        assert attempts == [409]  # The Native lease blocks retiring the checked endpoint in this window.
        assert opened["status"] == "opened" and transports[0].calls == [("connect", 120, 32)]
        saved_selection = prepare("c" * 32, admitted.device, original)
        retired = client.delete(base, params=params, headers=headers)
        assert retired.status_code == 200, retired.text
        replaced = replace_device(original)
        assert replaced.status_code == 200, replaced.text
        assert connect("c" * 32, saved_selection)["status"] == "failed"
        assert len(transports) == 1
        assert owner.close(opened["session"]["session_handle"])

        new_id = replaced.json()["device_id"]
        successor = client.get(f"/api/v2/integer/catalog/devices/{new_id}", params=params, headers=headers)
        new_address, = successor.json()["addresses"]["items"]
        assert new_address["address"] == address["address"] and new_address["address_id"] != original
        opened = connect("d" * 32, prepare("d" * 32, new_id, new_address["address_id"]))
        assert opened["status"] == "opened"
        assert (transports[1].target.device_id, transports[1].target.address_id) == (new_id, new_address["address_id"])
        assert owner.close(opened["session"]["session_handle"])
