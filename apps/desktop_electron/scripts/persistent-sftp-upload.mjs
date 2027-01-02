import { createHash } from 'node:crypto'
import { lstat,open } from 'node:fs/promises'
import { basename,isAbsolute } from 'node:path'
import { posix } from 'node:path'

const MAX=16*1024*1024
const integer=value=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
const validRemote=path=>typeof path==='string'&&path.startsWith('/')&&!path.startsWith('//')
  && Buffer.byteLength(path,'utf8')<=4096 && !/[\\\p{Cc}\p{Cf}]/u.test(path) && posix.normalize(path)===path

/** Main owns the local file chooser and exact explicit remote write confirmation. */
export async function uploadNativeSftpFile({owned,handle,remoteDirectory,isCurrent,choose,confirm,fetchImpl=fetch}) {
  if(!owned.runtimeTerminalEnabled||!owned.prepareRuntimeSftpUpload||owned.copyReadonly||!isCurrent()
      ||!integer(handle)||!validRemote(remoteDirectory))return 'failed'
  const pick=await choose()
  if(pick.canceled||pick.filePaths.length!==1)return 'cancelled'
  const localPath=pick.filePaths[0],name=basename(localPath)
  if(!isCurrent()||!isAbsolute(localPath)||!name||name.startsWith('.')||Buffer.byteLength(name,'utf8')>255||/[\\/\p{Cc}\p{Cf}]/u.test(name))return 'failed'
  const remotePath=posix.join(remoteDirectory,name)
  let file,body,dispatched=false
  try{
    const original=await lstat(localPath)
    if(!original.isFile()||original.isSymbolicLink()||original.size>MAX||original.size<0)return 'failed'
    file=await open(localPath,'r')
    const stat=await file.stat()
    const same=(a,b)=>a.isFile()&&b.isFile()&&a.dev===b.dev&&a.ino===b.ino&&a.size===b.size&&a.mtimeMs===b.mtimeMs&&a.ctimeMs===b.ctimeMs
    if(!same(stat,original))return 'failed'
    body=Buffer.alloc(stat.size)
    let count=0
    while(count<body.length){
      const result=await file.read(body,count,body.length-count,count)
      if(!result.bytesRead||!isCurrent())return 'failed'
      count+=result.bytesRead
    }
    if((await file.read(Buffer.alloc(1),0,1,count)).bytesRead||!same(stat,await file.stat())||!same(stat,await lstat(localPath)))return 'failed'
    await file.close();file=undefined
    const digest=createHash('sha256').update(body).digest('hex')
    const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId})
    const headers={'X-NetConsole-Session':owned.token,'Accept-Encoding':'identity'}
    const response=await fetchImpl(owned.baseUrl+'/api/v2/integer/terminal/sessions?'+query,{redirect:'error',headers,signal:AbortSignal.timeout(5000)})
    if(!response.ok||response.headers.get('cache-control')!=='no-store')return 'failed'
    const value=await response.json()
    if(value.site_id!==owned.siteId||value.launch_id!==owned.launchId||!Array.isArray(value.sessions))return 'failed'
    const matches=value.sessions.filter(row=>String(row.session_handle)===handle&&row.protocol==='SSH'&&row.state==='OPEN')
    if(matches.length!==1)return 'failed'
    const session=matches[0]
    if(!['PRIMARY','BACKUP'].includes(session.role)||typeof session.address!=='string'||!integer(String(session.device_id))||!integer(String(session.address_id)))return 'failed'
    if(!isCurrent()||!(await confirm({localPath,remotePath,address:session.address,role:session.role,bytes:stat.size})))return 'cancelled'
    if(!isCurrent()||!same(stat,await lstat(localPath)))return 'failed'
    const prepared=await owned.prepareRuntimeSftpUpload(handle,remoteDirectory,name,body.length,digest)
    if(typeof prepared==='string')return prepared==='exists'?'exists':'failed'
    const scope=prepared.scope
    if(scope.target!==remotePath||String(scope.session.session_handle)!==handle
        ||String(scope.session.device_id)!==String(session.device_id)||String(scope.session.address_id)!==String(session.address_id)
        ||scope.session.role!==session.role||scope.session.address!==session.address||scope.session.protocol!=='SSH'
        ||scope.session.state!=='OPEN'||!isCurrent())return 'failed'
    dispatched=true
    const upload=await fetchImpl(owned.baseUrl+'/api/v2/integer/terminal/sessions/'+handle+'/sftp/upload?'+query,{
      method:'POST',redirect:'error',headers:{...headers,'Content-Type':'application/octet-stream',
        'Content-Length':String(body.length),'X-NetConsole-Sftp-Request':prepared.requestId},
      body,signal:AbortSignal.timeout(90000),
    })
    if(!upload.ok||upload.headers.get('cache-control')!=='no-store')return 'unconfirmed'
    const outcome=await upload.json()
    if(outcome.site_id!==owned.siteId||outcome.launch_id!==owned.launchId)return 'unconfirmed'
    if(outcome.status==='exists')return 'exists'
    if(outcome.status==='unconfirmed')return 'unconfirmed'
    if(outcome.status!=='uploaded'||outcome.remote_path!==remotePath||outcome.size!==body.length||outcome.sha256!==digest)return 'unconfirmed'
    return 'uploaded'
  }catch{return dispatched?'unconfirmed':'failed'}
  finally{if(file)await file.close().catch(()=>undefined);if(body)body.fill(0)}
}
