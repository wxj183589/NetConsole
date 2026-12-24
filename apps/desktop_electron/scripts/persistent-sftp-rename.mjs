import {posix} from 'node:path'
const integer=value=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
const validRemote=path=>typeof path==='string'&&path.startsWith('/')&&!path.startsWith('//')
  &&Buffer.byteLength(path,'utf8')<=4096&&!/[\\\p{Cc}\p{Cf}]/u.test(path)&&posix.normalize(path)===path
const validName=name=>typeof name==='string'&&name.length>0&&!name.startsWith('.')&&Buffer.byteLength(name,'utf8')<=255&&!/[\\/\p{Cc}\p{Cf}]/u.test(name)

/** The exact live SSH selection and explicit Main confirmation precede a one-use private rename. */
export async function renameNativeSftpFile({owned,handle,remoteSource,name,isCurrent,confirm,fetchImpl=fetch}){
  if(!owned.runtimeTerminalEnabled||!owned.prepareRuntimeSftpRename||owned.copyReadonly||!isCurrent()
      ||!integer(handle)||!validRemote(remoteSource)||!validName(name))return 'failed'
  const target=posix.join(posix.dirname(remoteSource),name)
  if(!validRemote(target))return 'failed'
  const query=new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId})
  const headers={'X-NetConsole-Session':owned.token,'Accept-Encoding':'identity'}
  let dispatched=false
  try{
    const response=await fetchImpl(owned.baseUrl+'/api/v2/integer/terminal/sessions?'+query,{redirect:'error',headers,signal:AbortSignal.timeout(5000)})
    if(!response.ok||response.headers.get('cache-control')!=='no-store')return 'failed'
    const value=await response.json()
    if(value.site_id!==owned.siteId||value.launch_id!==owned.launchId||!Array.isArray(value.sessions))return 'failed'
    const matches=value.sessions.filter(row=>String(row.session_handle)===handle&&row.protocol==='SSH'&&row.state==='OPEN')
    if(matches.length!==1)return 'failed'
    const session=matches[0]
    if(!['PRIMARY','BACKUP'].includes(session.role)||typeof session.address!=='string'||!integer(String(session.device_id))||!integer(String(session.address_id)))return 'failed'
    if(!isCurrent()||!(await confirm({remoteSource,remotePath:target,address:session.address,role:session.role})))return 'cancelled'
    if(!isCurrent())return 'failed'
    const prepared=await owned.prepareRuntimeSftpRename(handle,remoteSource,name)
    if(typeof prepared==='string')return prepared==='exists'?'exists':'failed'
    const scope=prepared.scope
    if(scope.source!==remoteSource||scope.target!==target||String(scope.session.session_handle)!==handle
        ||String(scope.session.device_id)!==String(session.device_id)||String(scope.session.address_id)!==String(session.address_id)
        ||scope.session.role!==session.role||scope.session.address!==session.address||scope.session.protocol!=='SSH'
        ||scope.session.state!=='OPEN'||!isCurrent())return 'failed'
    dispatched=true
    const mkdir=await fetchImpl(owned.baseUrl+'/api/v2/integer/terminal/sessions/'+handle+'/sftp/rename?'+query,
      {method:'POST',redirect:'error',headers:{...headers,'X-NetConsole-Sftp-Rename-Request':prepared.requestId},signal:AbortSignal.timeout(45000)})
    if(!mkdir.ok||mkdir.headers.get('cache-control')!=='no-store')return 'unconfirmed'
    const outcome=await mkdir.json()
    if(outcome.site_id!==owned.siteId||outcome.launch_id!==owned.launchId)return 'unconfirmed'
    if(outcome.status==='exists')return 'exists'
    if(outcome.status!=='renamed'||outcome.remote_path!==target)return 'unconfirmed'
    return 'renamed'
  }catch{return dispatched?'unconfirmed':'failed'}
}
