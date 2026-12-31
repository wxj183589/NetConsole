"""One explicitly requested IPv4 TCP diagnostic, not a field scan or task."""
from dataclasses import asdict, replace
import errno
import ipaddress
import re
import select
import socket
from threading import Event, Lock
from time import monotonic

from fastapi import Body, FastAPI, HTTPException, Request, Response
from netconsole.services.network_tools.toolbox.ping_tools import run_tcp_ping


class _Stopped(Exception):
    pass


class LocalTcpDiagnostic:
    def __init__(self):
        self._lock=Lock()
        self._request=None
        self._stop=None
        self._shutdown_requested = False

    def run(self, token: str, address: str, port: int, timeout_ms: int):
        with self._lock:
            if self._shutdown_requested:
                raise RuntimeError("本机 TCP 检测已停止接收新请求")
            if self._request is not None:
                raise RuntimeError("本机 TCP 检测已在运行")
            stop=Event()
            self._request,self._stop=token,stop
        socket_error=None

        def connect(target, *, timeout):
            nonlocal socket_error
            if target!=(address,port):
                raise ValueError("only exact selected target")
            deadline=monotonic()+timeout
            connection=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            try:
                connection.setblocking(False)
                if stop.is_set():
                    raise _Stopped
                code=connection.connect_ex(target)
                # WSAEWOULDBLOCK (10035) and standard nonblocking socket errors.
                waiting={errno.EINPROGRESS,errno.EWOULDBLOCK,errno.EALREADY,10035,10036,10037}
                while code in waiting:
                    if stop.is_set():
                        raise _Stopped
                    remaining=deadline-monotonic()
                    if remaining<=0:
                        raise TimeoutError("TCP connection timed out")
                    _,writable,exceptional=select.select([], [connection], [connection],min(remaining,0.05))
                    if writable or exceptional:
                        code=connection.getsockopt(socket.SOL_SOCKET,socket.SO_ERROR)
                if code:
                    socket_error=code
                    raise OSError(code,"TCP connection failed")
                if stop.is_set():
                    raise _Stopped
                return connection
            except BaseException:
                connection.close()
                raise

        try:
            try:
                value=run_tcp_ping(address,port,timeout_seconds=timeout_ms/1000,socket_factory=connect)
                if value.status=="closed" and socket_error not in {errno.ECONNREFUSED,10061}:
                    value=replace(value,status="failed")
                result=asdict(value)
            except _Stopped:
                result={"target":address,"port":port,"resolved_ip":address,"status":"cancelled","latency_ms":None,"timestamp":"","error":""}
            # Exact stop acknowledgement wins only before terminal publication.
            with self._lock:
                if stop.is_set():
                    result={**result,"status":"cancelled","latency_ms":None,"error":""}
                self._request,self._stop=None,None
            return result
        finally:
            with self._lock:
                if self._request==token and self._stop is stop:
                    self._request,self._stop=None,None

    def stop(self, token: str) -> bool:
        with self._lock:
            if self._request!=token or self._stop is None:
                return False
            self._stop.set()
            return True

    def request_shutdown(self) -> None:
        with self._lock:
            self._shutdown_requested = True
            if self._stop is not None:
                self._stop.set()

    @property
    def shutdown_drained(self) -> bool:
        with self._lock:
            return self._request is None


def install_local_tcp_diagnostic(app: FastAPI, site, launch_id: str) -> LocalTcpDiagnostic:
    runner=LocalTcpDiagnostic()
    def validate(request,response,site_id,requested_launch_id,payload,keys):
        response.headers["Cache-Control"]="no-store"
        if not site.active() or site_id!=str(site.site_id) or requested_launch_id!=launch_id or sorted(request.query_params.keys())!=["requested_launch_id","site_id"] or len(request.query_params.multi_items())!=2:
            raise HTTPException(409,"本机诊断会话范围已变化")
        if type(payload) is not dict or set(payload)!=keys or type(payload["request_token"]) is not str or not re.fullmatch(r"[0-9a-f]{32}",payload["request_token"]):
            raise HTTPException(422,"本机诊断参数无效")
        return payload["request_token"]
    @app.post("/api/v2/integer/local-diagnostic/tcp")
    def tcp(request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
        token=validate(request,response,site_id,requested_launch_id,payload,{"request_token","target","port","timeout_ms"})
        try:
            if type(payload["target"]) is not str:
                raise ValueError
            address=ipaddress.IPv4Address(payload["target"])
            if address.is_unspecified or address.is_multicast or address==ipaddress.IPv4Address("255.255.255.255"):
                raise ValueError
            if type(payload["port"]) is not int or not 1<=payload["port"]<=65535 or type(payload["timeout_ms"]) is not int or not 100<=payload["timeout_ms"]<=5000:
                raise ValueError
        except ValueError:
            raise HTTPException(422,"请明确指定单个 IPv4 地址、TCP 端口与 100–5000 ms 超时") from None
        try:
            result=runner.run(token,str(address),payload["port"],payload["timeout_ms"])
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from None
        return {"site_id":site_id,"launch_id":launch_id,"request_token":token,"result":result}
    @app.post("/api/v2/integer/local-diagnostic/tcp/stop")
    def stop_tcp(request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
        token=validate(request,response,site_id,requested_launch_id,payload,{"request_token"})
        return {"site_id":site_id,"launch_id":launch_id,"request_token":token,"stop_requested":runner.stop(token)}

    return runner
