import { createHash, randomBytes } from 'node:crypto'
import { lstat, open, link, unlink, realpath } from 'node:fs/promises'
import { basename, dirname, isAbsolute, join } from 'node:path'

/** Authenticated bounded response to an exclusively created user-selected local file. */
export async function saveVerifiedNativeFile({destination,isCurrent,maxBytes,openResponse,onPublished}) {
  if (!isCurrent() || typeof destination!=='string' || !isAbsolute(destination) || !basename(destination)
      || (process.platform==='win32' && !/^[a-z]:[\\/]/iu.test(destination))) return 'failed'
  let temporary, file, response, temporaryIdentity, ownsTemporary=false
  try {
    const chosenParent=dirname(destination)
    const canonicalParent=await realpath(chosenParent)
    const parentId=await lstat(canonicalParent)
    if(!parentId.isDirectory()||parentId.isSymbolicLink()
        ||(process.platform==='win32'&&!/^[a-z]:[\\/]/iu.test(canonicalParent)))return 'failed'
    destination=join(canonicalParent,basename(destination))
    const parentCurrent=async()=>{
      if(await realpath(chosenParent)!==canonicalParent)return false
      const value=await lstat(canonicalParent)
      return value.isDirectory()&&value.dev===parentId.dev&&value.ino===parentId.ino
    }
    try { await lstat(destination); return 'exists' }
    catch(error) { if (error.code!=='ENOENT') throw error }
    response=await openResponse()
    const lengthText=response.headers.get('content-length')
    const length=Number(lengthText), expected=response.headers.get('x-netconsole-content-sha256')
    if (!response.ok || response.headers.get('cache-control')!=='no-store' || !/^[0-9]+$/.test(lengthText||'')
      || !Number.isSafeInteger(length)||length<0||length>maxBytes||!expected||!/^[a-f0-9]{64}$/.test(expected)||!response.body
      || !isCurrent()) { await response.body?.cancel().catch(()=>undefined); return 'failed' }
    if(!await parentCurrent())throw new Error('selected local directory changed')
    temporary=join(dirname(destination),'.netconsole-verified-'+randomBytes(16).toString('hex')+'.part')
    file=await open(temporary,'wx',0o600); ownsTemporary=true; temporaryIdentity=await file.stat()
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
    if(!isCurrent()||!await parentCurrent())throw new Error('selected local directory changed before publication')
    await link(temporary,destination)
    const published=await lstat(destination)
    if(!published.isFile()||published.dev!==identity.dev||published.ino!==identity.ino||published.size!==length)throw new Error("native publication identity changed")
    // Optional transient receipt is only issued after verified exclusive publication.
    if(onPublished&&isCurrent())try{onPublished({destination,dev:published.dev,ino:published.ino,size:published.size,mtimeMs:published.mtimeMs,parentDev:parentId.dev,parentIno:parentId.ino})}catch{/* Save remains confirmed. */}
    return 'saved'
  }catch(error){
    return error.code==='EEXIST'?'exists':'failed'
  }finally{
    if(file)await file.close().catch(()=>undefined)
    if(response?.body)await response.body.cancel().catch(()=>undefined)
    if(ownsTemporary&&temporary&&temporaryIdentity){
      try{
        const item=await lstat(temporary)
        if(item.dev===temporaryIdentity.dev&&item.ino===temporaryIdentity.ino&&item.isFile())await unlink(temporary)
      }catch{/* Preserve unconfirmed unrelated files. */}
    }
  }
}
