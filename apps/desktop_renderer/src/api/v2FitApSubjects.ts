import { apiRequest } from './client'
import { integerQuickPingIdText as text, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'
export interface FitApSubjectScope { siteId:string; launchId:string; acId:string; fitApId:string; taskId:string; sessionId:string; observationKind:string; domain:'tasks'|'history' }
export interface FitApSubjectPage {
 site_id:IntegerWireId; launch_id:string; entity_kind:'FIT_AP'; ac_id:IntegerWireId; fit_ap_id:IntegerWireId
 task_id:IntegerWireId; session_id:IntegerWireId; observation_kind:string; domain:'tasks'|'history'
 items:{observation_ordinal:IntegerWireId; raw_receipt_sha256?:string}[]; next_after_ordinal:IntegerWireId|null
}
export async function readFitApSubjects(requested:FitApSubjectScope, signal:AbortSignal, after?:IntegerWireId):Promise<FitApSubjectPage> {
 const s={...requested}
 if (![s.siteId,s.acId,s.fitApId,s.taskId,s.sessionId].every(x=>typeof x==='string'&&validIntegerId(x)) || !/^[a-f0-9]{32}$/.test(s.launchId)
   || !['tasks','history'].includes(s.domain) || typeof s.observationKind!=='string' || !s.observationKind.length || s.observationKind.length>64
   || after!==undefined&&!text(after)) throw Error('FIT-AP subject 请求无效')
 const query=new URLSearchParams({site_id:s.siteId,requested_launch_id:s.launchId,task_id:s.taskId,session_id:s.sessionId,observation_kind:s.observationKind,limit:'100'})
 if(after!==undefined)query.set('after_ordinal',String(after))
 const page=await apiRequest<FitApSubjectPage>(
  `/api/v2/integer/catalog/acs/${s.acId}/fit-aps/${s.fitApId}/collection-subjects/${s.domain}?${query}`,{signal,coalesce:false})
 signal.throwIfAborted()
 if(!page||text(page.site_id)!==s.siteId||page.launch_id!==s.launchId||page.entity_kind!=='FIT_AP'||text(page.ac_id)!==s.acId||text(page.fit_ap_id)!==s.fitApId
  ||text(page.task_id)!==s.taskId||text(page.session_id)!==s.sessionId||page.domain!==s.domain||page.observation_kind!==s.observationKind
  ||'device_id' in page||!Array.isArray(page.items)||page.items.length>100)throw Error('FIT-AP subject 响应绑定无效')
 let previous=after===undefined?0n:BigInt(after)
 for(const row of page.items){
  const ordinal=text(row.observation_ordinal)
  if(!ordinal||BigInt(ordinal)<=previous||'device_id' in row||s.domain==='history'&&(!row.raw_receipt_sha256||!/^[a-f0-9]{64}$/.test(row.raw_receipt_sha256))
   ||s.domain==='tasks'&&row.raw_receipt_sha256!==undefined)throw Error('FIT-AP subject 记录无效')
  previous=BigInt(ordinal)
 }
 if(page.next_after_ordinal!==null&&(!text(page.next_after_ordinal)||!page.items.length||text(page.next_after_ordinal)!==text(page.items.at(-1)!.observation_ordinal)))throw Error('FIT-AP subject 游标无效')
 return page
}
