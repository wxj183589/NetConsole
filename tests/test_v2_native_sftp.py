"""Only localhost synthetic SSH/SFTP; no field devices or production paths."""
from pathlib import Path
from threading import Event, Thread
import os
import socket
import time

import paramiko
import pytest

from netconsole.application.rail_transit.v2_native_sftp import NativeSftpBrowser
from netconsole.services.netmiko_connection import ConnectionTarget
from netconsole.services.terminal_transports import NativeDirectSshInteractiveTransport
from test_terminal_sftp import _LocalSftpInterface
from test_terminal_transports import _SshServer
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


class LocalInterface(_LocalSftpInterface):
    def canonicalize(self,path):
        import posixpath
        return posixpath.normpath("/home" if path=="." else path)

    def rename(self,oldpath,newpath):
        # Real localhost test server implements standard no-clobber RENAME.
        # The legacy fixture's replace() intentionally uses overwrite semantics.
        try:
            old,new=self._path(oldpath),self._path(newpath)
            if new.name=="race-at-operation.bin":new.write_bytes(b"other remote creator")
            if os.name=="nt":
                os.rename(old,new)
            else:
                import ctypes
                libc=ctypes.CDLL(None,use_errno=True)
                if libc.renameat2(-100,os.fsencode(old),-100,os.fsencode(new),1)!=0:
                    code=ctypes.get_errno()
                    raise OSError(code,os.strerror(code))
            return paramiko.SFTP_OK
        except OSError as exc:
            return self._error(exc)

    def open(self,path,flags,attr):
        handle=super().open(path,flags,attr)
        if isinstance(handle,paramiko.SFTPHandle):
            handle.stat=lambda:paramiko.SFTPAttributes.from_stat(os.fstat((getattr(handle,"readfile",None) or handle.writefile).fileno()))
        return handle


def test_native_sftp_real_ssh_sidecar_browse_download_and_close(tmp_path,ordinary):
    root=tmp_path/"remote"; home=root/"home";home.mkdir(parents=True)
    payload=b"synthetic remote file\x00\xff";(home/"fixture.bin").write_bytes(payload)
    (home/"sub").mkdir();(root/"outside.txt").write_bytes(b"outside")
    listener=socket.socket();listener.bind(("127.0.0.1",0));listener.listen(1)
    port=listener.getsockname()[1]
    errors=[];server=_SshServer()
    def run():
        transport=None
        try:
            client,_=listener.accept();transport=paramiko.Transport(client)
            transport.add_server_key(paramiko.RSAKey.generate(1024))
            transport.set_subsystem_handler("sftp",paramiko.SFTPServer,LocalInterface,root=root)
            transport.start_server(server=server)
            shell=transport.accept(4)
            assert shell is not None and server.shell_requested.wait(3)
            channels=[shell]
            while transport.is_active():
                channel=transport.accept(0.05)
                if channel is not None:channels.append(channel)
        except Exception as exc:
            errors.append(exc)
        finally:
            if transport is not None:transport.close()
            listener.close()
    thread=Thread(target=run,daemon=True);thread.start()
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.v2_product_runtime_terminal import ProductRuntimeTerminal, NativeTerminalCredential
    from netconsole.backend.v2_persistent_terminal import install_persistent_terminal_routes
    from netconsole.backend.desktop_session import DesktopSessionMiddleware,DESKTOP_SESSION_HEADER
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
    site=ordinary.site
    dev=site.register_device("Synthetic SFTP",kind="switch")
    addr=site.register_management_address(dev,"PRIMARY","127.0.0.1")
    budget=ResourceBudget()
    owner=ProductRuntimeTerminal(ordinary.runtime,budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
    view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
    install_persistent_terminal_routes(app,view,ordinary.launch,owner=owner)
    params={"site_id":str(site.site_id),"requested_launch_id":ordinary.launch}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    path="/api/v2/integer/terminal/sessions/1/sftp"
    try:
        selected=owner.selection(dev,addr,"SSH")
        assert owner.open(selected,NativeTerminalCredential(port,"operator","secret"))["state"]=="OPEN"
        with TestClient(app) as client:
            assert client.get(path,params=params|{"remote_path":""}).status_code==401
            page=client.get(path,params=params|{"remote_path":""},headers=headers).json()
            assert page["root_path"]=="/home" and {item["name"] for item in page["items"]}=={"fixture.bin","sub"}
            assert client.get(path,params=params|{"remote_path":"/home/sub"},headers=headers).json()["items"]==[]
            assert client.get(path,params=params|{"remote_path":"/home/../outside.txt"},headers=headers).status_code==400
            assert client.get(path+"/download",params=params|{"remote_path":"/outside.txt"},headers=headers).status_code==403
            downloaded=client.get(path+"/download",params=params|{"remote_path":"/home/fixture.bin"},headers=headers)
            assert downloaded.content==payload
            from hashlib import sha256
            assert downloaded.headers["x-netconsole-content-sha256"]==sha256(payload).hexdigest()
            # Release the real idle SFTP subsystem, not the interactive shell.
            transport=owner._sessions[1].transport
            old_sftp=transport._sftp
            old_channel=old_sftp.get_channel()
            shell_channel=transport._channel
            assert not old_channel.closed and not shell_channel.closed
            assert client.delete(path,params=params).status_code==401
            assert client.delete(path,params=params|{"requested_launch_id":"e"*32},headers=headers).status_code==409
            with owner._sessions[1].lock:
                busy=client.delete(path,params=params,headers=headers)
                assert busy.status_code==202 and busy.json()["status"]=="busy"
            assert not old_channel.closed
            close_channel=transport.close_sftp_channel
            transport.close_sftp_channel=lambda:False
            try:
                unconfirmed=client.delete(path,params=params,headers=headers)
                assert unconfirmed.status_code==202 and unconfirmed.json()["status"]=="unconfirmed"
                assert not old_channel.closed and not shell_channel.closed
                assert client.get(path,params=params|{"remote_path":""},headers=headers).status_code==503
            finally:
                transport.close_sftp_channel=close_channel
            assert client.delete(path,params=params,headers=headers).json()["status"]=="closed"
            assert old_channel.closed and transport._sftp is None and not shell_channel.closed
            assert owner.list_sessions()[0]["state"]=="OPEN"
            assert client.delete(path,params=params,headers=headers).json()["status"]=="closed"
            assert client.get(path,params=params|{"remote_path":""},headers=headers).status_code==200
            assert transport._sftp is not old_sftp and not transport._sftp.get_channel().closed
            assert transport._channel is shell_channel and not shell_channel.closed
            # Upload is a distinct explicitly prepared private Main action;
            # only a synthetic localhost SFTP target is written.
            from io import StringIO
            import json
            from netconsole.backend.v2_product_runtime_terminal import ProductTerminalPrivateRequests,runtime_terminal_private_command
            requests=ProductTerminalPrivateRequests(owner);output=StringIO()
            data=b"synthetic new content\x00\xff"
            upload_path=path+"/upload"; upload_headers=headers|{"Content-Type":"application/octet-stream"}
            def prepare(request_id,name="new.bin",directory="/home"):
                assert runtime_terminal_private_command({"command":"prepare-runtime-sftp-upload","request_id":request_id,
                    "site_id":str(site.site_id),"launch_id":ordinary.launch,"handle":"1","directory":directory,
                    "name":name,"length":len(data),"digest":sha256(data).hexdigest()},requests=requests,site_id=site.site_id,
                    launch_id=ordinary.launch,running=lambda:True,output=output)
                return json.loads(output.getvalue().splitlines()[-1])
            assert client.post(upload_path,params=params,headers=upload_headers,content=data).status_code==403
            assert prepare("a"*32,"fixture.bin")["status"]=="exists"
            assert prepare("b"*32,"new.bin","/outside")["status"]=="failed"
            approval=prepare("c"*32)
            assert approval["status"]=="prepared" and approval["scope"]["target"]=="/home/new.bin"
            assert client.delete(path,params=params,headers=headers).json()["status"]=="busy"
            assert not transport._sftp.get_channel().closed

            result=client.post(upload_path,params=params,headers=upload_headers|{"x-netconsole-sftp-request":"c"*32},content=data)
            assert result.status_code==200,result.text
            assert result.json()["status"]=="uploaded" and result.json()["sha256"]==sha256(data).hexdigest()
            assert (home/"new.bin").read_bytes()==data and (home/"fixture.bin").read_bytes()==payload
            assert client.post(upload_path,params=params,headers=upload_headers|{"x-netconsole-sftp-request":"c"*32},content=data).status_code==403
            assert prepare("f"*32,"claim.bin")["status"]=="prepared"
            claimed=owner.claim_sftp_upload("f"*32,1,len(data))
            try:
                assert client.delete(path,params=params,headers=headers).json()["status"]=="busy"
                assert not transport._sftp.get_channel().closed
            finally:
                owner.release_sftp_upload(claimed)
            assert prepare("d"*32,"other.bin")["status"]=="prepared"
            bad=client.post(upload_path,params=params,headers=upload_headers|{"x-netconsole-sftp-request":"d"*32},content=b"x"*len(data))
            assert bad.status_code==403 and not (home/"other.bin").exists()
            assert prepare("e"*32,"race.bin")["status"]=="prepared"
            (home/"race.bin").write_bytes(b"existing after authorization")
            race=client.post(upload_path,params=params,headers=upload_headers|{"x-netconsole-sftp-request":"e"*32},content=data)
            assert race.status_code==200 and race.json()["status"]=="exists"
            assert (home/"race.bin").read_bytes()==b"existing after authorization"
            mkdir_path=path+"/mkdir"
            def prepare_directory(request_id,name="directory",directory="/home",handle="1"):
                assert runtime_terminal_private_command({"command":"prepare-runtime-sftp-directory","request_id":request_id,
                    "site_id":str(site.site_id),"launch_id":ordinary.launch,"handle":handle,
                    "directory":directory,"name":name},requests=requests,site_id=site.site_id,
                    launch_id=ordinary.launch,running=lambda:True,output=output)
                return json.loads(output.getvalue().splitlines()[-1])
            assert client.post(mkdir_path,params=params,headers=headers).status_code==403
            assert prepare_directory("1"*32,"../escape")["status"]=="failed"
            assert prepare_directory("2"*32,directory="/outside")["status"]=="failed"
            assert prepare_directory("3"*32,name="sub")["status"]=="exists"
            assert prepare_directory("4"*32)["scope"]["target"]=="/home/directory"
            result=client.post(mkdir_path,params=params,headers=headers|{"x-netconsole-sftp-mkdir-request":"4"*32})
            assert result.status_code==200 and result.json()["status"]=="created" and (home/"directory").is_dir()
            assert client.get(path,params=params|{"remote_path":"/home/directory"},headers=headers).json()["items"]==[]
            assert client.post(mkdir_path,params=params,headers=headers|{"x-netconsole-sftp-mkdir-request":"4"*32}).status_code==403
            assert prepare_directory("5"*32,"raced-directory")["status"]=="prepared"
            (home/"raced-directory").mkdir();(home/"raced-directory"/"sentinel").write_bytes(b"preserve")
            result=client.post(mkdir_path,params=params,headers=headers|{"x-netconsole-sftp-mkdir-request":"5"*32})
            assert result.status_code==200 and result.json()["status"]=="exists"
            assert (home/"raced-directory"/"sentinel").read_bytes()==b"preserve"
            assert prepare_directory("6"*32,"wrong-session")["status"]=="prepared"
            wrong=mkdir_path.replace("/1/sftp/","/2/sftp/")
            assert client.post(wrong,params=params,headers=headers|{"x-netconsole-sftp-mkdir-request":"6"*32}).status_code==403
            assert not (home/"wrong-session").exists()


            rename_path=path+"/rename"
            def prepare_rename(request_id,name="renamed.bin",source="/home/fixture.bin",handle="1"):
                assert runtime_terminal_private_command({"command":"prepare-runtime-sftp-rename","request_id":request_id,
                    "site_id":str(site.site_id),"launch_id":ordinary.launch,"handle":handle,
                    "source":source,"name":name},requests=requests,site_id=site.site_id,
                    launch_id=ordinary.launch,running=lambda:True,output=output)
                return json.loads(output.getvalue().splitlines()[-1])
            assert client.post(rename_path,params=params,headers=headers).status_code==403
            assert prepare_rename("7"*32,"../escape")["status"]=="failed"
            assert prepare_rename("8"*32,source="/outside.txt")["status"]=="failed"
            assert prepare_rename("9"*32,source="/home/sub")["status"]=="failed"
            assert prepare_rename("a"*32,name="race.bin")["status"]=="exists"
            rid="b7"*16
            assert prepare_rename(rid)["scope"]["target"]=="/home/renamed.bin"
            result=client.post(rename_path,params=params,headers=headers|{"x-netconsole-sftp-rename-request":rid})
            assert result.status_code==200 and result.json()["status"]=="renamed"
            assert not (home/"fixture.bin").exists() and (home/"renamed.bin").read_bytes()==payload
            assert client.post(rename_path,params=params,headers=headers|{"x-netconsole-sftp-rename-request":rid}).status_code==403
            rid="b8"*16
            assert prepare_rename(rid,name="raced.bin",source="/home/renamed.bin")["status"]=="prepared"
            (home/"raced.bin").write_bytes(b"preserve")
            result=client.post(rename_path,params=params,headers=headers|{"x-netconsole-sftp-rename-request":rid})
            assert result.status_code==200 and result.json()["status"]=="exists"
            assert (home/"renamed.bin").read_bytes()==payload and (home/"raced.bin").read_bytes()==b"preserve"
            rid="ba"*16
            assert prepare_rename(rid,name="race-at-operation.bin",source="/home/renamed.bin")["status"]=="prepared"
            result=client.post(rename_path,params=params,headers=headers|{"x-netconsole-sftp-rename-request":rid})
            assert result.status_code==200 and result.json()["status"] in {"exists","unconfirmed"}
            assert (home/"renamed.bin").read_bytes()==payload and (home/"race-at-operation.bin").read_bytes()==b"other remote creator"
            rid="bb"*16
            assert prepare_rename(rid,name="stale.bin",source="/home/renamed.bin")["status"]=="prepared"
            (home/"renamed.bin").write_bytes(payload+b"changed")
            result=client.post(rename_path,params=params,headers=headers|{"x-netconsole-sftp-rename-request":rid})
            assert result.status_code==403 and not (home/"stale.bin").exists()
            rid="b9"*16
            assert prepare_rename(rid,name="wrong.bin",source="/home/renamed.bin")["status"]=="prepared"
            assert client.post(rename_path.replace("/1/sftp/","/2/sftp/"),params=params,headers=headers|{"x-netconsole-sftp-rename-request":rid}).status_code==403
            assert not (home/"wrong.bin").exists()
            delete_path=path+"/delete"
            def prepare_delete(request_id,source="/home/renamed.bin",handle="1"):
                assert runtime_terminal_private_command({"command":"prepare-runtime-sftp-delete","request_id":request_id,
                    "site_id":str(site.site_id),"launch_id":ordinary.launch,"handle":handle,
                    "source":source},requests=requests,site_id=site.site_id,
                    launch_id=ordinary.launch,running=lambda:True,output=output)
                return json.loads(output.getvalue().splitlines()[-1])
            assert client.post(delete_path,params=params,headers=headers).status_code==403
            assert prepare_delete("1"*32,source="/outside.txt")["status"]=="failed"
            assert prepare_delete("2"*32,source="/home/sub")["status"]=="failed"
            assert prepare_delete("3"*32)["scope"]["source"]=="/home/renamed.bin"
            assert client.post(delete_path.replace("/1/sftp/","/2/sftp/"),params=params,headers=headers|{"x-netconsole-sftp-delete-request":"3"*32}).status_code==403
            assert (home/"renamed.bin").exists()
            assert prepare_delete("4"*32)["status"]=="prepared"
            (home/"renamed.bin").write_bytes(b"changed after confirmation")
            assert client.post(delete_path,params=params,headers=headers|{"x-netconsole-sftp-delete-request":"4"*32}).status_code==403
            assert (home/"renamed.bin").read_bytes()==b"changed after confirmation"
            assert prepare_delete("5"*32)["status"]=="prepared"
            assert client.delete(path,params=params,headers=headers).json()["status"]=="busy"
            result=client.post(delete_path,params=params,headers=headers|{"x-netconsole-sftp-delete-request":"5"*32})
            assert result.status_code==200 and result.json()["status"]=="deleted"
            assert not (home/"renamed.bin").exists()
            assert client.post(delete_path,params=params,headers=headers|{"x-netconsole-sftp-delete-request":"5"*32}).status_code==403
            assert (home/"sub").is_dir() and (root/"outside.txt").read_bytes()==b"outside"
            assert client.delete(path,params=params,headers=headers).json()["status"]=="closed"
            assert transport._sftp is None and not shell_channel.closed
            # Unused private approvals must not survive actual owner closure.
            assert client.get(path,params=params|{"remote_path":""},headers=headers).status_code==200
            assert prepare_rename("c1"*16,name="after-close.bin",source="/home/raced.bin")["status"]=="prepared"
            assert prepare_delete("c2"*16,source="/home/race-at-operation.bin")["status"]=="prepared"
            assert client.delete(path,params=params,headers=headers).json()["status"]=="busy"
            assert client.delete("/api/v2/integer/terminal/sessions/1",params=params,headers=headers).json()["status"]=="closed"
            assert client.get(path,params=params|{"remote_path":""},headers=headers).status_code==403
            assert client.post(rename_path,params=params,headers=headers|{"x-netconsole-sftp-rename-request":"c1"*16}).status_code==403
            assert client.post(delete_path,params=params,headers=headers|{"x-netconsole-sftp-delete-request":"c2"*16}).status_code==403
            assert not (home/"after-close.bin").exists()
            assert (home/"raced.bin").read_bytes()==b"preserve" and (home/"race-at-operation.bin").read_bytes()==b"other remote creator"
            assert transport._sftp is None and shell_channel.closed
    finally:
        owner.request_shutdown()
        assert owner.shutdown_drained
        thread.join(4)
    assert not thread.is_alive() and not errors


def test_native_sftp_directory_lost_ack_preserves_remote_new_directory(tmp_path):
    import posixpath
    from types import SimpleNamespace
    from netconsole.application.rail_transit.v2_native_sftp import NativeSftpDirectoryUnconfirmed
    root=tmp_path/"home";root.mkdir()
    class LostAck:
        def normalize(self,path):return "/home" if path=="." else posixpath.normpath(path)
        def lstat(self,path):
            result=(tmp_path/path.lstrip("/")).lstat()
            return SimpleNamespace(st_mode=result.st_mode)
        def mkdir(self,path,mode):
            selected=tmp_path/path.lstrip("/")
            selected.mkdir(mode=mode)
            (selected/"sentinel").write_bytes(b"remote acknowledgement lost")
            raise OSError("synthetic lost acknowledgement")
    browser=NativeSftpBrowser(LostAck())
    with pytest.raises(NativeSftpDirectoryUnconfirmed):
        browser.create_directory("/home","new",Event())
    assert (root/"new"/"sentinel").read_bytes()==b"remote acknowledgement lost"


def test_native_sftp_rename_lost_ack_does_not_retry_or_undo(tmp_path):
    import posixpath
    from types import SimpleNamespace
    from netconsole.application.rail_transit.v2_native_sftp import NativeSftpRenameUnconfirmed
    root=tmp_path/"home";root.mkdir();(root/"source").write_bytes(b"original")
    class LostAck:
        calls=0
        def normalize(self,path):return "/home" if path=="." else posixpath.normpath(path)
        def lstat(self,path):
            result=(tmp_path/path.lstrip("/")).lstat()
            return SimpleNamespace(st_mode=result.st_mode,st_size=result.st_size,st_mtime=int(result.st_mtime))
        def rename(self,source,target):
            self.calls+=1
            (tmp_path/source.lstrip("/")).rename(tmp_path/target.lstrip("/"))
            raise OSError("remote acknowledgement lost")
    server=LostAck();browser=NativeSftpBrowser(server)
    expected=browser.rename_target("/home/source","target")
    with pytest.raises(NativeSftpRenameUnconfirmed):
        browser.rename_file("/home/source","target",expected,Event())
    assert server.calls==1 and not (root/"source").exists() and (root/"target").read_bytes()==b"original"


def test_native_sftp_delete_lost_ack_does_not_repeat(tmp_path):
    import posixpath
    from types import SimpleNamespace
    from netconsole.application.rail_transit.v2_native_sftp import NativeSftpDeleteUnconfirmed
    root=tmp_path/"home";root.mkdir();(root/"source").write_bytes(b"original");(root/"neighbor").write_bytes(b"preserve")
    class LostAck:
        calls=0
        def normalize(self,path):return "/home" if path=="." else posixpath.normpath(path)
        def lstat(self,path):
            result=(tmp_path/path.lstrip("/")).lstat()
            return SimpleNamespace(st_mode=result.st_mode,st_size=result.st_size,st_mtime=int(result.st_mtime))
        def remove(self,source):
            self.calls+=1
            (tmp_path/source.lstrip("/")).unlink()
            raise OSError("remote acknowledgement lost")
    server=LostAck();browser=NativeSftpBrowser(server)
    expected=browser.delete_target("/home/source")
    with pytest.raises(NativeSftpDeleteUnconfirmed):
        browser.delete_file("/home/source",expected,Event())
    assert server.calls==1 and not (root/"source").exists() and (root/"neighbor").read_bytes()==b"preserve"
