import { basename, isAbsolute } from 'node:path'
import { saveVerifiedNativeFile } from './persistent-verified-local-save.mjs'

const MAX = 16*1024*1024

/** Exact authenticated live terminal file; Main alone chooses local destination. */
export async function saveNativeSftpDownload({owned,handle,remotePath,isCurrent,choose,fetchImpl=fetch}) {
  if (!owned.runtimeTerminalEnabled || owned.copyReadonly || !isCurrent() ||
      typeof handle!=='string' || !/^[1-9][0-9]{0,18}$/.test(handle) || BigInt(handle)>9223372036854775807n ||
      typeof remotePath!=='string'||!remotePath.startsWith('/')||Buffer.byteLength(remotePath,'utf8')>4096
      || /[\\\u0000-\u001f\u007f]/u.test(remotePath)||remotePath.split('/').some(part=>part==='.'||part==='..')) return 'failed'
  const original=remotePath.slice(remotePath.lastIndexOf('/')+1)
  const name=original.replace(/[<>:"/\\|?*\u0000-\u001f]/gu,'_').replace(/[. ]+$/u,'').slice(0,180)
  if (!name || name==='.' || name==='..' || /^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/iu.test(name)) return 'failed'
  const selected=await choose(name)
  if (selected.canceled || !selected.filePath) return 'cancelled'
  const destination=selected.filePath
  if (!isCurrent() || !isAbsolute(destination) || !basename(destination)) return 'failed'
  return saveVerifiedNativeFile({destination,isCurrent,maxBytes:MAX,openResponse:async()=>{
      const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId,remote_path:remotePath})
      return fetchImpl(owned.baseUrl+'/api/v2/integer/terminal/sessions/'+handle+'/sftp/download?'+query,{
      redirect:'error',headers:{'X-NetConsole-Session':owned.token,'Accept-Encoding':'identity'},signal:AbortSignal.timeout(45000),
      })
  }})
}
