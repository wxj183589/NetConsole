"""Explicit single-target Ping / DNS / trace diagnostics using fixed native utilities."""
from __future__ import annotations

import ipaddress
import locale
import re
import subprocess
from hashlib import sha256
from datetime import datetime, timezone
from secrets import token_hex
from threading import Lock, Event, Thread
from time import monotonic

from fastapi import Body, FastAPI, HTTPException, Request, Response
from netconsole.services.network_tools.host_diagnostics import host_diagnostic_command
from netconsole.utils.text_encoding import decode_bytes_with_fallback

_MAX_OUTPUT=64*1024
_TIMEOUT=25.0


class _Capture:
    """Drain the owned pipe continuously; only retain a bounded display prefix."""
    def __init__(self, stream):
        self.stream=stream
        self.data=bytearray()
        self.truncated=False
        self.failed=False
        self.thread=Thread(target=self._read,daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while True:
                chunk=self.stream.read(4096)
                if not chunk:
                    break
                remaining=_MAX_OUTPUT-len(self.data)
                if len(chunk)>remaining:
                    self.truncated=True
                self.data.extend(chunk[:remaining])
        except OSError:
            self.failed=True
        finally:
            self.stream.close()

    def join(self):
        self.thread.join(2)
        return not self.thread.is_alive()


class LocalHostDiagnostic:
    def __init__(self):
        self.lock=Lock()
        self.request=None
        self.event=None
        self.process=None
        self.uncertain=False
        self.capture=None
        self.recovering=False
        self.closing=False
        self.wireless_snapshot=None

    @staticmethod
    def _join(process,capture):
        """Only completed native wait and owned pipe drain prove exit."""
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
        try:
            process.wait(timeout=2)
        except (OSError,subprocess.TimeoutExpired):
            return False
        if capture is None:
            if process.stdout is not None:
                process.stdout.close()
            return process.poll() is not None
        return process.poll() is not None and capture.join()

    def run(self,kind,token,target,count=None):
        command=host_diagnostic_command(kind,target,count=count) if kind=="repeat_ping" else host_diagnostic_command(kind,target)
        with self.lock:
            if self.closing or self.request is not None:
                raise RuntimeError("已有本机诊断尚未结束")
            if kind=="wireless_scan":
                self.wireless_snapshot=None
            stop=Event()
            self.request,self.event,self.process,self.capture,self.uncertain=(kind,token),stop,None,None,False
        process=capture=None
        try:
            if stop.is_set():
                return {"status":"cancelled","returncode":None,"output":"","output_truncated":False}
            process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            with self.lock:
                self.process=process
            capture=_Capture(process.stdout)
            with self.lock:
                self.capture=capture
            deadline=monotonic()+_TIMEOUT
            status="completed"
            while True:
                if stop.is_set() or monotonic()>=deadline:
                    status="cancelled" if stop.is_set() else "timeout"
                    if not self._join(process,capture):
                        return self._unconfirmed()
                    break
                try:
                    process.wait(timeout=min(0.1,max(0.001,deadline-monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    continue
            if process.poll() is None or not capture.join():
                return self._unconfirmed()
            if status=="completed" and (process.returncode!=0 or capture.failed):
                status="failed"
            with self.lock:
                if stop.is_set():
                    status="cancelled"
                result=self._result(status,process.returncode,capture)
                if kind=="wireless_scan":
                    wireless=_wireless_observations(result)
                    if wireless["status"]=="observed":
                        scan_ref=token_hex(16)
                        observed=datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                        # Immutable copy of the latest finite observation only.
                        self.wireless_snapshot=(scan_ref,observed,tuple(dict(row) for row in wireless["rows"]))
                        wireless.update(scan_ref=scan_ref,observed_at_utc=observed)
                    result["wireless"]=wireless
                self.request=self.event=self.process=self.capture=None
                return result
        except (OSError,RuntimeError):
            if process is not None:
                if not self._join(process,capture):
                    return self._unconfirmed()
                if capture is not None:
                    return self._result("failed",process.returncode,capture)
                return {"status":"failed","returncode":process.returncode,"output":"无法启动诊断输出接收","output_truncated":False}
            return {"status":"failed","returncode":None,"output":"无法启动本机系统诊断程序","output_truncated":False}
        finally:
            with self.lock:
                if self.event is stop and not self.uncertain:
                    self.request=self.event=self.process=self.capture=None

    @staticmethod
    def _result(status,code,capture):
        text=decode_bytes_with_fallback(bytes(capture.data),encodings=("utf-8","oem",locale.getpreferredencoding(False))).text.strip()
        return {"status":status,"returncode":code,"output":text,"output_truncated":capture.truncated}

    def _unconfirmed(self):
        with self.lock:
            self.uncertain=True
        return {"status":"drain_unconfirmed","returncode":None,"output":"原诊断进程退出尚未确认","output_truncated":False}

    def stop(self,kind,token):
        with self.lock:
            if self.request!=(kind,token):
                return "not_owned"
            self.event.set()
            if not self.uncertain:
                return "requested"
            if self.recovering:
                return "unconfirmed"
            self.recovering=True
            process,event,capture=self.process,self.event,self.capture
        try:
            if not self._join(process,capture):
                return "unconfirmed"
            with self.lock:
                if self.event is event:
                    self.request=self.event=self.process=self.capture=None
                    self.uncertain=False
            return "drained"
        finally:
            with self.lock:
                self.recovering=False


    def wireless_export(self,scan_ref,indices):
        with self.lock:
            if self.closing or self.wireless_snapshot is None or self.wireless_snapshot[0]!=scan_ref:
                raise ValueError("无线扫描记录已失效，请重新扫描")
            _,observed,rows=self.wireless_snapshot
            if any(index<0 or index>=len(rows) for index in indices):
                raise ValueError("无线扫描选择超出本次观测")
            return observed,[dict(rows[index]) for index in indices],len(rows)

    def request_shutdown(self):
        with self.lock:
            self.closing=True
            self.wireless_snapshot=None
            if self.event is not None:
                self.event.set()

    @property
    def shutdown_drained(self):
        self.request_shutdown()
        with self.lock:
            if self.request is None:
                return True
            if not self.uncertain:
                return False
            kind,token=self.request
        return self.stop(kind,token)=="drained"


def _wireless_observations(result):
    # The existing netsh parser is pure. Only explicitly reported fields
    # are returned; no RSSI/frequency approximation or inferred AP identity.
    if result["status"] != "completed":
        return {"status":"unavailable","rows":[]}
    if result["output_truncated"]:
        return {"status":"truncated","rows":[]}
    from netconsole.services.network_tools.netsh_wireless_scanner import parse_netsh_networks
    rows=[]
    for item in parse_netsh_networks(result["output"]):
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}",item.bssid):
            continue
        if len(rows)>=256:
            return {"status":"truncated","rows":rows}
        rows.append({
            "ssid":item.ssid,"bssid":item.bssid,"quality":item.quality if item.quality is not None and 0 <= item.quality <= 100 else None,
            "channel":item.raw.get("channel"),"phy_type":item.phy_type,"auth":item.auth,"encryption":item.encryption,
        })
    return {"status":"observed" if rows else "not_parsed","rows":rows}


def install_local_host_diagnostic(app:FastAPI,site,launch_id:str):
    owner=LocalHostDiagnostic()
    def scope(request,response,site_id,requested_launch_id,kind,payload,keys):
        response.headers["Cache-Control"]="no-store"
        if kind not in ("dns","traceroute","single_ping","repeat_ping","interfaces","iperf_client","wireless_scan"):
            raise HTTPException(404,"未接管的网络诊断")
        if not site.active() or site_id!=str(site.site_id) or requested_launch_id!=launch_id or sorted(key for key,_ in request.query_params.multi_items())!=["requested_launch_id","site_id"]:
            raise HTTPException(409,"本机诊断会话范围已变化")
        if type(payload) is not dict or set(payload)!=keys or type(payload["request_token"]) is not str or not re.fullmatch(r"[0-9a-f]{32}",payload["request_token"]):
            raise HTTPException(422,"本机诊断参数无效")
        return payload["request_token"]

    @app.post("/api/v2/integer/local-diagnostic/host/{kind}")
    def run(kind:str,request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
        keys={"request_token","target","authorized"} if kind=="iperf_client" else {"request_token","target","count"} if kind=="repeat_ping" else {"request_token","target"}
        token=scope(request,response,site_id,requested_launch_id,kind,payload,keys)
        if kind=="iperf_client" and payload["authorized"] is not True:
            raise HTTPException(422,"请确认已获得目标流量测试授权")
        target=payload["target"]
        if type(target) is not str or not target or target.strip()!=target or len(target)>253 or any(ord(c)<32 or ord(c)==127 for c in target):
            raise HTTPException(422,"请输入单个明确诊断目标")
        try:
            if kind in ("traceroute","single_ping","repeat_ping"):
                address=ipaddress.ip_address(target)
                if "%" in target or address.is_unspecified or address.is_multicast or str(address)=="255.255.255.255":
                    raise ValueError("请输入单个有效 IP 地址")
            if kind in ("interfaces","wireless_scan") and target!="local":
                raise ValueError("本机诊断不允许指定远程目标")
            count=payload.get("count")
            if kind=="repeat_ping" and (type(count) is not int or not 2<=count<=10):
                raise ValueError("有限连续 Ping 次数须为 2–10")
            result=owner.run(kind,token,target,count)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from None
        if kind=="wireless_scan" and "wireless" not in result:
            result["wireless"]=_wireless_observations(result)
        return {"site_id":site_id,"launch_id":launch_id,"request_token":token,"kind":kind,"target":target,**({"count":count} if kind=="repeat_ping" else {}),"result":result}

    @app.post("/api/v2/integer/local-diagnostic/host/{kind}/stop")
    def stop(kind:str,request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
        token=scope(request,response,site_id,requested_launch_id,kind,payload,{"request_token"})
        return {"site_id":site_id,"launch_id":launch_id,"request_token":token,"kind":kind,"status":owner.stop(kind,token)}

    @app.get("/api/v2/integer/local-diagnostic/wireless-export")
    def export(request:Request,site_id:str,requested_launch_id:str,scan_ref:str,rows:str,format:str):
        if not site.active() or site_id!=str(site.site_id) or requested_launch_id!=launch_id:
            raise HTTPException(409,"无线扫描会话范围已变化")
        if sorted(key for key,_ in request.query_params.multi_items())!=["format","requested_launch_id","rows","scan_ref","site_id"] or not re.fullmatch(r"[0-9a-f]{32}",scan_ref) or format not in ("csv","xlsx"):
            raise HTTPException(422,"无线扫描导出参数无效")
        values=rows.split(",")
        if not 1<=len(values)<=256 or len(set(values))!=len(values) or any(not re.fullmatch(r"0|[1-9][0-9]{0,2}",v) for v in values):
            raise HTTPException(422,"请选择本次无线观测")
        try:
            observed,selected,total=owner.wireless_export(scan_ref,[int(v) for v in values])
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None
        from netconsole.backend.v2_local_wireless_export import build_wireless_observation_export
        data,media=build_wireless_observation_export(format,site_id,observed,selected,total)
        if not site.active():
            raise HTTPException(409,"无线扫描会话范围已变化")
        return Response(data,media_type=media,headers={"Cache-Control":"no-store",
            "Content-Disposition":f'attachment; filename="NetConsole-V2-wireless-observation.{format}"',
            "X-NetConsole-Wireless-SHA256":sha256(data).hexdigest()})

    return owner
