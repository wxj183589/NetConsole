import type { V2NativeTerminalRequest, V2NativeTerminalResult, V2NativeTerminalSession } from '../../../desktop_electron/src/shared/bridge'
import { getPlatformAdapter, getRuntimeConfig } from '../platform/runtime'
import { apiRequest } from './client'

export interface NativeTerminalScope {
  siteId: string
  launchId: string
}
export type NativeTerminalViewSession = V2NativeTerminalSession & { deviceName: string }

const validId = (value: unknown): value is string | number => {
  if (typeof value === 'number' && !Number.isSafeInteger(value)) return false
  return (typeof value === 'number' || typeof value === 'string')
    && /^[1-9][0-9]{0,18}$/.test(String(value)) && BigInt(value) <= 9223372036854775807n
}

function ensureScope(scope: NativeTerminalScope) {
  const config=getRuntimeConfig()
  if (config.v2RuntimeTerminal !== true || config.integerPersistentReadOnly?.siteId !== scope.siteId
    || config.integerPersistentReadOnly.launchId !== scope.launchId) throw new Error('终端局点已切换')
}

function path(scope: NativeTerminalScope, handle?: number|string, suffix='', extra?: Record<string,string>): string {
  ensureScope(scope)
  if (handle !== undefined && !validId(handle)) throw new Error('终端会话无效')
  return '/api/v2/integer/terminal/sessions'+(handle===undefined?'':'/'+handle)+suffix+'?'+new URLSearchParams({
    site_id:scope.siteId,requested_launch_id:scope.launchId,...extra,
  })
}

function verify(scope: NativeTerminalScope, result: {site_id:string;launch_id:string}) {
  ensureScope(scope)
  if (result.site_id!==scope.siteId || result.launch_id!==scope.launchId) throw new Error('终端响应范围已变化')
}

export async function openNativeTerminal(scope:NativeTerminalScope, request:V2NativeTerminalRequest):Promise<V2NativeTerminalResult> {
  ensureScope(scope)
  if (!validId(request.deviceId)||!validId(request.addressId)||!['SSH','TELNET'].includes(request.protocol)) throw new Error('请选择设备和管理地址')
  const action=getPlatformAdapter().requestV2NativeTerminal
  if (!action) throw new Error('当前 V2 终端连接不可用')
  const result=await action(request)
  ensureScope(scope)
  if (result.status==='opened') {
    const session=result.session
    if (!validId(session.session_handle)||String(session.device_id)!==request.deviceId
      ||String(session.address_id)!==request.addressId||session.protocol!==request.protocol||session.state!=='OPEN') {
      throw new Error('终端未确认选定连接')
    }
  } else if (!['failed','cancelled','unconfirmed'].includes(result.status)) throw new Error('终端连接结果无效')
  return result
}

type NativeBound = {site_id:string;launch_id:string}
export async function readNativeTerminal(scope:NativeTerminalScope, handle:number|string, after:number, signal?:AbortSignal) {
  const result=await apiRequest<NativeBound & {sequence:number;data:string}>(path(scope,handle,'/output',{after_sequence:String(after)}), {signal,coalesce:false})
  verify(scope,result)
  if (!Number.isSafeInteger(result.sequence) || result.sequence<after || result.sequence>after+1 || typeof result.data!=='string'
    || result.data.length>8192 || (!!result.data)!==(result.sequence===after+1)) throw new Error('终端输出序列无效')
  return result
}

export async function sendNativeTerminal(scope:NativeTerminalScope,handle:number|string,data:string,inputKey:string) {
  const result=await apiRequest<NativeBound & {status:string}>(path(scope,handle,'/input'), {
    method:'POST',body:JSON.stringify({data,input_key:inputKey}),headers:{'Content-Type':'application/json'},
  })
  verify(scope,result)
  if (result.status!=='accepted') throw new Error('终端输入投递未确认')
}
export async function resizeNativeTerminal(scope:NativeTerminalScope,handle:number|string,cols:number,rows:number) {
  const result=await apiRequest<NativeBound & {status:string}>(path(scope,handle,'/resize'), {
    method:'POST',body:JSON.stringify({cols,rows}),headers:{'Content-Type':'application/json'},
  })
  verify(scope,result)
  if (result.status!=='accepted') throw new Error('终端窗口调整未确认')
}
export async function closeNativeTerminal(scope:NativeTerminalScope,handle:number|string) {
  const result=await apiRequest<NativeBound & {status:string}>(path(scope,handle), {method:'DELETE'})
  verify(scope,result)
  if (!['closed','drain_pending'].includes(result.status)) throw new Error('终端关闭状态未确认')
  return result.status
}
