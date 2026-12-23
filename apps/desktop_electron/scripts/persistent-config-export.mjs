import { createHash } from 'node:crypto'
import { saveVerifiedNativeFile } from './persistent-verified-local-save.mjs'

const validId=value=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
const exact=(value,keys)=>value&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).sort().join(',')===keys
const validSelection=value=>exact(value,'addressId,configType,deviceId,taskId')&&[value.deviceId,value.addressId,value.taskId].every(validId)
  && ['running','saved'].includes(value.configType)

/** Strict config-only backend request. Renderer never supplies file data/path or arbitrary API URL. */
export function validateNativeConfigExport(request){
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
