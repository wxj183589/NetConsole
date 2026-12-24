import { apiRequest } from '../../api/client'
export interface RuntimeRequestEvent {
  sequence:number; observed_at:string; method:string; route_template:string
  http_status:number|null; completed:boolean; elapsed_ms:number
}
interface RuntimeRequestSnapshot {site_id:string;launch_id:string;retention:'CURRENT_LAUNCH_BOUNDED';runtime_kind:'PRODUCT'|'STOPPED_COPY';capacity:number;total_observed:number;items:RuntimeRequestEvent[]}
export async function readRuntimeRequests(scope:{siteId:string;launchId:string},signal:AbortSignal):Promise<RuntimeRequestSnapshot> {
  const result=await apiRequest<RuntimeRequestSnapshot>('/api/v2/integer/diagnostics/requests?'+new URLSearchParams({
    site_id:scope.siteId,requested_launch_id:scope.launchId,
  }),{signal,coalesce:false})
  if(result?.site_id!==scope.siteId||result.launch_id!==scope.launchId||result.retention!=='CURRENT_LAUNCH_BOUNDED'||
    !['PRODUCT','STOPPED_COPY'].includes(result.runtime_kind)||result.capacity!==200||!Number.isSafeInteger(result.total_observed)||result.total_observed<0||
    !Array.isArray(result.items)||result.items.length!==Math.min(result.total_observed,result.capacity)||
    !result.items.every((item,index)=>item.sequence===result.total_observed-index&&typeof item.observed_at==='string'&&
      Number.isFinite(Date.parse(item.observed_at))&&['GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS'].includes(item.method)&&
      /^\/api\/v2\/integer\/[a-zA-Z0-9_/{}/-]{1,160}$/.test(item.route_template)&&
      !item.route_template.includes('/diagnostics/requests')&&
      (item.http_status===null||Number.isInteger(item.http_status)&&item.http_status>=100&&item.http_status<=599)&&
      typeof item.completed==='boolean'&&typeof item.elapsed_ms==='number'&&Number.isFinite(item.elapsed_ms)&&item.elapsed_ms>=0))
    throw new Error('未取得当前运行诊断的有效证据')
  return result
}
