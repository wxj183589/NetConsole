"""CONTROL/DPAPI seams emulated; the site and encrypted-operation logic are real."""
from hashlib import sha256
import os

import pytest

from netconsole.backend import v2_product_ssh_credentials as credentials
from test_v2_runtime_metadata_write import admitted as runtime_fixture

admitted = runtime_fixture


@pytest.fixture
def configured_store(admitted, monkeypatch):
    from netconsole.backend import v2_product_local_source
    monkeypatch.setattr(credentials, "_protected_profile", v2_product_local_source._protected_profile)
    monkeypatch.setattr(credentials, "_write_marker_handle", lambda handle, data: handle.write_bytes(data))
    # Synthetic reversible key vault, never actual OS/real credentials.
    fake_vault = {}
    def protect(raw, entropy):
        token = sha256(raw + entropy).digest()
        fake_vault[(token, entropy)] = raw
        return token
    def unprotect(cipher, entropy):
        try: return fake_vault[(cipher, entropy)]
        except KeyError: raise OSError("synthetic DPAPI scope mismatch") from None
    monkeypatch.setattr(credentials, "protect_windows_data", protect)
    monkeypatch.setattr(credentials, "unprotect_windows_data", unprotect)
    return credentials.ProductSshCredentialStore(admitted.owner)


def test_configure_reset_exact_target_and_cold_readback(admitted, configured_store):
    store = configured_store
    config = credentials.SshConfiguration(22, "synthetic-user", "synthetic-secret")
    assert "synthetic" not in repr(config)
    assert store.configured(admitted.device,1) is False
    data = {p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    store.save(admitted.device,1,config)
    assert store.configured(admitted.device,1) is True
    path=admitted.control/f"local-ssh-credential-8-{admitted.device}-1.json"
    raw=path.read_bytes()
    assert b"synthetic" not in raw
    assert all(p.read_bytes()==old for p,old in data.items())
    restarted=credentials.ProductSshCredentialStore(admitted.admission())
    assert restarted.resolve(admitted.device,1)==config
    with pytest.raises(PermissionError,match="replacement"):
        store.save(admitted.device,1,credentials.SshConfiguration(22,"replacement","changed"))
    assert path.read_bytes()==raw
    with pytest.raises(PermissionError,match="target"):
        store.resolve(admitted.device,2)
    store.save(admitted.device,1,credentials.SshConfiguration(2222,"replacement","changed"),replace_existing=True)
    assert restarted.resolve(admitted.device,1).port==2222
    store.reset(admitted.device,1)
    assert not restarted.configured(admitted.device,1)
    assert b"changed" not in path.read_bytes()
    store.save(admitted.device,1,config)
    assert restarted.resolve(admitted.device,1)==config


def test_unavailable_os_cipher_and_invalid_record_fail_closed(admitted, configured_store, monkeypatch):
    store = configured_store
    config=credentials.SshConfiguration(22,"synthetic-user","synthetic-secret")
    def unavailable(*args): raise RuntimeError("DPAPI unavailable")
    monkeypatch.setattr(credentials,"protect_windows_data",unavailable)
    with pytest.raises(RuntimeError,match="DPAPI unavailable"):
        store.save(admitted.device,1,config)
    assert not list(admitted.control.glob("local-ssh-credential-*.json"))
    path=admitted.control/f"local-ssh-credential-8-{admitted.device}-1.json"
    path.write_bytes(b"partial")
    with pytest.raises(PermissionError,match="unreadable"):
        store.resolve(admitted.device,1)
    store.reset(admitted.device,1)
    assert not store.configured(admitted.device,1)


def test_copy_to_other_role_cannot_resolve_and_retirement_denies(admitted, configured_store):
    import json
    store=configured_store
    config=credentials.SshConfiguration(22,"synthetic-user","synthetic-secret")
    store.save(admitted.device,1,config)
    with admitted.owner.metadata_writer().open(runtime=admitted.owner) as writer:
        writer.mutate(lambda site:site.add_managed_device_backup(
            admitted.device,"before",kind="switch",org_id=admitted.line,
            primary_address="192.0.2.1",backup_address="192.0.2.1"))
    assert store.resolve(admitted.device,1)==config
    record=json.loads((admitted.control/f"local-ssh-credential-8-{admitted.device}-1.json").read_bytes())
    with store._hold(admitted.device,2) as (_,path,scope,_):
        record["scope"]=scope
        path.write_bytes(credentials._wire(record))
    with pytest.raises(PermissionError,match="unreadable"):
        store.resolve(admitted.device,2)
    store.reset(admitted.device,2)
    store.save(admitted.device,2,credentials.SshConfiguration(2222,"backup","credential"))
    assert store.resolve(admitted.device,2).port==2222
    assert store.resolve(admitted.device,1).port==22
    with admitted.owner.metadata_writer().open(runtime=admitted.owner) as writer:
        writer.mutate(lambda site:site.retire_managed_device(admitted.device))
    with pytest.raises(PermissionError,match="target"):
        store.resolve(admitted.device,1)


def test_private_command_scope_status_and_receipt_do_not_echo_secret(admitted, configured_store):
    from io import StringIO
    import json
    common={"site_id":"8","launch_id":admitted.owner.launch_id,"device_id":str(admitted.device),
            "address_id":"1","request_id":"a"*32}
    def call(command,**kwargs):
        out=StringIO()
        msg={**common,**kwargs,"command":command}
        assert credentials.local_ssh_private_command(msg,store=configured_store,site_id=8,
            launch_id=admitted.owner.launch_id,running=lambda:True,output=out)
        assert not msg
        assert "private-user" not in out.getvalue() and "private-password" not in out.getvalue()
        return json.loads(out.getvalue())
    status=call("local-ssh-status")
    assert status["status"]=="accepted" and not status["credential"]["configured"]
    fields={"port":22,"username":"private-user","password":"private-password","replace_existing":False}
    assert call("local-ssh-save",scope_key="0"*64,**fields)["status"]=="failed"
    assert call("local-ssh-save",scope_key=status["credential"]["scope_key"],**fields)["status"]=="accepted"
    current=call("local-ssh-status")
    assert current["credential"]["configured"]
    assert call("local-ssh-reset",scope_key=current["credential"]["scope_key"])["status"]=="accepted"
    assert not call("local-ssh-status")["credential"]["configured"]


@pytest.mark.parametrize("address", ["0.0.0.0", "224.0.0.1", "::", "ff02::1"])
def test_unusable_catalog_address_cannot_store_terminal_credentials(admitted, configured_store, address):
    with admitted.owner.metadata_writer().open(runtime=admitted.owner) as writer:
        address_id = writer.mutate(lambda site: site.register_management_address(admitted.device, "BACKUP", address))
    with pytest.raises(PermissionError, match="usable canonical management address"):
        admitted.owner.preview_target(admitted.device, address_id)

    config = credentials.SshConfiguration(22, "synthetic-user", "synthetic-secret")
    with pytest.raises(PermissionError, match="SSH target"):
        configured_store.save(admitted.device, address_id, config)
    with pytest.raises(PermissionError, match="SSH target"):
        configured_store.status(admitted.device, address_id)
    assert not list(admitted.control.glob("local-ssh-credential-*.json"))


@pytest.mark.skipif(os.name != "nt", reason="requires Windows DPAPI")
def test_swap_preserves_exact_ssh_credentials_and_rejects_stale_scope_after_cold_reopen(admitted, monkeypatch):
    from contextlib import contextmanager
    from io import StringIO
    import json
    from pathlib import Path

    from fastapi.testclient import TestClient
    from netconsole.application.rail_transit import v2_persistent_switch_port_capture as raw
    from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
    from netconsole.backend import (
        v2_persistent_catalog, v2_product_local_source, v2_product_runtime_admission, v2_product_static_publication,
        v2_product_switch_ports_approval,
    )
    from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
    from test_v2_persistent_management_address import _role_swap_request
    from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL

    monkeypatch.setattr(credentials, "_protected_profile", v2_product_local_source._protected_profile)
    monkeypatch.setattr(credentials, "_write_marker_handle", Path.write_bytes)
    monkeypatch.setattr(v2_product_static_publication, "_write_marker_handle", Path.write_bytes)
    monkeypatch.setattr(v2_product_static_publication, "_rename_no_replace", Path.rename)
    monkeypatch.setattr(v2_product_local_source, "_write_marker_handle", Path.write_bytes)
    monkeypatch.setattr(v2_product_runtime_admission, "_write_marker_handle", Path.write_bytes)
    for module in (raw, v2_product_switch_ports_approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", v2_product_runtime_admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", v2_product_runtime_admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish_pair = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair",
                        lambda *args, **kwargs: publish_pair(*args, **kwargs, write_and_flush=Path.write_bytes))
    calls = []
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))

    class Host:
        host = "192.0.2.70"

        def send_command_timing(self, command, **options):
            calls.append(command)
            return outputs[command]

    @contextmanager
    def open_session(slot, *, credential_provider, **options):
        credential = credential_provider(slot)
        assert credential.slot == slot
        assert slot.approved_address == Host.host and slot.request.role == "BACKUP"
        yield Host()
        calls.append("closed")

    monkeypatch.setattr(v2_product_switch_ports_approval, "open_native_switch_ssh_session", open_session)
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        device = writer.mutate(lambda site: site.create_managed_device(
            "Switch stored credentials", kind="switch", org_id=admitted.line,
            primary_address="192.0.2.70", backup_address="192.0.2.71",
        ))
        writer.mutate(lambda site: write_device_metadata(
            site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None,
        ), device_metadata=True)
    owner.register_local_source(admitted.device, 1)
    budget = ResourceBudget()

    def switch_coordinator(runtime):
        return ProductRuntimeSwitchPortCoordinator(runtime, "SWITCH_PORT_INVENTORY", budget=budget,
                                                   sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))

    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    base = f"/api/v2/integer/catalog/devices/{device}"
    primary = credentials.SshConfiguration(22, "fixture-primary", "synthetic-primary")
    backup = credentials.SshConfiguration(2222, "fixture-backup", "synthetic-backup")
    replacement = credentials.SshConfiguration(2200, "fixture-revised", "synthetic-revised")
    with v2_persistent_catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def read_roles():
            response = client.get(f"{base}/management-address-roles", params=scope, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        def swap(roles):
            response = client.post(f"{base}/swap-management-address-roles", params=scope, headers=headers,
                                   json=_role_swap_request(roles))
            assert response.status_code == 200, response.text
            return response.json()

        before = read_roles()
        primary_id, backup_id = before["primary_address_id"], before["backup_address_id"]
        store = credentials.ProductSshCredentialStore(owner)
        store.save(device, primary_id, primary)
        store.save(device, backup_id, backup)
        original = {path: path.read_bytes() for path in admitted.control.glob("local-ssh-credential-*.json")}
        old_key = store.status(device, primary_id)["scope_key"]
        old_target = owner.preview_target(device, primary_id)
        previous = switch_coordinator(owner)
        old_request = "0" * 32
        assert previous.prepare(device, primary_id, old_request)["role"] == "PRIMARY"
        blocked = client.post(f"{base}/swap-management-address-roles", params=scope, headers=headers,
                              json=_role_swap_request(before))
        assert blocked.status_code == 409 and "drain" in blocked.json()["detail"], blocked.text
        assert previous.cancel(old_request) and not calls

        swapped = swap(before)
        assert swapped["primary_address_id"] == backup_id
        restarted = admitted.admission()
        reopened = credentials.ProductSshCredentialStore(restarted)
        primary_status = reopened.status(device, primary_id)
        assert primary_status["configured"] and not primary_status["unreadable"] and primary_status["role"] == "BACKUP"
        assert reopened.resolve(device, primary_id, expected_scope=primary_status["scope_key"]) == primary
        assert reopened.resolve(device, backup_id) == backup
        for path, raw in original.items():
            assert path.read_bytes() == raw
        with pytest.raises(PermissionError, match="scope changed"):
            reopened.resolve(device, primary_id, expected_scope=old_key)
        with pytest.raises(PermissionError, match="reserved exact endpoint"):
            restarted.allocate_target(device, primary_id, "SWITCH_PORT_INVENTORY", expected_target=old_target)
        coordinator = switch_coordinator(restarted)
        request = "1" * 32
        prepared = coordinator.prepare(device, primary_id, request)
        assert prepared["role"] == "BACKUP"

        def use_saved(key, request_id=request):
            output = StringIO()
            message = {"command": "local-ssh-use-prepared", "operation": "switch-port-inventory",
                       "request_id": request_id, "scope": prepared, "scope_key": key, "site_id": "8",
                       "launch_id": restarted.launch_id, "device_id": str(device), "address_id": str(primary_id)}
            assert credentials.local_ssh_private_command(
                message, store=reopened, site_id=8, launch_id=restarted.launch_id, running=lambda: True,
                output=output, coordinators={"SWITCH_PORT_INVENTORY": coordinator},
            )
            assert "synthetic" not in output.getvalue()
            return json.loads(output.getvalue())["status"]

        assert use_saved(old_key) == "failed"
        assert use_saved(primary_status["scope_key"], old_request) == "failed"
        assert use_saved(primary_status["scope_key"]) == "accepted"
        assert not calls
        observed = coordinator.run(device, primary_id, dispatch_id=request)
        assert observed["status"] == "observed" and calls == [*ports._COMMANDS, "closed"]
        evidence = coordinator.read_collection_evidence(int(observed["task_id"]))
        assert evidence.item.address_id == primary_id and evidence.item.role == "BACKUP" and evidence.task.state == "COMPLETED"

        with pytest.raises(PermissionError, match="explicit SSH configuration replacement"):
            reopened.save(device, primary_id, replacement, expected_scope=primary_status["scope_key"])
        reopened.save(device, primary_id, replacement, replace_existing=True, expected_scope=primary_status["scope_key"])
        assert reopened.resolve(device, primary_id) == replacement

        reversed_roles = swap(swapped)
        assert reversed_roles["primary_address_id"] == primary_id
        cold_runtime = admitted.admission()
        cold = credentials.ProductSshCredentialStore(cold_runtime)
        with pytest.raises(PermissionError, match="reserved exact endpoint"):
            cold_runtime.allocate_target(device, primary_id, "SWITCH_PORT_INVENTORY", expected_target=old_target)
        with pytest.raises(PermissionError, match="scope changed"):
            cold.resolve(device, primary_id, expected_scope=old_key)
        assert cold.resolve(device, primary_id) == replacement
        assert cold.resolve(device, backup_id) == backup

        changed = client.post(f"{base}/change-primary-address", params=scope, headers=headers, json={
            "expected_primary_address_id": str(primary_id), "expected_primary_address": "192.0.2.70",
            "replacement_primary_address": "192.0.2.72",
        })
        assert changed.status_code == 200, changed.text
    cold = credentials.ProductSshCredentialStore(admitted.admission())
    assert cold.resolve(device, changed.json()["address_id"]) is None
    with pytest.raises(PermissionError, match="exact SSH target unavailable"):
        cold.resolve(device, primary_id)
