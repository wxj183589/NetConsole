"""CONTROL/DPAPI seams emulated; the site and encrypted-operation logic are real."""
from hashlib import sha256

import pytest

from netconsole.backend import v2_product_ssh_credentials as credentials
from test_v2_runtime_metadata_write import admitted  # noqa: F401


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
    with store._hold(admitted.device,2) as (_,path,scope):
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
