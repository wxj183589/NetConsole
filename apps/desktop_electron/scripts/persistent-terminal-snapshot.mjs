import {createHash} from 'node:crypto'
import {extname} from 'node:path'
import {saveVerifiedNativeFile} from './persistent-verified-local-save.mjs'

const MAX_TEXT_BYTES=1024*1024
const validId=value=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n

/** Save only the active renderer screen snapshot; never fetch or record terminal input/output. */
export async function saveNativeTerminalSnapshot({owned,request,isCurrent,confirm,choose,fetchImpl=fetch}) {
  if(!owned.runtimeTerminalEnabled||owned.copyReadonly||!isCurrent()||!request||
    Object.keys(request).sort().join(',')!=='addressId,deviceId,handle,launchId,protocol,role,siteId,text,truncated'||
    request.siteId!==owned.siteId||request.launchId!==owned.launchId||
    ![request.handle,request.deviceId,request.addressId].every(validId)||
    !['SSH','TELNET'].includes(request.protocol)||!['PRIMARY','BACKUP'].includes(request.role)||
    typeof request.truncated!=='boolean'||typeof request.text!=='string'||!request.text.trim()||
    /[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/u.test(request.text)||
    Buffer.byteLength(request.text,'utf8')>MAX_TEXT_BYTES)return 'failed'
  const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId})
  const headers={'X-NetConsole-Session':owned.token,'Accept-Encoding':'identity'}
  async function exactSession(){
    if(!isCurrent())return undefined
    const response=await fetchImpl(owned.baseUrl+'/api/v2/integer/terminal/sessions?'+query,
      {redirect:'error',headers,signal:AbortSignal.timeout(5000)})
    if(!response.ok||response.headers.get('cache-control')!=='no-store')return undefined
    const value=await response.json()
    if(value.site_id!==owned.siteId||value.launch_id!==owned.launchId||!Array.isArray(value.sessions))return undefined
    const matches=value.sessions.filter(row=>String(row.session_handle)===request.handle&&row.state==='OPEN'
      &&String(row.device_id)===request.deviceId&&String(row.address_id)===request.addressId
      &&row.protocol===request.protocol&&row.role===request.role&&typeof row.address==='string')
    return matches.length===1?matches[0]:undefined
  }
  try{
    const session=await exactSession()
    if(!session)return 'failed'
    if(!isCurrent()||!await confirm({address:session.address,role:session.role,protocol:session.protocol,truncated:request.truncated}))return 'cancelled'
    if(!isCurrent())return 'failed'
    const chosen=await choose('NetConsole-terminal-buffer.txt')
    if(chosen.canceled||!chosen.filePath)return 'cancelled'
    if(extname(chosen.filePath).toLowerCase()!=='.txt')return 'failed'
    const again=await exactSession()
    if(!again||again.address!==session.address||!isCurrent())return 'failed'
    const data=Buffer.from('NetConsole 当前终端显示缓冲快照（非完整会话日志）\n'+
      '只包含保存时已显示且仍保留的文本；早期滚动或清空内容无法恢复。未自动记录输入。\n'+
      (request.truncated?'本次快照已按容量上限截断（保留末尾完整行）。\n':'')+
      '\n'+request.text,'utf8')
    return await saveVerifiedNativeFile({destination:chosen.filePath,isCurrent,maxBytes:MAX_TEXT_BYTES+1024,
      openResponse:async()=>new Response(data,{headers:{'Cache-Control':'no-store','Content-Length':String(data.length),
        'X-NetConsole-Content-Sha256':createHash('sha256').update(data).digest('hex')}})})
  }catch{return 'failed'}
}
