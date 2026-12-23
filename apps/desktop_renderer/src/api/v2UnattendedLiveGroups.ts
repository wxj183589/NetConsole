import { apiRequest } from './client'
import {integerQuickPingIdText,validIntegerId,type IntegerWireId} from './v2IntegerCatalog'
import type { IntegerUnattendedScope,IntegerUnattendedLiveTarget,IntegerLiveLossEvent } from './v2IntegerUnattended'

type LossSource={kind:IntegerUnattendedLiveTarget['kind'];status:'READY'|'UNAVAILABLE';observed:number|null;lost:number|null;event_total:number|null;events:IntegerLiveLossEvent[]}
export interface LiveLossGroup {device_id:IntegerWireId;address_id:IntegerWireId;address:string;role:'PRIMARY'|'BACKUP';sources:LossSource[]}
export interface LiveLossGroups {
  model:'netconsole-v2-integer';schema_version:1;site_id:IntegerWireId;launch_id:string;coverage:'COMMITTED_LOCAL_SOURCE_FACTS_ONLY'
  start_ms:number;end_ms:number;group_page:number;group_total:number;more_groups:boolean;groups:LiveLossGroup[]
}
const key=(item:{device_id:IntegerWireId;address_id:IntegerWireId})=>String(item.device_id)+'/'+String(item.address_id)
export const liveLossGroupKey=key
const count=(value:unknown):value is number=>typeof value==='number'&&Number.isSafeInteger(value)&&value>=0&&value<=2048
export async function readLiveLossGroups(scope:IntegerUnattendedScope,targets:IntegerUnattendedLiveTarget[],windowSeconds:number,page:number,anchor:number|undefined,signal:AbortSignal):Promise<LiveLossGroups>{
  if((typeof scope.siteId==='number'&&!Number.isSafeInteger(scope.siteId))||!validIntegerId(String(scope.siteId))||!/^[a-f0-9]{32}$/.test(scope.launchId)||![60,180,300,600].includes(windowSeconds)
    ||!Number.isSafeInteger(page)||page<1||page>32||anchor!==undefined&&(!Number.isSafeInteger(anchor)||anchor%5000!==0))throw Error('实时分组范围无效')
  if(targets.length>128||targets.some(target=>!integerQuickPingIdText(target.device_id)||!integerQuickPingIdText(target.address_id)||!["QUICK_PING","HEARTBEAT"].includes(target.kind)||!["PRIMARY","BACKUP"].includes(target.role)))throw Error("实时分组目标无效")
  const groups=new Map<string,IntegerUnattendedLiveTarget[]>()
  for(const target of targets)groups.set(key(target),[...(groups.get(key(target))??[]),target])
  const expected=[...groups.values()].sort((a,b)=>{
    const ad=BigInt(a[0]!.device_id),bd=BigInt(b[0]!.device_id),aa=BigInt(a[0]!.address_id),ba=BigInt(b[0]!.address_id)
    return ad<bd?-1:ad>bd?1:aa<ba?-1:aa>ba?1:0
  })
  const requested=expected.slice((page-1)*4,page*4)
  const query=new URLSearchParams({site_id:String(scope.siteId),launch_id:scope.launchId,window_seconds:String(windowSeconds),group_page:String(page)})
  if(anchor!==undefined)query.set('anchor_end_ms',String(anchor))
  const result=await apiRequest<LiveLossGroups>('/api/v2/integer/unattended/live-loss-groups?'+query,{signal,coalesce:false})
  signal.throwIfAborted()
  if(!result||result.model!=='netconsole-v2-integer'||result.schema_version!==1||String(result.site_id)!==String(scope.siteId)||result.launch_id!==scope.launchId||
    result.coverage!=='COMMITTED_LOCAL_SOURCE_FACTS_ONLY'||!Number.isSafeInteger(result.start_ms)||!Number.isSafeInteger(result.end_ms)||
    result.end_ms%5000!==0||result.end_ms-result.start_ms!==windowSeconds*1000||anchor!==undefined&&result.end_ms!==anchor||
    result.group_page!==page||result.group_total!==expected.length||result.more_groups!==(page*4<expected.length)||!Array.isArray(result.groups)||result.groups.length!==requested.length)
    throw Error('实时分组范围未确认')
  for(const [index,group] of result.groups.entries()){
    const wanted=requested[index]!,target=wanted[0]!
    if(!group||!integerQuickPingIdText(group.device_id)||!integerQuickPingIdText(group.address_id)||key(group)!==key(target)||group.role!==target.role||group.address!==target.address||!Array.isArray(group.sources)||group.sources.length!==wanted.length||
      new Set(group.sources.map(source=>source.kind)).size!==wanted.length)throw Error('实时分组身份未确认')
    for(const source of group.sources){
      if(!wanted.some(item=>item.kind===source.kind&&item.role===group.role&&item.address===group.address)||!Array.isArray(source.events))throw Error('实时分组来源未确认')
      if(source.status==='UNAVAILABLE'){
        if(source.observed!==null||source.lost!==null||source.event_total!==null||source.events.length)throw Error('实时分组不可读来源不能显示观测值')
        continue
      }
      if(source.status!=='READY'||!count(source.observed)||!count(source.lost)||source.lost>source.observed||!count(source.event_total)||source.event_total>source.lost||
        source.events.length!==Math.min(4,source.event_total)||source.events.some(event=>!event||!Number.isSafeInteger(event.first_ms)||!Number.isSafeInteger(event.last_loss_ms)||
          event.first_ms<result.start_ms||event.last_loss_ms<event.first_ms||event.last_loss_ms>=result.end_ms||!count(event.lost)||event.lost<1||
          event.recovered_ms!==null&&(!Number.isSafeInteger(event.recovered_ms)||event.recovered_ms<event.last_loss_ms||event.recovered_ms>=result.end_ms)))
        throw Error('实时分组事实未确认')
    }
  }
  return result
}
