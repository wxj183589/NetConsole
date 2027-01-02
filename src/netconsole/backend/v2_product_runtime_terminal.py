"""Live native interactive terminal owner, no legacy repository or history identity."""
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event, Lock, RLock
from time import monotonic
import re

from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target

_MAX_LIVE = 8
_MAX_READ = 8192
_MAX_INPUT_BYTES = 16384


@dataclass(frozen=True, slots=True)
class NativeTerminalSelection:
    device_id: int
    address_id: int
    role: str
    address: str
    protocol: str


@dataclass(frozen=True, slots=True, repr=False)
class NativeTerminalCredential:
    port: int
    username: str
    password: str

    def __post_init__(self):
        if (type(self.port) is not int or not 1 <= self.port <= 65535
                or type(self.username) is not str or len(self.username) > 255 or "\0" in self.username
                or type(self.password) is not str or not 1 <= len(self.password) <= 1024 or "\0" in self.password):
            raise ValueError("invalid terminal credential")


def _transport(selection: NativeTerminalSelection, credential: NativeTerminalCredential):
    from netconsole.models.connection_target import ConnectionTarget
    from netconsole.services.terminal_transport_io import (
        NativeDirectSshInteractiveTransport,
        NativeDirectTelnetInteractiveTransport,
    )
    target = ConnectionTarget(
        selection.protocol, "hp_comware", selection.address, credential.port,
        credential.username, credential.password,
    )
    return (NativeDirectSshInteractiveTransport(target) if selection.protocol == "SSH"
            else NativeDirectTelnetInteractiveTransport(target))


@dataclass(slots=True)
class _Session:
    handle: int
    selection: NativeTerminalSelection
    transport: object = field(repr=False)
    lock: Lock = field(default_factory=Lock, repr=False)
    stop: Event = field(default_factory=Event, repr=False)
    state: str = "CONNECTING"
    open_confirmed: bool = False
    sequence: int = 0
    chunk: str = field(default="", repr=False)
    sftp_browser: object | None = field(default=None, repr=False)
    sftp_release_unconfirmed: bool = False

    def snapshot(self):
        return {
            "session_handle": encode_id(self.handle), "device_id": encode_id(self.selection.device_id),
            "address_id": encode_id(self.selection.address_id), "role": self.selection.role,
            "address": self.selection.address, "protocol": self.selection.protocol, "state": self.state,
        }


class _TerminalOpenDrainPending(RuntimeError):
    def __init__(self, session: _Session):
        super().__init__("native terminal open drain unconfirmed")
        self.session = {**session.snapshot(), "state": "DRAIN_UNCONFIRMED"}


class ProductRuntimeTerminal:
    """One actual product launch; live handles deliberately are not History IDs."""

    def __init__(self, admission: ProductRuntimeAdmission, *, budget: ResourceBudget,
                 sample: Callable[[], ResourceSample], factory=_transport):
        if type(admission) is not ProductRuntimeAdmission or type(budget) is not ResourceBudget or not callable(sample) or not callable(factory):
            raise PermissionError("native terminal requires exact parent scope and resource budget")
        self.admission = admission
        self._budget, self._sample, self._factory = budget, sample, factory
        self._lock = RLock()
        self._sessions = {}
        self._next_handle = 1
        self._stopping = False
        self._sftp_uploads = {}
        self._sftp_upload_seen = set()
        self._sftp_write_active = {}
        self._sftp_directories={}
        self._sftp_directory_seen=set()
        self._sftp_renames={}
        self._sftp_rename_seen=set()
        self._sftp_deletes={}
        self._sftp_delete_seen=set()

    def selection(self, device_id, address_id, protocol):
        require_id(device_id); require_id(address_id)
        if protocol not in {"SSH", "TELNET"}:
            raise ValueError("unsupported interactive terminal protocol")
        target = self.admission.preview_target(device_id,address_id)
        return NativeTerminalSelection(device_id,address_id,target.role,target.address,protocol)

    @staticmethod
    def _dimensions(cols, rows):
        if type(cols) is not int or not 20 <= cols <= 400 or type(rows) is not int or not 5 <= rows <= 200:
            raise ValueError("invalid native terminal dimensions")

    @staticmethod
    def _same_open_target(left, right):
        return (left.device_id, left.address_id, left.role, left.address) == (
            right.device_id, right.address_id, right.role, right.address,
        )

    def _retry_failed_open_drain(self, selection):
        with self._lock:
            failed = next((session for session in self._sessions.values()
                           if self._same_open_target(session.selection, selection) and not session.open_confirmed
                           and session.state == "DRAIN_UNCONFIRMED"), None)
        if failed is not None and not self.close(failed.handle):
            raise _TerminalOpenDrainPending(failed)

    def open(self, selection: NativeTerminalSelection, credential: NativeTerminalCredential, *, cols=120, rows=32):
        """Trusted parent only; renderer never sends a raw host or credential to HTTP."""
        self._dimensions(cols, rows)
        if (type(selection) is not NativeTerminalSelection or type(credential) is not NativeTerminalCredential
                or selection.protocol not in {"SSH", "TELNET"}
                or (selection.protocol == "SSH" and not credential.username)):
            raise PermissionError("native terminal selected endpoint or credential invalid")
        session = None
        try:
            # Static may reuse this address on a new device after retirement.
            # Keep its writer out until connection and endpoint readback finish.
            with self.admission.hold_site() as (site, _, __):
                target = preview_runtime_target(site, selection.device_id, selection.address_id)
                if (target.role, target.address) != (selection.role, selection.address):
                    raise PermissionError("native terminal selected address changed")
                self._retry_failed_open_drain(selection)
                with self._lock:
                    if (self._stopping or len(self._sessions) >= _MAX_LIVE
                            or not decide_pressure(self._sample(), self._budget).may_start_capture):
                        raise RuntimeError("native terminal admission unavailable")
                    pending = next((item for item in self._sessions.values()
                                    if self._same_open_target(item.selection, selection) and not item.open_confirmed), None)
                    if pending is not None and pending.state == "DRAIN_UNCONFIRMED":
                        raise _TerminalOpenDrainPending(pending)
                    if pending is not None:
                        raise RuntimeError("native terminal opening already in progress")
                    handle = require_id(self._next_handle)
                    self._next_handle += 1
                    transport = self._factory(selection, credential)
                    session = _Session(handle, selection, transport)
                    session.lock.acquire()
                    self._sessions[handle] = session
                if session.stop.is_set():
                    raise InterruptedError("native terminal opening cancelled")
                transport.connect(cols, rows)
                if session.stop.is_set() or preview_runtime_target(site, target.device_id, target.address_id) != target:
                    raise PermissionError("native terminal scope changed during connection")
            with self._lock:
                if self._stopping or session.stop.is_set():
                    raise InterruptedError("native terminal opening cancelled")
                session.state = "OPEN"
                session.open_confirmed = True
                return session.snapshot()
        except BaseException:
            if session is None:
                raise
            if not self._close_locked(session):
                raise _TerminalOpenDrainPending(session) from None
            raise RuntimeError("native terminal connection unavailable") from None
        finally:
            if session is not None:
                session.lock.release()

    def _session(self, handle):
        require_id(handle)
        self.admission.require_current()
        with self._lock:
            session = self._sessions.get(handle)
            if session is None:
                raise PermissionError("native terminal live handle unavailable")
            return session

    def has_live_device(self, device_id: int) -> bool:
        """Check retained handles while the caller owns the native Static write guard."""
        require_id(device_id)
        with self._lock:
            return any(session.selection.device_id == device_id for session in self._sessions.values())

    def list_sessions(self):
        self.admission.require_current()
        with self._lock:
            return [session.snapshot() for session in self._sessions.values()]

    @staticmethod
    def _require_open(session):
        if session.state!="OPEN" or session.stop.is_set():
            raise RuntimeError("native terminal not open")

    def poll(self, handle, after_sequence):
        if type(after_sequence) is not int or after_sequence<0:
            raise ValueError("invalid native terminal output sequence")
        session=self._session(handle)
        with session.lock:
            self._require_open(session)
            if session.sequence and after_sequence==session.sequence-1:
                return {"sequence":session.sequence,"data":session.chunk}
            if after_sequence!=session.sequence:
                raise ValueError("native terminal output cursor changed")
            try:
                chunk=session.transport.read(_MAX_READ)
                if type(chunk) is not str or len(chunk)>_MAX_READ:
                    raise RuntimeError("native terminal transport exceeded output bound")
            except BaseException:
                self._close_locked(session)
                raise RuntimeError("native terminal read unavailable") from None
            if chunk:
                session.sequence+=1
                session.chunk=chunk
            return {"sequence":session.sequence,"data":chunk}

    def write(self,handle,data,input_key=""):
        if (type(data) is not str or not 1<=len(data.encode("utf-8"))<=_MAX_INPUT_BYTES
                or input_key not in {"","Backspace"}):
            raise ValueError("invalid native terminal input")
        session=self._session(handle)
        with session.lock:
            self._require_open(session)
            try:
                session.transport.write_input(data,input_key=input_key)
            except BaseException:
                self._close_locked(session)
                raise RuntimeError("native terminal input unavailable") from None

    def resize(self,handle,cols,rows):
        self._dimensions(cols,rows)
        session=self._session(handle)
        with session.lock:
            self._require_open(session)
            session.transport.resize(cols,rows)

    def _sftp(self,session):
        from netconsole.application.rail_transit.v2_native_sftp import NativeSftpBrowser
        self._require_open(session)
        if session.selection.protocol!="SSH" or not callable(getattr(session.transport,"open_sftp_channel",None)):
            raise PermissionError("native SFTP requires this exact open SSH terminal")
        if session.sftp_release_unconfirmed:
            raise RuntimeError("SFTP channel closure unconfirmed")
        if session.sftp_browser is None:
            try:
                session.sftp_browser=NativeSftpBrowser(session.transport.open_sftp_channel())
            except BaseException:
                # Transport may already own the new channel if normalization failed.
                session.sftp_release_unconfirmed=True
                try:
                    session.sftp_release_unconfirmed=session.transport.close_sftp_channel() is not True
                except Exception:
                    pass
                raise
        return session.sftp_browser

    def release_sftp(self,handle):
        """Do not interrupt native work, pending private writes, or the SSH shell."""
        session=self._session(handle)
        if not session.lock.acquire(blocking=False):
            return "busy"
        try:
            self._require_open(session)
            if session.selection.protocol!="SSH":
                raise PermissionError("SFTP release requires exact SSH terminal")
            with self._lock:
                now=monotonic()
                if (any(item[1]==handle and item[0]>now for item in self._sftp_uploads.values())
                        or handle in self._sftp_write_active.values()
                        or any(item[1]==handle and item[0]>now for item in self._sftp_directories.values())
                        or any(item[1]==handle and item[0]>now for item in self._sftp_renames.values())
                        or any(item[1]==handle and item[0]>now for item in self._sftp_deletes.values())):
                    return "busy"
            close=getattr(session.transport,"close_sftp_channel",None)
            session.sftp_release_unconfirmed=True
            if not callable(close) or close() is not True:
                return "unconfirmed"
            session.sftp_release_unconfirmed=False
            session.sftp_browser=None
            return "closed"
        finally:
            session.lock.release()

    def list_sftp(self,handle,path):
        session=self._session(handle)
        with session.lock:
            if not decide_pressure(self._sample(),self._budget).may_start_capture:
                raise RuntimeError("native SFTP resource budget unavailable")
            try:
                return self._sftp(session).list(path)
            except (PermissionError,ValueError,OSError):
                raise
            except Exception:
                raise RuntimeError("native SFTP listing unavailable") from None

    def download_sftp(self,handle,path):
        session=self._session(handle)
        with session.lock:
            if not decide_pressure(self._sample(),self._budget).may_start_capture:
                raise RuntimeError("native SFTP resource budget unavailable")
            try:
                return self._sftp(session).download(path,session.stop)
            except (PermissionError,ValueError,OSError):
                raise
            except Exception:
                raise RuntimeError("native SFTP download unavailable") from None

    def prepare_sftp_upload(self,request_id,handle,directory,name,length,digest):
        """Private Main request after explicit local-file/remote-target confirmation."""
        from netconsole.application.rail_transit.v2_native_sftp import MAX_UPLOAD_BYTES
        if (type(request_id) is not str or not re.fullmatch("[a-f0-9]{32}",request_id)
                or type(length) is not int or not 0<=length<=MAX_UPLOAD_BYTES
                or type(digest) is not str or not re.fullmatch("[a-f0-9]{64}",digest)):
            raise ValueError("private SFTP upload scope invalid")
        session=self._session(handle)
        with session.lock:
            if not decide_pressure(self._sample(),self._budget).may_start_capture:
                raise RuntimeError("native SFTP resource budget unavailable")
            target=self._sftp(session).upload_target(directory,name)
            with self._lock:
                now=monotonic()
                self._sftp_uploads={key:value for key,value in self._sftp_uploads.items() if value[0]>now}
                if self._stopping or request_id in self._sftp_upload_seen or len(self._sftp_upload_seen)>=10000 or len(self._sftp_uploads)>=8:
                    raise PermissionError("private SFTP upload unavailable")
                self._sftp_upload_seen.add(request_id)
                self._sftp_uploads[request_id]=(now+30,handle,session.selection,directory,name,target,length,digest)
        return {"target":target,"session":session.snapshot()}

    def claim_sftp_upload(self,request_id,handle,length):
        """Exact one-use private approval; reject before allocating HTTP payload."""
        with self._lock:
            prepared=self._sftp_uploads.pop(request_id,None)
            if (prepared is None or prepared[0]<=monotonic() or prepared[1]!=handle or prepared[6]!=length):
                raise PermissionError("private SFTP upload approval unavailable or expired")
            # Retain exact active write until HTTP body and native operation finish.
            self._sftp_write_active[id(prepared)]=handle
        return prepared

    def release_sftp_upload(self,prepared):
        with self._lock:
            self._sftp_write_active.pop(id(prepared),None)

    def upload_sftp(self,handle,prepared,data):
        from netconsole.application.rail_transit.v2_native_sftp import NativeSftpUploadUnconfirmed
        from hashlib import sha256
        if type(prepared) is not tuple or len(prepared)!=8 or prepared[0]<=monotonic() or prepared[1]!=handle:
            raise PermissionError("private SFTP upload target changed")
        session=self._session(handle)
        if session.selection!=prepared[2] or len(data)!=prepared[6] or sha256(data).hexdigest()!=prepared[7]:
            raise PermissionError("private SFTP upload data or scope changed")
        with session.lock:
            if not decide_pressure(self._sample(),self._budget).may_start_capture:
                raise RuntimeError("native SFTP resource budget unavailable")
            try:
                browser=self._sftp(session)
                if browser.upload_target(prepared[3],prepared[4])!=prepared[5]:
                    raise PermissionError("remote upload target changed")
                return browser.upload(prepared[3],prepared[4],data,prepared[7],session.stop)
            except FileExistsError:
                return {"status":"exists"}
            except NativeSftpUploadUnconfirmed:
                return {"status":"unconfirmed"}

    def prepare_sftp_directory(self,request_id,handle,directory,name):
        if type(request_id) is not str or re.fullmatch("[a-f0-9]{32}",request_id) is None:
            raise ValueError("private directory request invalid")
        session=self._session(handle)
        with session.lock:
            if not decide_pressure(self._sample(),self._budget).may_start_capture or self.selection(session.selection.device_id,session.selection.address_id,session.selection.protocol)!=session.selection:
                raise PermissionError("native SFTP directory session changed")
            target=self._sftp(session).upload_target(directory,name)
            with self._lock:
                now=monotonic()
                self._sftp_directories={key:value for key,value in self._sftp_directories.items() if value[0]>now}
                if self._stopping or request_id in self._sftp_directory_seen or len(self._sftp_directory_seen)>=10000 or len(self._sftp_directories)>=8:
                    raise PermissionError("private SFTP directory unavailable")
                self._sftp_directory_seen.add(request_id)
                self._sftp_directories[request_id]=(now+30,handle,session.selection,directory,name,target)
            return {"target":target,"session":session.snapshot()}

    def create_sftp_directory(self,request_id,handle):
        from netconsole.application.rail_transit.v2_native_sftp import NativeSftpDirectoryUnconfirmed
        if type(request_id) is not str or re.fullmatch("[a-f0-9]{32}",request_id) is None:
            raise PermissionError("private SFTP directory approval required")
        with self._lock:
            prepared=self._sftp_directories.pop(request_id,None)
            if prepared is None or prepared[0]<=monotonic() or prepared[1]!=handle:
                raise PermissionError("private SFTP directory approval unavailable or expired")
            self._sftp_write_active[id(prepared)]=handle
        try:
            session=self._session(handle)
            with session.lock:
                if (not decide_pressure(self._sample(),self._budget).may_start_capture or prepared[2]!=session.selection
                    or self.selection(session.selection.device_id,session.selection.address_id,session.selection.protocol)!=session.selection):
                    raise PermissionError("native SFTP directory exact session changed")
                try:
                    browser=self._sftp(session)
                    if browser.upload_target(prepared[3],prepared[4])!=prepared[5]:
                        raise PermissionError("native SFTP directory target changed")
                    return browser.create_directory(prepared[3],prepared[4],session.stop)
                except FileExistsError:return {"status":"exists"}
                except NativeSftpDirectoryUnconfirmed:return {"status":"unconfirmed"}
        finally:
            with self._lock:self._sftp_write_active.pop(id(prepared),None)

    def prepare_sftp_rename(self,request_id,handle,source,name):
        if type(request_id) is not str or re.fullmatch("[a-f0-9]{32}",request_id) is None:
            raise ValueError("private rename request invalid")
        session=self._session(handle)
        with session.lock:
            if not decide_pressure(self._sample(),self._budget).may_start_capture or self.selection(session.selection.device_id,session.selection.address_id,session.selection.protocol)!=session.selection:
                raise PermissionError("native SFTP rename session changed")
            target=self._sftp(session).rename_target(source,name)
            with self._lock:
                now=monotonic()
                self._sftp_renames={key:value for key,value in self._sftp_renames.items() if value[0]>now}
                if self._stopping or request_id in self._sftp_rename_seen or len(self._sftp_rename_seen)>=10000 or len(self._sftp_renames)>=8:
                    raise PermissionError("private SFTP rename unavailable")
                self._sftp_rename_seen.add(request_id)
                self._sftp_renames[request_id]=(now+30,handle,session.selection,source,name,target)
            return {"source":target[0],"target":target[1],"session":session.snapshot()}

    def rename_sftp_file(self,request_id,handle):
        from netconsole.application.rail_transit.v2_native_sftp import NativeSftpRenameUnconfirmed
        if type(request_id) is not str or re.fullmatch("[a-f0-9]{32}",request_id) is None:
            raise PermissionError("private SFTP rename approval required")
        with self._lock:
            prepared=self._sftp_renames.pop(request_id,None)
            if prepared is None or prepared[0]<=monotonic() or prepared[1]!=handle:
                raise PermissionError("private SFTP rename approval unavailable or expired")
            self._sftp_write_active[id(prepared)]=handle
        try:
            session=self._session(handle)
            with session.lock:
                if (not decide_pressure(self._sample(),self._budget).may_start_capture or prepared[2]!=session.selection
                    or self.selection(session.selection.device_id,session.selection.address_id,session.selection.protocol)!=session.selection):
                    raise PermissionError("native SFTP rename exact session changed")
                try:
                    browser=self._sftp(session)
                    if browser.rename_target(prepared[3],prepared[4])!=prepared[5]:
                        raise PermissionError("native SFTP rename target changed")
                    return browser.rename_file(prepared[3],prepared[4],prepared[5],session.stop)
                except FileExistsError:return {"status":"exists"}
                except NativeSftpRenameUnconfirmed:return {"status":"unconfirmed"}
        finally:
            with self._lock:self._sftp_write_active.pop(id(prepared),None)

    def prepare_sftp_delete(self,request_id,handle,source):
        if type(request_id) is not str or re.fullmatch("[a-f0-9]{32}",request_id) is None:
            raise ValueError("private delete request invalid")
        session=self._session(handle)
        with session.lock:
            if not decide_pressure(self._sample(),self._budget).may_start_capture or self.selection(session.selection.device_id,session.selection.address_id,session.selection.protocol)!=session.selection:
                raise PermissionError("native SFTP delete session changed")
            target=self._sftp(session).delete_target(source)
            with self._lock:
                now=monotonic()
                self._sftp_deletes={key:value for key,value in self._sftp_deletes.items() if value[0]>now}
                if self._stopping or request_id in self._sftp_delete_seen or len(self._sftp_delete_seen)>=10000 or len(self._sftp_deletes)>=8:
                    raise PermissionError("private SFTP delete unavailable")
                self._sftp_delete_seen.add(request_id)
                self._sftp_deletes[request_id]=(now+30,handle,session.selection,source,target)
            return {"source":target[0],"session":session.snapshot()}

    def delete_sftp_file(self,request_id,handle):
        from netconsole.application.rail_transit.v2_native_sftp import NativeSftpDeleteUnconfirmed
        if type(request_id) is not str or re.fullmatch("[a-f0-9]{32}",request_id) is None:
            raise PermissionError("private SFTP delete approval required")
        with self._lock:
            prepared=self._sftp_deletes.pop(request_id,None)
            if prepared is None or prepared[0]<=monotonic() or prepared[1]!=handle:
                raise PermissionError("private SFTP delete approval unavailable or expired")
            self._sftp_write_active[id(prepared)]=handle
        try:
            session=self._session(handle)
            with session.lock:
                if (not decide_pressure(self._sample(),self._budget).may_start_capture or prepared[2]!=session.selection
                    or self.selection(session.selection.device_id,session.selection.address_id,session.selection.protocol)!=session.selection):
                    raise PermissionError("native SFTP delete exact session changed")
                try:
                    browser=self._sftp(session)
                    if browser.delete_target(prepared[3])!=prepared[4]:
                        raise PermissionError("native SFTP delete target changed")
                    return browser.delete_file(prepared[3],prepared[4],session.stop)
                except NativeSftpDeleteUnconfirmed:return {"status":"unconfirmed"}
        finally:
            with self._lock:self._sftp_write_active.pop(id(prepared),None)

    def _close_locked(self,session):
        session.stop.set()
        session.state="CLOSING"
        try:
            session.transport.close()
        except BaseException:
            session.state="DRAIN_UNCONFIRMED"
            return False
        session.state="CLOSED"
        session.chunk=""
        with self._lock:
            self._sessions.pop(session.handle,None)
            self._sftp_uploads={key:value for key,value in self._sftp_uploads.items() if value[1]!=session.handle}
            self._sftp_directories={key:value for key,value in self._sftp_directories.items() if value[1]!=session.handle}
            self._sftp_renames={key:value for key,value in self._sftp_renames.items() if value[1]!=session.handle}
            self._sftp_deletes={key:value for key,value in self._sftp_deletes.items() if value[1]!=session.handle}
        return True

    def close(self,handle):
        require_id(handle)
        self.admission.require_current()
        with self._lock:
            session=self._sessions.get(handle)
            if session is None:
                if handle<self._next_handle:
                    return True  # exact launch-local handle has already released
                raise PermissionError("native terminal live handle unavailable")
            session.stop.set()
        try:
            session.transport.interrupt()
        except Exception:
            pass
        if not session.lock.acquire(blocking=False):
            return False
        try:
            return self._close_locked(session)
        finally:
            session.lock.release()

    def request_shutdown(self):
        with self._lock:
            self._stopping=True
            self._sftp_uploads.clear()
            self._sftp_directories.clear()
            self._sftp_renames.clear()
            self._sftp_deletes.clear()
            sessions=list(self._sessions.values())
        for session in sessions:
            session.stop.set()
            try:
                session.transport.interrupt()
            except Exception:
                pass
            if session.lock.acquire(blocking=False):
                try:
                    self._close_locked(session)
                finally:
                    session.lock.release()

    @property
    def shutdown_drained(self):
        # Retry close for a connection that finished while the stop was pending.
        self.request_shutdown()
        with self._lock:
            return not self._sessions


class ProductTerminalPrivateRequests:
    """One-shot parent credential handoff; renderer HTTP cannot open sessions."""
    def __init__(self, owner: ProductRuntimeTerminal):
        if type(owner) is not ProductRuntimeTerminal:
            raise TypeError("exact native terminal owner required")
        self.owner=owner
        self._lock=Lock()
        self._pending={}
        self._seen=set()

    def _scope(self, selection):
        return {
            "site_id":str(self.owner.admission.enrollment.site_id),"launch_id":self.owner.admission.launch_id,
            "device_id":str(selection.device_id),"address_id":str(selection.address_id),"role":selection.role,
            "address":selection.address,"protocol":selection.protocol,
        }

    def prepare(self,request_id,device_id,address_id,protocol):
        selection=self.owner.selection(device_id,address_id,protocol)
        with self._lock:
            if request_id in self._seen or len(self._seen)>=10000 or len(self._pending)>=8:
                raise PermissionError("terminal private request already used or bounded capacity reached")
            self._seen.add(request_id)
            self._pending[request_id]=selection
        return self._scope(selection)

    def provide(self,request_id,scope,credential,cols,rows):
        with self._lock:
            selection=self._pending.pop(request_id,None)
        if selection is None or type(scope) is not dict or scope!=self._scope(selection):
            raise PermissionError("native terminal private request scope differs")
        return self.owner.open(selection,credential,cols=cols,rows=rows)

    def provide_saved(self,request_id,scope,scope_key,store,cols,rows):
        from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
        with self._lock:
            selection=self._pending.pop(request_id,None)
        if (type(store) is not ProductSshCredentialStore or store._runtime is not self.owner.admission
                or selection is None or selection.protocol!="SSH" or type(scope) is not dict or scope!=self._scope(selection)):
            raise PermissionError("native terminal saved SSH scope differs")
        status=store.status(selection.device_id,selection.address_id)
        if (not status["configured"] or status["unreadable"] or status["scope_key"]!=scope_key
                or any(status[key]!=scope[key] for key in ("site_id","device_id","address_id","role","address"))):
            raise PermissionError("native terminal saved SSH target changed")
        saved=store.resolve(selection.device_id,selection.address_id,expected_scope=scope_key)
        if saved is None:
            raise PermissionError("native terminal saved SSH unavailable")
        return self.owner.open(selection,NativeTerminalCredential(saved.port,saved.username,saved.password),cols=cols,rows=rows)

    def cancel(self,request_id):
        with self._lock:
            return self._pending.pop(request_id,None) is not None

    def discard(self):
        with self._lock:
            self._pending.clear()


def runtime_terminal_private_command(message, *, requests, site_id, launch_id, running, output, ssh_store=None):
    """Consume only explicit private commands; never echo credential data."""
    import json
    import re
    from sqlite3 import DatabaseError

    if type(message) is not dict:
        return False
    command=message.get("command")
    if command not in {"prepare-runtime-terminal","provide-runtime-terminal-credential","cancel-runtime-terminal","runtime-terminal-use-saved","prepare-runtime-sftp-upload","prepare-runtime-sftp-directory","prepare-runtime-sftp-rename","prepare-runtime-sftp-delete"}:
        return False
    request_id=message.get("request_id")
    if type(request_id) is not str or re.fullmatch("[a-f0-9]{32}",request_id) is None:
        message.clear()
        return False
    event={"prepare-runtime-terminal":"runtime-terminal-prepare",
           "provide-runtime-terminal-credential":"runtime-terminal-open",
           "cancel-runtime-terminal":"runtime-terminal-cancel","runtime-terminal-use-saved":"runtime-terminal-open",
           "prepare-runtime-sftp-upload":"runtime-sftp-upload-prepare","prepare-runtime-sftp-directory":"runtime-sftp-directory-prepare","prepare-runtime-sftp-rename":"runtime-sftp-rename-prepare","prepare-runtime-sftp-delete":"runtime-sftp-delete-prepare"}[command]
    result={"event":event,"request_id":request_id,"status":"failed"}
    try:
        if (type(requests) is not ProductTerminalPrivateRequests or not running()
                or requests.owner.admission.launch_id!=launch_id or requests.owner.admission.enrollment.site_id!=site_id):
            raise PermissionError("native terminal private launch changed")
        if command=="prepare-runtime-sftp-directory":
            if (message.keys()!={"command","request_id","site_id","launch_id","handle","directory","name"}
                  or (message["site_id"],message["launch_id"])!=(str(site_id),launch_id)
                  or type(message["handle"]) is not str or re.fullmatch("[1-9][0-9]{0,18}",message["handle"]) is None):
                raise PermissionError("private SFTP directory request scope differs")
            try:
                result["scope"]=requests.owner.prepare_sftp_directory(request_id,require_id(int(message["handle"])),message["directory"],message["name"])
                result["status"]="prepared"
            except FileExistsError:result["status"]="exists"
        elif command=="prepare-runtime-sftp-rename":
            if (message.keys()!={"command","request_id","site_id","launch_id","handle","source","name"}
                  or (message["site_id"],message["launch_id"])!=(str(site_id),launch_id)
                  or type(message["handle"]) is not str or re.fullmatch("[1-9][0-9]{0,18}",message["handle"]) is None):
                raise PermissionError("private SFTP rename request scope differs")
            try:
                result["scope"]=requests.owner.prepare_sftp_rename(request_id,require_id(int(message["handle"])),message["source"],message["name"])
                result["status"]="prepared"
            except FileExistsError:result["status"]="exists"
        elif command=="prepare-runtime-sftp-delete":
            if (message.keys()!={"command","request_id","site_id","launch_id","handle","source"}
                  or (message["site_id"],message["launch_id"])!=(str(site_id),launch_id)
                  or type(message["handle"]) is not str or re.fullmatch("[1-9][0-9]{0,18}",message["handle"]) is None):
                raise PermissionError("private SFTP delete request scope differs")
            result["scope"]=requests.owner.prepare_sftp_delete(request_id,require_id(int(message["handle"])),message["source"])
            result["status"]="prepared"
        elif command=="prepare-runtime-sftp-upload":
            if (message.keys()!={"command","request_id","site_id","launch_id","handle","directory","name","length","digest"}
                    or (message["site_id"],message["launch_id"])!=(str(site_id),launch_id)
                    or type(message["handle"]) is not str or re.fullmatch("[1-9][0-9]{0,18}",message["handle"]) is None):
                raise PermissionError("private SFTP upload request scope differs")
            try:
                result["scope"]=requests.owner.prepare_sftp_upload(request_id,require_id(int(message["handle"])),
                    message["directory"],message["name"],message["length"],message["digest"])
                result["status"]="prepared"
            except FileExistsError:
                result["status"]="exists"
        elif command=="provide-runtime-terminal-credential":
            if message.keys()!={"command","request_id","scope","port","username","password","cols","rows"}:
                raise PermissionError("native terminal credential request shape differs")
            credential=NativeTerminalCredential(message["port"],message["username"],message["password"])
            result["session"]=requests.provide(request_id,message["scope"],credential,message["cols"],message["rows"])
            result["status"]="opened"
        elif command=="runtime-terminal-use-saved":
            if message.keys()!={"command","request_id","scope","scope_key","cols","rows"} or type(message["scope_key"]) is not str or re.fullmatch("[a-f0-9]{64}",message["scope_key"]) is None:
                raise PermissionError("native terminal saved SSH request shape differs")
            result["session"]=requests.provide_saved(request_id,message["scope"],message["scope_key"],ssh_store,message["cols"],message["rows"])
            result["status"]="opened"
        else:
            common={"command","request_id","site_id","launch_id"}
            expected=common|{"device_id","address_id","protocol"} if command=="prepare-runtime-terminal" else common
            if message.keys()!=expected or (message["site_id"],message["launch_id"])!=(str(site_id),launch_id):
                raise PermissionError("native terminal request scope differs")
            if command=="prepare-runtime-terminal":
                ids=(message["device_id"],message["address_id"])
                if any(type(val) is not str or re.fullmatch("[1-9][0-9]{0,18}",val) is None for val in ids):
                    raise PermissionError("native terminal requires exact integer selectors")
                result["scope"]=requests.prepare(request_id,*(require_id(int(val)) for val in ids),message["protocol"])
                result["status"]="prepared"
            else:
                if requests.cancel(request_id):
                    result["status"]="cancelled"
    except _TerminalOpenDrainPending as exc:
        result["session"] = {**exc.session, "session_handle": str(exc.session["session_handle"]),
                             "device_id": str(exc.session["device_id"]), "address_id": str(exc.session["address_id"])}
        result["status"] = "unconfirmed"
    except (OSError,RuntimeError,TypeError,ValueError,DatabaseError,LookupError):
        pass
    finally:
        message.clear()
    output.write(json.dumps(result,separators=(",",":"))+"\n")
    output.flush()
    return True
