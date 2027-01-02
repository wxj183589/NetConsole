import { apiRequest } from './client'
import { validIntegerId } from './v2IntegerCatalog'

export interface RailPlacementScope {siteId:string;launchId:string}
export interface RailPlacement {
  site_id:string;launch_id:string;
  stations:{org_id:string;name:string}[];
  segments:{segment_id:string;from_org_id:string;to_org_id:string;direction:string}[];
  aps:{device_id:string;name:string;organization?:string|null;controller?:string|null}[];
  placements:{device_id:string;segment_id:string}[];
}
function path(scope:RailPlacementScope) {
  if(!validIntegerId(scope.siteId)||!/^[a-f0-9]{32}$/.test(scope.launchId)) throw new Error('工程局点范围无效')
  return '/api/v2/integer/catalog/rail-placement?'+new URLSearchParams({site_id:scope.siteId,requested_launch_id:scope.launchId})
}
function validate(scope:RailPlacementScope,result:RailPlacement):RailPlacement {
  if(String(result.site_id)!==scope.siteId||result.launch_id!==scope.launchId||![result.stations,result.segments,result.aps,result.placements].every(Array.isArray)) throw new Error('工程局点范围已变化')
  function id(value:unknown):string {
    if((typeof value!=='string'&&typeof value!=='number')||(typeof value==='number'&&!Number.isSafeInteger(value))||!validIntegerId(String(value))) throw new Error('工程登记身份无效')
    return String(value)
  }
  const stations=result.stations.map(s=>({...s,org_id:id(s.org_id)}))
  const segments=result.segments.map(s=>({...s,segment_id:id(s.segment_id),from_org_id:id(s.from_org_id),to_org_id:id(s.to_org_id)}))
  const aps=result.aps.map(a=>({...a,device_id:id(a.device_id)}))
  const placements=result.placements.map(p=>({...p,device_id:id(p.device_id),segment_id:id(p.segment_id)}))
  const stationIds=new Set(stations.map(s=>s.org_id)),segmentIds=new Set(segments.map(s=>s.segment_id)),apIds=new Set(aps.map(a=>a.device_id))
  if(segments.some(s=>!stationIds.has(s.from_org_id)||!stationIds.has(s.to_org_id))||placements.some(p=>!segmentIds.has(p.segment_id)||!apIds.has(p.device_id))) throw new Error('工程登记关联无效')
  return {...result,site_id:scope.siteId,stations,segments,aps,placements}
}
export async function getRailPlacement(scope:RailPlacementScope,signal?:AbortSignal) {
  return validate(scope,await apiRequest<RailPlacement>(path(scope),{signal,coalesce:false}))
}
export async function addRailPlacement(scope:RailPlacementScope,deviceId:string,segmentId:string) {
  if(!validIntegerId(deviceId)||!validIntegerId(segmentId)) throw new Error('工程关联无效')
  const value=validate(scope,await apiRequest<RailPlacement>(path(scope),{method:'PUT',body:JSON.stringify({device_id:deviceId,segment_id:segmentId}),coalesce:false}))
  if(!value.placements.some(p=>p.device_id===deviceId&&p.segment_id===segmentId)) throw new Error('关联保存未核实')
  return value
}

export async function replaceRailPlacement(scope:RailPlacementScope,deviceId:string,expectedSegmentId:string,replacementDeviceId:string,replacementSegmentId:string) {
  if(![deviceId,expectedSegmentId,replacementDeviceId,replacementSegmentId].every(validIntegerId)) throw new Error('工程关联身份无效')
  const value=validate(scope,await apiRequest<RailPlacement>(path(scope),{method:'PATCH',body:JSON.stringify({device_id:deviceId,expected_segment_id:expectedSegmentId,replacement_device_id:replacementDeviceId,replacement_segment_id:replacementSegmentId}),coalesce:false}))
  if((deviceId!==replacementDeviceId||expectedSegmentId!==replacementSegmentId)&&value.placements.some(p=>p.device_id===deviceId&&p.segment_id===expectedSegmentId)) throw new Error('旧布点关联仍然存在')
  if(!value.placements.some(p=>p.device_id===replacementDeviceId&&p.segment_id===replacementSegmentId)) throw new Error('布点关联更新未核实')
  return value
}
export async function removeRailPlacement(scope:RailPlacementScope,deviceId:string,segmentId:string) {
  if(!validIntegerId(deviceId)||!validIntegerId(segmentId)) throw new Error('工程关联身份无效')
  const endpoint=path(scope)+'&'+new URLSearchParams({device_id:deviceId,segment_id:segmentId})
  const response=await apiRequest<RailPlacement & {removed:boolean}>(endpoint,{method:'DELETE',coalesce:false})
  const value=validate(scope,response)
  if(typeof response.removed!=='boolean'||value.placements.some(p=>p.device_id===deviceId&&p.segment_id===segmentId)) throw new Error('布点关联移除未核实')
  return value
}

export async function registerRailSegment(scope:RailPlacementScope,fromOrgId:string,toOrgId:string,direction:string) {
  if(!validIntegerId(fromOrgId)||!validIntegerId(toOrgId)||fromOrgId===toOrgId||!direction||direction.length>32||direction.trim()!==direction) throw new Error('区间站点或方向无效')
  const endpoint=path(scope).replace('/rail-placement?','/rail-placement/segments?')
  const result=await apiRequest<RailPlacement & {segment_id:string}>(endpoint,{method:'POST',body:JSON.stringify({from_org_id:fromOrgId,to_org_id:toOrgId,direction}),coalesce:false})
  const value=validate(scope,result)
  const segment=value.segments.find(s=>s.segment_id===String(result.segment_id)&&s.from_org_id===fromOrgId&&s.to_org_id===toOrgId&&s.direction===direction)
  if(!segment) throw new Error('区间登记未核实')
  return {value,segment}
}

export async function updateRailSegmentDirection(scope:RailPlacementScope,segmentId:string,expectedDirection:string,direction:string) {
  if(!validIntegerId(segmentId)||!['UP','DOWN'].includes(expectedDirection)||!['UP','DOWN'].includes(direction)) throw new Error('区间方向或整数身份无效')
  const endpoint=path(scope).replace('/rail-placement?','/rail-placement/segments/'+segmentId+'?')
  const result=await apiRequest<RailPlacement & {segment_id:string}>(endpoint,{method:'PUT',body:JSON.stringify({expected_direction:expectedDirection,direction}),coalesce:false})
  const value=validate(scope,result)
  const segment=value.segments.find(row=>row.segment_id===segmentId)
  if(!segment||segment.direction!==direction||String(result.segment_id)!==segmentId) throw new Error('区间方向修改未核实')
  return {value,segment}
}

export interface RailImportRow {line:number;device_id:string|number;segment_id:string|number;ap_name:string;organization:string|null;controller:string|null;from_station:string;to_station:string;direction:string;existing_count:number}
export interface RailImportPreview {site_id:string|number;launch_id:string;rows:RailImportRow[];errors:{line:number;message:string}[];preview_digest:string|null}
export function previewRailImport(scope:RailPlacementScope,text:string){
  return apiRequest<RailImportPreview>(path(scope).replace('/rail-placement?','/rail-placement/import/preview?'),{method:'POST',body:JSON.stringify({text}),coalesce:false})
}
export function commitRailImport(scope:RailPlacementScope,text:string,previewDigest:string){
  return apiRequest<{site_id:string|number;launch_id:string;rows:RailImportRow[]}>(path(scope).replace('/rail-placement?','/rail-placement/import?'),{method:'POST',body:JSON.stringify({text,preview_digest:previewDigest}),coalesce:false})
}
