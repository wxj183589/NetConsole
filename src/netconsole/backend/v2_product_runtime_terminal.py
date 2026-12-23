"""Live native interactive terminal owner, no legacy repository or history identity."""
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event, Lock, RLock

from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure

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
    from netconsole.services.netmiko_connection import ConnectionTarget
    from netconsole.services.terminal_transports import NativeDirectSshInteractiveTransport, NativeDirectTelnetInteractiveTransport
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
    sequence: int = 0
    chunk: str = field(default="", repr=False)
    sftp_browser: object | None = field(default=None, repr=False)

    def snapshot(self):
        return {
            "session_handle": encode_id(self.handle), "device_id": encode_id(self.selection.device_id),
            "address_id": encode_id(self.selection.address_id), "role": self.selection.role,
            "address": self.selection.address, "protocol": self.selection.protocol, "state": self.state,
        }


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

    def open(self, selection: NativeTerminalSelection, credential: NativeTerminalCredential, *, cols=120, rows=32):
        """Trusted parent only; renderer never sends a raw host or credential to HTTP."""
        self._dimensions(cols, rows)
        if (type(selection) is not NativeTerminalSelection or type(credential) is not NativeTerminalCredential
                or (selection.protocol == "SSH" and not credential.username)):
            raise PermissionError("native terminal selected endpoint or credential invalid")
        if self.selection(selection.device_id,selection.address_id,selection.protocol)!=selection:
            raise PermissionError("native terminal selected address changed")
        with self._lock:
            if self._stopping or len(self._sessions)>=_MAX_LIVE or not decide_pressure(self._sample(),self._budget).may_start_capture:
                raise RuntimeError("native terminal admission unavailable")
            handle = require_id(self._next_handle)
            self._next_handle += 1
            transport = self._factory(selection,credential)
            session = _Session(handle,selection,transport)
            session.lock.acquire()
            self._sessions[handle]=session
        try:
            if session.stop.is_set():
                raise InterruptedError("native terminal opening cancelled")
            transport.connect(cols,rows)
            if session.stop.is_set() or self.selection(selection.device_id,selection.address_id,selection.protocol)!=selection:
                raise PermissionError("native terminal scope changed during connection")
            session.state="OPEN"
            return session.snapshot()
        except BaseException:
            self._close_locked(session)
            raise RuntimeError("native terminal connection unavailable") from None
        finally:
            session.lock.release()

    def _session(self, handle):
        require_id(handle)
        self.admission.require_current()
        with self._lock:
            session = self._sessions.get(handle)
            if session is None:
                raise PermissionError("native terminal live handle unavailable")
            return session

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
        if session.sftp_browser is None:
            session.sftp_browser=NativeSftpBrowser(session.transport.open_sftp_channel())
        return session.sftp_browser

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
    if command not in {"prepare-runtime-terminal","provide-runtime-terminal-credential","cancel-runtime-terminal","runtime-terminal-use-saved"}:
        return False
    request_id=message.get("request_id")
    if type(request_id) is not str or re.fullmatch("[a-f0-9]{32}",request_id) is None:
        message.clear()
        return False
    event={"prepare-runtime-terminal":"runtime-terminal-prepare",
           "provide-runtime-terminal-credential":"runtime-terminal-open",
           "cancel-runtime-terminal":"runtime-terminal-cancel","runtime-terminal-use-saved":"runtime-terminal-open"}[command]
    result={"event":event,"request_id":request_id,"status":"failed"}
    try:
        if (type(requests) is not ProductTerminalPrivateRequests or not running()
                or requests.owner.admission.launch_id!=launch_id or requests.owner.admission.enrollment.site_id!=site_id):
            raise PermissionError("native terminal private launch changed")
        if command=="provide-runtime-terminal-credential":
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
    except (OSError,RuntimeError,TypeError,ValueError,DatabaseError,LookupError):
        pass
    finally:
        message.clear()
    output.write(json.dumps(result,separators=(",",":"))+"\n")
    output.flush()
    return True
