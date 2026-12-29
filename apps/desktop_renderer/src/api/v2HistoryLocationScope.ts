import { apiRequest } from './client'
import { integerQuickPingIdText,validIntegerId,type IntegerCatalogDevicePage,type IntegerWireId } from './v2IntegerCatalog'

export type HistoryLocationKind='STATION'|'SEGMENT'
type Scope={siteId:string;launchId:string}
export type HistoryLocation={kind:HistoryLocationKind;id:string;label:string}
interface Choices {
  site_id:IntegerWireId;launch_id:string;evidence:'CURRENT_REGISTERED_ENGINEERING_ONLY';
  stations:{org_id:IntegerWireId;name:string}[];
  segments:{segment_id:IntegerWireId;from_org_id:IntegerWireId;to_org_id:IntegerWireId;direction:string}[]
}
interface DevicePage extends IntegerCatalogDevicePage {evidence:'CURRENT_REGISTERED_ENGINEERING_ONLY';kind:HistoryLocationKind;location_id:IntegerWireId}
const query=(scope:Scope)=>{
  if(!validIntegerId(scope.siteId)||!/^[a-f0-9]{32}$/.test(scope.launchId))throw Error('工程筛选局点无效')
  return new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
}
function checked(scope:Scope,value:{site_id:IntegerWireId;launch_id:string;evidence:string}){
  if(!value||integerQuickPingIdText(value.site_id)!==scope.siteId||value.launch_id!==scope.launchId||value.evidence!=='CURRENT_REGISTERED_ENGINEERING_ONLY')throw Error('工程筛选局点范围已变化')
}
export async function readHistoryLocations(scope:Scope,signal:AbortSignal):Promise<HistoryLocation[]> {
  const result=await apiRequest<Choices>('/api/v2/integer/history-index/locations?'+query(scope),{signal,coalesce:false})
  signal.throwIfAborted();checked(scope,result)
  if(!Array.isArray(result.stations)||!Array.isArray(result.segments)||result.stations.length>5000||result.segments.length>5000)throw Error('工程筛选目录超出范围')
  const stations=new Map<string,string>(),segments=new Set<string>()
  const choices:HistoryLocation[]=[]
  for(const station of result.stations){
    const id=integerQuickPingIdText(station.org_id)
    if(!id||stations.has(id)||typeof station.name!=='string'||!station.name)throw Error('车站登记无效')
    stations.set(id,station.name);choices.push({kind:'STATION',id,label:'车站 · '+station.name})
  }
  for(const segment of result.segments){
    const id=integerQuickPingIdText(segment.segment_id),from=integerQuickPingIdText(segment.from_org_id),to=integerQuickPingIdText(segment.to_org_id)
    if(!id||segments.has(id)||!from||!to||from===to||!stations.has(from)||!stations.has(to)||typeof segment.direction!=='string'||!segment.direction)throw Error('区间登记关系无效')
    segments.add(id);choices.push({kind:'SEGMENT',id,label:`区间 · ${stations.get(from)} → ${stations.get(to)} · ${segment.direction==='UP'?'上行':segment.direction==='DOWN'?'下行':segment.direction}`})
  }
  return choices
}
export async function readHistoryLocationDevices(scope:Scope,location:HistoryLocation,options:{afterId?:IntegerWireId;name?:string;signal:AbortSignal}):Promise<DevicePage>{
 const params=query(scope)
 if(!validIntegerId(location.id)||!['STATION','SEGMENT'].includes(location.kind))throw Error('工程位置无效')
 params.set('kind',location.kind);params.set('location_id',location.id);params.set('limit','100')
 if(options.afterId!==undefined)params.set('after_id',String(options.afterId))
 if(options.name)params.set('name',options.name)
 const result=await apiRequest<DevicePage>('/api/v2/integer/history-index/location-devices?'+params,{signal:options.signal,coalesce:false})
 options.signal.throwIfAborted();checked(scope,result)
 if(result.kind!==location.kind||integerQuickPingIdText(result.location_id)!==location.id||!Array.isArray(result.items)||
    result.items.length>100||typeof result.has_more!=='boolean')throw Error('工程位置设备范围不匹配')
 let previous=options.afterId===undefined?0n:BigInt(options.afterId)
 for(const device of result.items){
   const id=integerQuickPingIdText(device.device_id)
   if(!id||BigInt(id)<=previous||typeof device.name!=='string'||!device.name||typeof device.retired!=='boolean'||
     !['switch','ac','fit_ap','mr','other'].includes(device.kind)||location.kind==='SEGMENT'&&device.kind!=='fit_ap'||
     device.org_id!==null&&!integerQuickPingIdText(device.org_id))throw Error('工程位置设备身份无效')
   previous=BigInt(id)
 }
 if(result.has_more?result.items.length!==100||integerQuickPingIdText(result.next_cursor)!==String(previous):result.next_cursor!==null)throw Error('工程位置设备分页无效')
 return result
}
export const historyLocationKey=(location:HistoryLocation)=>location.kind+'/'+location.id

export type HistoryLocationAddressRole='PRIMARY'|'BACKUP'
export interface HistoryLocationAddress {
  address_id:IntegerWireId;device_id:IntegerWireId;name:string;kind:'switch'|'ac'|'fit_ap'|'mr'|'other';
  retired:boolean;role:HistoryLocationAddressRole;address:string;address_closed:boolean
}
interface AddressPage {
  site_id:IntegerWireId;launch_id:string;evidence:'CURRENT_REGISTERED_ENGINEERING_ONLY';kind:HistoryLocationKind;location_id:IntegerWireId;
  role:HistoryLocationAddressRole|null;items:HistoryLocationAddress[];has_more:boolean;next_cursor:IntegerWireId|null
}
export async function readHistoryLocationAddresses(scope:Scope,location:HistoryLocation,options:{afterId?:IntegerWireId;name?:string;role?:HistoryLocationAddressRole;signal:AbortSignal}):Promise<AddressPage>{
  const params=query(scope)
  if(!validIntegerId(location.id)||!['STATION','SEGMENT'].includes(location.kind)
    ||options.afterId!==undefined&&!integerQuickPingIdText(options.afterId)
    ||options.role!==undefined&&!['PRIMARY','BACKUP'].includes(options.role))throw Error('工程地址范围无效')
  params.set('kind',location.kind);params.set('location_id',location.id);params.set('limit','32')
  if(options.afterId!==undefined)params.set('after_id',String(options.afterId))
  if(options.name)params.set('name',options.name)
  if(options.role)params.set('role',options.role)
  const result=await apiRequest<AddressPage>('/api/v2/integer/history-index/location-addresses?'+params,{signal:options.signal,coalesce:false})
  options.signal.throwIfAborted();checked(scope,result)
  if(result.kind!==location.kind||integerQuickPingIdText(result.location_id)!==location.id||result.role!==(options.role??null)
    ||!Array.isArray(result.items)||result.items.length>32||typeof result.has_more!=='boolean')throw Error('工程地址范围不匹配')
  let previous=options.afterId===undefined?0n:BigInt(options.afterId)
  for(const row of result.items){
    const id=integerQuickPingIdText(row.address_id)
    if(!id||BigInt(id)<=previous||!integerQuickPingIdText(row.device_id)||typeof row.name!=='string'||!row.name
      ||typeof row.retired!=='boolean'||typeof row.address_closed!=='boolean'
      ||!['switch','ac','fit_ap','mr','other'].includes(row.kind)||location.kind==='SEGMENT'&&row.kind!=='fit_ap'
      ||!['PRIMARY','BACKUP'].includes(row.role)||options.role!==undefined&&row.role!==options.role
      ||typeof row.address!=='string'||!row.address||row.address.length>45||/\s|[\x00-\x1f]/.test(row.address))throw Error('工程地址身份无效')
    previous=BigInt(id)
  }
  if(result.has_more?result.items.length!==32||integerQuickPingIdText(result.next_cursor)!==String(previous):result.next_cursor!==null)throw Error('工程地址分页无效')
  return result
}
