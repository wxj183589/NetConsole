import { basename, dirname, isAbsolute } from 'node:path'
import { randomBytes } from 'node:crypto'
import { lstat, realpath } from 'node:fs/promises'
import { saveVerifiedNativeFile } from './persistent-verified-local-save.mjs'

const MAX = 16*1024*1024

/** Exact authenticated live terminal file; Main alone chooses local destination. */
export async function saveNativeSftpDownload({owned,handle,remotePath,isCurrent,choose,fetchImpl=fetch,onPublished}) {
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
  return saveVerifiedNativeFile({destination,isCurrent,maxBytes:MAX,onPublished,openResponse:async()=>{
      const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId,remote_path:remotePath})
      return fetchImpl(owned.baseUrl+'/api/v2/integer/terminal/sessions/'+handle+'/sftp/download?'+query,{
      redirect:'error',headers:{'X-NetConsole-Session':owned.token,'Accept-Encoding':'identity'},signal:AbortSignal.timeout(45000),
      })
  }})
}

/** Bounded in-memory receipts for this Main product window only. No path from Renderer. */
export function createNativeSftpSavedReceipts() {
  const receipts=new Map()
  return {
    remember(handle,proof){
      const receipt=randomBytes(16).toString('hex')
      receipts.set(receipt,{handle,...proof})
      if(receipts.size>16)receipts.delete(receipts.keys().next().value)
      return receipt
    },
    async reveal(handle,receipt,isCurrent,show){
      if(!isCurrent()||typeof receipt!=='string'||!/^[a-f0-9]{32}$/.test(receipt))return false
      const proof=receipts.get(receipt)
      if(!proof||proof.handle!==handle)return false
      try{
        const parent=dirname(proof.destination)
        const [canonical,dir,file]=await Promise.all([realpath(parent),lstat(parent),lstat(proof.destination)])
        if(!isCurrent()||canonical!==parent||!dir.isDirectory()||dir.isSymbolicLink()
          ||dir.dev!==proof.parentDev||dir.ino!==proof.parentIno||!file.isFile()||file.isSymbolicLink()
          ||file.dev!==proof.dev||file.ino!==proof.ino||file.size!==proof.size||file.mtimeMs!==proof.mtimeMs)return false
        show(proof.destination)
        return true
      }catch{return false}
    },
  }
}
