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
  } else if (result.status === 'unconfirmed' && result.drain !== undefined) {
    const { drain } = result
    if (!drain || Object.keys(drain).length !== 9 || drain.site_id !== scope.siteId || drain.launch_id !== scope.launchId
        || typeof drain.session_handle !== 'string' || !validId(drain.session_handle)
        || drain.device_id !== request.deviceId || drain.address_id !== request.addressId
        || !['PRIMARY', 'BACKUP'].includes(drain.role) || !['SSH', 'TELNET'].includes(drain.protocol)
        || typeof drain.address !== 'string' || drain.state !== 'DRAIN_UNCONFIRMED') {
      throw new Error('终端关闭范围无效')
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

export async function releaseNativeSftp(scope:NativeTerminalScope,handle:number|string) {
  const result=await apiRequest<NativeBound & {status:string}>(path(scope,handle,'/sftp'),{method:'DELETE',coalesce:false})
  verify(scope,result)
  if(!['closed','busy','unconfirmed'].includes(result.status))throw new Error('SFTP 通道释放状态未确认')
  return result.status
}

export async function listNativeSftp(scope:NativeTerminalScope,handle:number|string,remotePath:string,signal?:AbortSignal) {
  const result=await apiRequest<NativeBound & {root_path:string;path:string;items:Array<{
    name:string;remote_path:string;is_dir:boolean;file_type:string;size:number|null;modified_time:string|null;permissions:string
  }> }>(path(scope,handle,'/sftp',{remote_path:remotePath}),{signal,coalesce:false})
  verify(scope,result)
  const validPath=(p:unknown):p is string=>typeof p==='string'&&p.startsWith('/')&&!p.startsWith('//')&&!/[\\\u0000-\u001f]/u.test(p)
    && !p.split('/').some(part=>part==='.'||part==='..')
  if (!validPath(result.root_path)||!validPath(result.path)
    ||!(result.path===result.root_path||result.path.startsWith(result.root_path.replace(/\/$/,'')+'/'))
    ||(remotePath!==''&&result.path!==remotePath)||!Array.isArray(result.items)||result.items.length>1000)throw new Error('远程目录响应范围无效')
  const seen=new Set<string>()
  for(const item of result.items){
    if (!item||typeof item.name!=='string'||!item.name||item.name==='.'||item.name==='..'||/[\/\\\u0000-\u001f]/u.test(item.name)
      ||item.remote_path!==result.path.replace(/\/$/,'')+'/'+item.name||seen.has(item.remote_path)
      ||typeof item.is_dir!=='boolean'||item.is_dir!==(item.file_type==='directory')||!['file','directory','unsupported'].includes(item.file_type)
      ||(item.file_type==='file'?(!Number.isSafeInteger(item.size)||Number(item.size)<0):item.size!==null))throw new Error('远程文件条目无效')
    seen.add(item.remote_path)
  }
  return {...result,items:result.items.map(item=>({...item,category:item.file_type}))}
}

export async function downloadNativeSftp(scope:NativeTerminalScope,handle:number|string,remotePath:string) {
  ensureScope(scope)
  if(!validId(handle))throw new Error('终端连接无效')
  const action=getPlatformAdapter().downloadV2NativeSftp
  if(!action)throw new Error('原生SFTP保存不可用')
  const result=await action({handle:String(handle),remotePath})
  ensureScope(scope)
  if(!['saved','cancelled','exists','failed'].includes(result.status))throw new Error('文件保存状态未确认')
  const receipt=result.status==='saved'&&typeof result.receipt==='string'&&/^[a-f0-9]{32}$/.test(result.receipt)?result.receipt:undefined
  return {status:result.status,receipt}
}

export async function revealNativeSftp(scope:NativeTerminalScope,handle:number|string,receipt:string){
  ensureScope(scope)
  if(!validId(handle)||!/^[a-f0-9]{32}$/.test(receipt))throw new Error('保存回执无效')
  const action=getPlatformAdapter().revealV2NativeSftp
  if(!action)throw new Error('原生文件定位不可用')
  const result=await action({handle:String(handle),receipt})
  ensureScope(scope)
  return result.revealed===true
}

export async function uploadNativeSftp(scope:NativeTerminalScope,handle:number|string,remoteDirectory:string) {
  ensureScope(scope)
  if(!validId(handle))throw new Error('终端连接无效')
  const action=getPlatformAdapter().uploadV2NativeSftp
  if(!action)throw new Error('原生SFTP上传不可用')
  const result=await action({handle:String(handle),remoteDirectory})
  ensureScope(scope)
  if(!['uploaded','cancelled','exists','failed','unconfirmed'].includes(result.status))throw new Error('文件上传未确认')
  return result.status
}

export async function mkdirNativeSftp(scope:NativeTerminalScope,handle:number|string,remoteDirectory:string,name:string) {
  ensureScope(scope)
  if(!validId(handle))throw new Error('终端连接无效')
  const action=getPlatformAdapter().mkdirV2NativeSftp
  if(!action)throw new Error('原生SFTP新建目录不可用')
  const result=await action({handle:String(handle),remoteDirectory,name})
  ensureScope(scope)
  if(!['created','cancelled','exists','failed','unconfirmed'].includes(result.status))throw new Error('目录创建未确认')
  return result.status
}

export async function renameNativeSftp(scope:NativeTerminalScope,handle:number|string,remoteSource:string,name:string) {
  ensureScope(scope)
  if(!validId(handle))throw new Error('终端连接无效')
  const action=getPlatformAdapter().renameV2NativeSftp
  if(!action)throw new Error('原生SFTP改名不可用')
  const result=await action({handle:String(handle),remoteSource,name})
  ensureScope(scope)
  if(!['renamed','cancelled','exists','failed','unconfirmed'].includes(result.status))throw new Error('文件改名未确认')
  return result.status
}

export async function deleteNativeSftp(scope:NativeTerminalScope,handle:number|string,remoteSource:string) {
  ensureScope(scope)
  if(!validId(handle))throw new Error('终端连接无效')
  const action=getPlatformAdapter().deleteV2NativeSftp
  if(!action)throw new Error('原生SFTP删除不可用')
  const result=await action({handle:String(handle),remoteSource})
  ensureScope(scope)
  if(!['deleted','cancelled','failed','unconfirmed'].includes(result.status))throw new Error('文件删除未确认')
  return result.status
}

export async function saveNativeTerminalBuffer(scope:NativeTerminalScope,session:NativeTerminalViewSession,snapshot:{text:string;truncated:boolean}) {
  ensureScope(scope)
  if(![session.session_handle,session.device_id,session.address_id].every(validId))throw new Error('终端连接无效')
  const action=getPlatformAdapter().saveV2NativeTerminalSnapshot
  if(!action)throw new Error('原生终端快照保存不可用')
  const result=await action({...scope,handle:String(session.session_handle),deviceId:String(session.device_id),
    addressId:String(session.address_id),role:session.role,protocol:session.protocol,...snapshot})
  ensureScope(scope)
  if(!['saved','cancelled','exists','failed'].includes(result.status))throw new Error('终端快照保存未确认')
  return result.status
}
