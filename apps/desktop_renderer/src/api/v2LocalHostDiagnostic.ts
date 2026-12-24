import { apiRequest } from './client'
import type { ActiveRuntimeConfig } from '../platform/types'

type Scope=NonNullable<ActiveRuntimeConfig['integerPersistentReadOnly']>
export type HostDiagnosticKind='dns'|'traceroute'|'single_ping'|'repeat_ping'|'interfaces'|'iperf_client'|'wireless_scan'
export type HostDiagnosticResult={
  status:'completed'|'failed'|'timeout'|'cancelled'|'drain_unconfirmed'
  returncode:number|null;output:string;output_truncated:boolean
  wireless?:{scan_ref?:string;observed_at_utc?:string;status:'unavailable'|'truncated'|'observed'|'not_parsed';rows:Array<{ssid:string;bssid:string;quality:number|null;channel:number|null;phy_type:string;auth:string;encryption:string}>}
}
type Envelope={site_id:string;launch_id:string;request_token:string;kind:HostDiagnosticKind}
function path(scope:Scope,kind:HostDiagnosticKind,stop=false) {
  return '/api/v2/integer/local-diagnostic/host/'+kind+(stop?'/stop':'')+'?'+new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
}
function exact(scope:Scope,kind:HostDiagnosticKind,token:string,value:Envelope) {
  if(value.site_id!==scope.siteId||value.launch_id!==scope.launchId||value.kind!==kind||value.request_token!==token) throw new Error('诊断会话范围已变化')
}
export async function runLocalHostDiagnostic(scope:Scope,kind:HostDiagnosticKind,token:string,target:string,authorized=false,count?:number) {
  const response=await apiRequest<Envelope & {target:string;count?:number;result:HostDiagnosticResult}>(path(scope,kind),{method:'POST',body:JSON.stringify({request_token:token,target,...(kind==='iperf_client'?{authorized}:kind==='repeat_ping'?{count}:{})}),coalesce:false})
  exact(scope,kind,token,response)
  if(response.target!==target||(kind==='repeat_ping'&&response.count!==count)||!response.result||!['completed','failed','timeout','cancelled','drain_unconfirmed'].includes(response.result.status)||typeof response.result.output!=='string') throw new Error('诊断结果无法核实')
  if(kind==='wireless_scan'&&(!response.result.wireless||!Array.isArray(response.result.wireless.rows)||response.result.wireless.rows.length>256||!['unavailable','truncated','observed','not_parsed'].includes(response.result.wireless.status)))throw new Error('无线扫描结果无法核实')
  if(kind==='wireless_scan'&&response.result.wireless?.status==='observed'&&(!/^[a-f0-9]{32}$/.test(response.result.wireless.scan_ref??'')||!response.result.wireless.observed_at_utc))throw new Error('无线扫描快照无法核实')
  return response.result
}
export async function stopLocalHostDiagnostic(scope:Scope,kind:HostDiagnosticKind,token:string) {
  const response=await apiRequest<Envelope & {status:'not_owned'|'requested'|'unconfirmed'|'drained'}>(path(scope,kind,true),{method:'POST',body:JSON.stringify({request_token:token}),coalesce:false})
  exact(scope,kind,token,response)
  if(!['not_owned','requested','unconfirmed','drained'].includes(response.status)) throw new Error('停止结果无法核实')
  return response.status
}
