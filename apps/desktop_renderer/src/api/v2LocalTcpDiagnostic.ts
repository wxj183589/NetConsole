import { apiRequest } from './client'
import type { ActiveRuntimeConfig } from '../platform/types'

type Scope=NonNullable<ActiveRuntimeConfig['integerPersistentReadOnly']>
export type LocalTcpResult={target:string;port:number;resolved_ip:string;status:'open'|'closed'|'timeout'|'failed'|'cancelled';latency_ms:number|null;timestamp:string;error:string}
type Envelope={site_id:string;launch_id:string;request_token:string}
function path(scope:Scope,stop=false) {
  return '/api/v2/integer/local-diagnostic/tcp'+(stop?'/stop':'')+'?'+new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
}
function exact(scope:Scope,token:string,value:Envelope) {
  if(value.site_id!==scope.siteId||value.launch_id!==scope.launchId||value.request_token!==token) throw new Error('诊断会话范围已变化')
}
export async function requestLocalTcp(scope:Scope,token:string,target:string,port:number,timeoutMs:number) {
  const response=await apiRequest<Envelope & {result:LocalTcpResult}>(path(scope),{method:'POST',body:JSON.stringify({request_token:token,target,port,timeout_ms:timeoutMs}),coalesce:false})
  exact(scope,token,response)
  const result=response.result
  if(!result||result.target!==target||result.port!==port||!['open','closed','timeout','failed','cancelled'].includes(result.status)
    ||typeof result.error!=='string'||typeof result.timestamp!=='string'
    ||(result.timestamp===''?result.status!=='cancelled':!Number.isFinite(Date.parse(result.timestamp)))
    ||(result.resolved_ip!==''&&result.resolved_ip!==target)
    ||(result.status==='open'?(result.resolved_ip!==target||typeof result.latency_ms!=='number'||!Number.isFinite(result.latency_ms)||result.latency_ms<0):result.latency_ms!==null))
    throw new Error('诊断结果无法核实')
  return result
}
export async function stopLocalTcp(scope:Scope,token:string) {
  const response=await apiRequest<Envelope & {stop_requested:boolean}>(path(scope,true),{method:'POST',body:JSON.stringify({request_token:token}),coalesce:false})
  exact(scope,token,response)
  return response.stop_requested===true
}
