import { createHash, randomBytes } from 'node:crypto'
import { lstat, open, link, unlink } from 'node:fs/promises'
import { basename, dirname, isAbsolute, join } from 'node:path'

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
  let temporary, file, ownsTemporary=false
  try {
    try { await lstat(destination); return 'exists' }
    catch(error) { if (error.code!=='ENOENT') throw error }
    const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId,remote_path:remotePath})
    const response=await fetchImpl(owned.baseUrl+'/api/v2/integer/terminal/sessions/'+handle+'/sftp/download?'+query,{
      redirect:'error',headers:{'X-NetConsole-Session':owned.token,'Accept-Encoding':'identity'},signal:AbortSignal.timeout(45000),
    })
    const lengthText=response.headers.get('content-length')
    const length=Number(lengthText), expected=response.headers.get('x-netconsole-content-sha256')
    if (!response.ok || response.headers.get('cache-control')!=='no-store' || !/^[0-9]+$/.test(lengthText||'')
      || !Number.isSafeInteger(length)||length<0||length>MAX||!expected||!/^[a-f0-9]{64}$/.test(expected)||!response.body
      || !isCurrent()) { await response.body?.cancel().catch(()=>undefined); return 'failed' }
    temporary=join(dirname(destination),'.netconsole-sftp-'+randomBytes(16).toString('hex')+'.part')
    file=await open(temporary,'wx',0o600); ownsTemporary=true
    const hash=createHash('sha256')
    let written=0
    for await(const value of response.body){
      if (!isCurrent() || value.byteLength>length-written) throw new Error('native file size/scope changed')
      let offset=0
      while(offset<value.byteLength){
        const result=await file.write(value,offset,value.byteLength-offset)
        if(!result.bytesWritten)throw new Error('native file write incomplete')
        offset+=result.bytesWritten
      }
      written+=value.byteLength;hash.update(value)
    }
    if(written!==length||hash.digest('hex')!==expected||!isCurrent())throw new Error('native file digest mismatch')
    await file.sync()
    const identity=await file.stat()
    await file.close();file=undefined
    const actual=await lstat(temporary)
    if(!actual.isFile()||actual.dev!==identity.dev||actual.ino!==identity.ino||actual.size!==length)throw new Error("native file identity changed")
    // Same-directory hard-link publication is exclusive, never replaces an
    // existing target. A filesystem without this primitive fails safely.
    await link(temporary,destination)
    const published=await lstat(destination)
    if(!published.isFile()||published.dev!==identity.dev||published.ino!==identity.ino||published.size!==length)throw new Error("native publication identity changed")
    return 'saved'
  }catch(error){
    return error.code==='EEXIST'?'exists':'failed'
  }finally{
    if(file)await file.close().catch(()=>undefined)
    if(ownsTemporary&&temporary)await unlink(temporary).catch(()=>undefined)
  }
}
