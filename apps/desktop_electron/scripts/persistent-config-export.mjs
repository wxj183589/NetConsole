import { createHash } from 'node:crypto'
import { saveVerifiedNativeFile } from './persistent-verified-local-save.mjs'

const validId=value=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
const exact=(value,keys)=>value&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).sort().join(',')===keys
const validSelection=value=>exact(value,'addressId,configType,deviceId,taskId')&&[value.deviceId,value.addressId,value.taskId].every(validId)
  && ['running','saved'].includes(value.configType)

/** Strict config-only backend request. Renderer never supplies file data/path or arbitrary API URL. */
export function validateNativeConfigExport(request){
  if(request?.kind==='batch'&&request.format==='zip'&&exact(request,'format,kind,selections')
      &&Array.isArray(request.selections)&&request.selections.length>=2&&request.selections.length<=64
      &&request.selections.every(validSelection)) {
    const keys=request.selections.map(value=>[value.deviceId,value.addressId,value.taskId,value.configType].join(':'))
    if(new Set(keys).size===keys.length&&request.selections.every(value=>
      value.deviceId===request.selections[0].deviceId&&value.addressId===request.selections[0].addressId))return request
  }
  if(!request||!['txt','json'].includes(request.format))throw new Error('Invalid native config export format')
  if(request.kind==='snapshot'&&exact(request,'format,kind,snapshot')&&validSelection(request.snapshot))return request
  if(request.kind==='comparison'&&exact(request,'format,kind,left,right')&&validSelection(request.left)&&validSelection(request.right)
      &&[request.left.deviceId,request.left.addressId,request.left.taskId,request.left.configType].join(':')!==
        [request.right.deviceId,request.right.addressId,request.right.taskId,request.right.configType].join(':'))return request
  throw new Error('Invalid native config export selection')
}

export async function saveNativeConfigExport({owned,request,isCurrent,choose,fetchImpl=fetch}) {
  if(owned.copyReadonly||!owned.runtimeCollectionOperations?.includes('config-snapshot')||!isCurrent())return 'failed'
  let selected
  try{selected=validateNativeConfigExport(request)}catch{return 'failed'}
  if(selected.kind==='batch')return saveNativeConfigBatchExport({owned,request:selected,isCurrent,choose,fetchImpl})
  const left=selected.kind==='snapshot'?selected.snapshot:selected.left
  const keys={kind:selected.kind,site_id:owned.siteId,launch_id:owned.launchId,device_id:left.deviceId,address_id:left.addressId,
    task_id:left.taskId,config_type:left.configType,format:selected.format}
  if(selected.kind==='comparison')Object.assign(keys,{right_device_id:selected.right.deviceId,right_address_id:selected.right.addressId,
    right_task_id:selected.right.taskId,right_config_type:selected.right.configType})
  const expectedKey=createHash('sha256').update(JSON.stringify(Object.fromEntries(Object.entries(keys).sort(([a],[b])=>a<b?-1:a>b?1:0)))).digest('hex')
  const params=new URLSearchParams({site_id:keys.site_id,requested_launch_id:keys.launch_id,device_id:keys.device_id,address_id:keys.address_id,
    config_type:keys.config_type,format:keys.format})
  const base='/api/v2/integer/catalog/config-snapshot'
  let endpoint=base+'/'+left.taskId+'/export'
  if(selected.kind==='comparison'){
    endpoint=base+'/compare/export'
    for(const key of ['task_id','right_device_id','right_address_id','right_task_id','right_config_type'])params.set(key,keys[key])
  }
  const name=(selected.kind==='snapshot'?'NetConsole-配置-'+left.configType:'NetConsole-配置差异')+'.'+selected.format
  const chosen=await choose(name,selected.format)
  if(chosen.canceled||!chosen.filePath)return 'cancelled'
  return saveVerifiedNativeFile({destination:chosen.filePath,isCurrent,maxBytes:16*1024*1024,openResponse:async()=>{
    const response=await fetchImpl(owned.baseUrl+endpoint+'?'+params,{
      redirect:'error',headers:{'X-NetConsole-Session':owned.token,'Accept-Encoding':'identity'},signal:AbortSignal.timeout(45000),
    })
    const expectedType=selected.format==='txt'?'text/plain':'application/json'
    if(response.headers.get('x-netconsole-config-export-key')!==expectedKey
        ||response.headers.get('content-type')?.split(';')[0].trim()!==expectedType){
      await response.body?.cancel().catch(()=>undefined)
      throw new Error('Configuration export scope differs from selected snapshot')
    }
    return response
  }})
}

async function saveNativeConfigBatchExport({owned,request,isCurrent,choose,fetchImpl}){
  const selections=request.selections.map(({deviceId,addressId,taskId,configType})=>({
    device_id:deviceId,address_id:addressId,task_id:taskId,config_type:configType,
  }))
  const keys={kind:'batch',site_id:owned.siteId,launch_id:owned.launchId,selections,format:'zip'}
  const canonical=value=>Array.isArray(value)?value.map(canonical)
    :value&&typeof value==='object'?Object.fromEntries(Object.entries(value).sort(([a],[b])=>a<b?-1:a>b?1:0).map(([key,item])=>[key,canonical(item)])):value
  const expectedKey=createHash('sha256').update(JSON.stringify(canonical(keys))).digest('hex')
  const chosen=await choose('NetConsole-配置快照.zip','zip')
  if(chosen.canceled||!chosen.filePath)return 'cancelled'
  return saveVerifiedNativeFile({destination:chosen.filePath,isCurrent,maxBytes:16*1024*1024,openResponse:async()=>{
    const response=await fetchImpl(owned.baseUrl+'/api/v2/integer/catalog/config-snapshot/batch/export?'+
      new URLSearchParams({site_id:owned.siteId,requested_launch_id:owned.launchId,format:'zip'}),{
        method:'POST',redirect:'error',headers:{'X-NetConsole-Session':owned.token,'Content-Type':'application/json',
          'Accept-Encoding':'identity'},body:JSON.stringify({selections}),signal:AbortSignal.timeout(45000),
      })
    if(response.headers.get('x-netconsole-config-export-key')!==expectedKey
        ||response.headers.get('content-type')?.split(';')[0].trim()!=='application/zip'){
      await response.body?.cancel().catch(()=>undefined)
      throw new Error('Configuration batch export scope differs from selected snapshots')
    }
    return response
  }})
}
