import {createHash} from 'node:crypto'
import {isIP} from 'node:net'
import {extname} from 'node:path'
import {saveVerifiedNativeFile} from './persistent-verified-local-save.mjs'

const exact=(value,keys)=>value!==null&&typeof value==='object'&&!Array.isArray(value)&&
  Object.keys(value).sort().join(',')===keys
const id=value=>typeof value==='string'&&/^[1-9][0-9]{0,18}$/.test(value)&&BigInt(value)<=9223372036854775807n
const printable=value=>typeof value==='string'&&value.length>0&&value.length<=255&&!/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(value)
const sourceName=value=>printable(value)&&value.startsWith('local-collector:')&&value.length>'local-collector:'.length

/** Explicit user-selected JSON only; descriptor provenance is checked by the receiving Backend, not inferred from this save. */
export async function savePeerDescriptor({owned,request,isCurrent,choose}) {
  try {
    if(owned.copyReadonly||!isCurrent()||!exact(request,'descriptor,launchId,siteId')||
       !id(request.siteId)||request.siteId!==owned.siteId||request.launchId!==owned.launchId)return 'failed'
    const d=request.descriptor
    if(!d||d.schema!==1||d.site_id!==owned.siteId||!id(d.source_id)||!id(d.generation_id))return 'failed'
    let filename
    if(d.kind==='netconsole-v2-peer-source'){
      if(!exact(d,'generation_id,kind,name,schema,site_id,source_id,static_snapshot_sha256')||
         !sourceName(d.name)||typeof d.static_snapshot_sha256!=='string'||!/^[0-9a-f]{64}$/.test(d.static_snapshot_sha256))return 'failed'
      filename='NetConsole-V2-从机登记.json'
    }else if(d.kind==='netconsole-v2-peer-device-review'){
      if(!exact(d,'generation_id,kind,remote_device_id,review,schema,site_id,source_id,source_name')||
         !sourceName(d.source_name)||!id(d.remote_device_id)||!exact(d.review,'addresses,kind,name')||
         !printable(d.review.name)||!['switch','ac','fit_ap','mr','other'].includes(d.review.kind))return 'failed'
      const addresses=d.review.addresses
      if(!addresses||typeof addresses!=='object'||Array.isArray(addresses)||!Object.keys(addresses).length||
         Object.entries(addresses).some(([key,value])=>!['PRIMARY','BACKUP'].includes(key)||
           typeof value!=='string'||value.length>45||!isIP(value)||value.includes('%')))return 'failed'
      filename='NetConsole-V2-设备配对.json'
    }else return 'failed'
    const data=Buffer.from(JSON.stringify(d,null,2)+'\n','utf8')
    if(data.length>16384)return 'failed'
    const chosen=await choose(filename)
    if(chosen.canceled||!chosen.filePath)return 'cancelled'
    if(!isCurrent()||extname(chosen.filePath).toLowerCase()!=='.json')return 'failed'
    return await saveVerifiedNativeFile({destination:chosen.filePath,isCurrent,maxBytes:16384,
      openResponse:async()=>new Response(data,{headers:{'Cache-Control':'no-store','Content-Length':String(data.length),
        'X-NetConsole-Content-Sha256':createHash('sha256').update(data).digest('hex')}})})
  }catch{return 'failed'}
}
