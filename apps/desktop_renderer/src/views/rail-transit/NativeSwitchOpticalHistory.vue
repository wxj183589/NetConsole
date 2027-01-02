<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { apiRequest } from '../../api/client'
import { integerQuickPingIdText, type IntegerWireId } from '../../api/v2IntegerCatalog'
import { downloadBackendResource } from '../../platform/runtime'
import type { BackendDownloadRequest } from '../../../../desktop_electron/src/shared/bridge'

const props=defineProps<{siteId:IntegerWireId;launchId:string;deviceId:IntegerWireId;addressId:IntegerWireId;interfaceName:string;observedAtNs?:string|null}>()
interface Cursor {observed_at_ns:IntegerWireId;task_id:IntegerWireId}
interface Point extends Cursor {
  session_id:IntegerWireId
  captured_address:string;role:'PRIMARY'|'BACKUP';vendor:'H3C'|'ZTE';rx_dbm:number|null;tx_dbm:number|null
  state:'OBSERVED'|'MISSING_PORT'|'AMBIGUOUS_PORT'|'MISSING_RX';receipt_sha256:string
}
interface Page {
  site_id:string;launch_id:string;device_id:string;address_id:string;interface:string;
  evidence:'NATIVE_RAW_REPARSED_COMMITTED_FACTS';items:Point[];scanned_count:number;next_cursor:Cursor|null
}
function localTime(ms:number) {
  const value=new Date(ms)
  return new Date(ms-value.getTimezoneOffset()*60000).toISOString().slice(0,16)
}
// datetime-local has minute precision; the backend uses an exclusive end.
const endOfCurrentMinute=()=>Math.floor(Date.now()/60000)*60000+60000
const initialEnd=endOfCurrentMinute()
let defaultFrom=localTime(initialEnd-24*3600000)
let defaultBefore=localTime(initialEnd)
const from=ref(defaultFrom),before=ref(defaultBefore)
const page=ref<Page>(),busy=ref(false),error=ref(''),exportNotice=ref('')
const fileAction=ref<'history'|'raw'|null>(null)
let epoch=0,controller:AbortController|undefined
function clear(keepPage = false) {
  ++epoch
  controller?.abort()
  if (!keepPage) page.value = undefined
  busy.value = false
  fileAction.value = null
  error.value = ''
  exportNotice.value = ''
}
watch(()=>[props.siteId,props.launchId,props.deviceId,props.addressId,props.interfaceName,from.value,before.value],()=>clear(),{flush:'sync'})
watch(()=>props.observedAtNs, stamp=>{
  if(stamp && (page.value || busy.value)) void load()
})
onBeforeUnmount(clear)
const validId=(value:unknown)=>integerQuickPingIdText(value)!==null
const later=(a:Cursor,b:Cursor)=> BigInt(a.observed_at_ns)>BigInt(b.observed_at_ns)||(BigInt(a.observed_at_ns)===BigInt(b.observed_at_ns)&&BigInt(a.task_id)>BigInt(b.task_id))
async function load(next=false){
  const cursor=next?page.value?.next_cursor:null
  if(next&&!cursor)return
  if(!next&&from.value===defaultFrom&&before.value===defaultBefore){
    const end=endOfCurrentMinute()
    defaultFrom=localTime(end-24*3600000)
    defaultBefore=localTime(end)
    from.value=defaultFrom
    before.value=defaultBefore
  }
  const start=Date.parse(from.value),end=Date.parse(before.value)
  clear(next)
  if(!Number.isFinite(start)||!Number.isFinite(end)||start>=end||end-start>31*86400000){error.value='请选择有效的 31 天以内时间窗口。';return}
  const lower=BigInt(start)*1000000n,upper=BigInt(end)*1000000n
  const params=new URLSearchParams({site_id:String(props.siteId),requested_launch_id:props.launchId,device_id:String(props.deviceId),
    address_id:String(props.addressId),interface:props.interfaceName,from_ns:String(lower),before_ns:String(upper)})
  if(cursor){params.set('cursor_ns',String(cursor.observed_at_ns));params.set('cursor_task',String(cursor.task_id))}
  const current=epoch,signal=(controller=new AbortController()).signal
  busy.value=true
  try {
    const result=await apiRequest<Page>('/api/v2/integer/catalog/switch-port-inventory/optical-history?'+params,{signal,coalesce:false})
    if(current!==epoch||signal.aborted)return
    if(!result||result.site_id!==String(props.siteId)||result.launch_id!==props.launchId||result.device_id!==String(props.deviceId)||
       result.address_id!==String(props.addressId)||result.interface!==props.interfaceName||result.evidence!=='NATIVE_RAW_REPARSED_COMMITTED_FACTS'||
       !Array.isArray(result.items)||!Number.isInteger(result.scanned_count)||result.scanned_count<0||result.scanned_count>8||result.items.length>result.scanned_count)
      throw Error('交换机收光历史范围或证据不一致。')
    let last=cursor
    function validCursor(row:Cursor){
      return row&&validId(row.task_id)&&validId(row.observed_at_ns)&&BigInt(row.observed_at_ns)>=lower&&BigInt(row.observed_at_ns)<upper
    }
    for(const row of result.items){
      if(!validCursor(row)||!validId(row.session_id)||(last&&!later(row,last))||!/^[a-f0-9]{64}$/.test(row.receipt_sha256)||
        typeof row.captured_address!=='string'||!row.captured_address||!['PRIMARY','BACKUP'].includes(row.role)||!['H3C','ZTE'].includes(row.vendor)||
        !['OBSERVED','MISSING_PORT','AMBIGUOUS_PORT','MISSING_RX'].includes(row.state)||
        (row.rx_dbm!==null&&(typeof row.rx_dbm!=='number'||!Number.isFinite(row.rx_dbm)))||
        (row.tx_dbm!==null&&(typeof row.tx_dbm!=='number'||!Number.isFinite(row.tx_dbm)))||
        (row.state==='OBSERVED'?row.rx_dbm===null:row.rx_dbm!==null))
        throw Error('交换机收光历史观测无效。')
      last=row
    }
    if(result.next_cursor!==null&&(!validCursor(result.next_cursor)||result.scanned_count!==8||
      (cursor&&!later(result.next_cursor,cursor))||(last&&later(last,result.next_cursor)))) throw Error('交换机收光历史游标无效。')
    page.value=result
  }catch(cause){if(current===epoch&&!signal.aborted)error.value=cause instanceof Error?cause.message:'收光历史读取失败。'}
  finally{if(current===epoch)busy.value=false}
}
async function saveEvidence(action: 'history'|'raw', request: BackendDownloadRequest, description: string) {
  if (busy.value || fileAction.value) return
  const current=epoch
  fileAction.value=action;exportNotice.value='';error.value=''
  try{
    const result=await downloadBackendResource(request)
    if(current!==epoch)return
    if(result.status==='saved')exportNotice.value=description+'已保存。'
    else if(result.status==='started')exportNotice.value='已请求下载'+description+'。'
    else if(result.status==='failed')error.value=result.error||description+'保存失败。'
  }catch(cause){if(current===epoch)error.value=cause instanceof Error?cause.message:description+'保存失败。'}
  finally{if(current===epoch)fileAction.value=null}
}
function exportCurrentPage(){
  const currentPage=page.value
  if(!currentPage?.items.length)return
  const start=Date.parse(from.value),end=Date.parse(before.value)
  if(!Number.isFinite(start)||!Number.isFinite(end)||start>=end)return
  return saveEvidence('history', {
    apiPath:'/api/v2/integer/catalog/switch-port-inventory/optical-history/export',
    query:{site_id:String(props.siteId),requested_launch_id:props.launchId,device_id:String(props.deviceId),address_id:String(props.addressId),
      interface:props.interfaceName,from_ns:String(BigInt(start)*1000000n),before_ns:String(BigInt(end)*1000000n),
      task_ids:currentPage.items.map(row=>String(row.task_id)).join(','),
      session_ids:currentPage.items.map(row=>String(row.session_id)).join(','),
      receipt_sha256s:currentPage.items.map(row=>row.receipt_sha256).join(',')},
    suggestedName:'netconsole-v2-switch-optical-history-page.json',
    filters:[{name:'JSON 文件',extensions:['json']}],
  }, '当前页交换机光功率历史')
}
function saveRaw(point: Point) {
  const currentPage = page.value
  if (!currentPage?.items.includes(point)) return
  const task = String(point.task_id)
  return saveEvidence('raw', {
    apiPath: '/api/v2/integer/tasks/history/' + task + '/raw',
    query: {site_id:currentPage.site_id, requested_launch_id:currentPage.launch_id,
      session_id:String(point.session_id), receipt_sha256:point.receipt_sha256},
    suggestedName: 'NetConsole-V2-Switch-Optical-' + task + '.raw',
    filters: [{name:'原始命令响应', extensions:['raw']}],
  }, '交换机端口原始回显')
}
const labels={OBSERVED:'已核实',MISSING_PORT:'原观测无该接口',AMBIGUOUS_PORT:'原接口匹配不唯一',MISSING_RX:'原观测未报告收光'}
function displayTime(ns:IntegerWireId){return new Date(Number(BigInt(ns)/1000000n)).toLocaleString()}
const plot=computed(()=>{
  const rows=page.value?.items.filter(row=>row.rx_dbm!==null)??[]
  if(!rows.length)return []
  const timestamps=rows.map(row=>BigInt(row.observed_at_ns)),min=timestamps[0]!,span=timestamps[timestamps.length-1]!-min
  const values=rows.map(row=>row.rx_dbm!),low=Math.min(...values),high=Math.max(...values)
  return rows.map((row,i)=>({row,x:span===0n?150:12+276*Number(timestamps[i]!-min)/Number(span),
    y:high===low?60:108-96*(values[i]!-low)/(high-low)}))
})
</script>
<template>
  <section aria-label="交换机端口收光历史" class="switch-optical-history">
    <h4>交换机端口收光趋势 · {{ interfaceName }}</h4>
    <p>仅依据当前明确选定的物理交换机端口，读取本机历史原始采集及已核证 Facts。不代表该 AP 当时连接此端口。</p>
    <label>时间开始 <input v-model="from" aria-label="收光历史开始" type="datetime-local" /></label>
    <label>时间结束 <input v-model="before" aria-label="收光历史结束" type="datetime-local" /></label>
    <button :disabled="busy" @click="load()">{{ busy?'读取中…':'查询收光趋势' }}</button>
      <button v-if="page?.items.length" :disabled="busy||fileAction!==null" data-testid="switch-optical-history-export" @click="exportCurrentPage">{{fileAction==='history'?'导出中…':'导出当前页 JSON'}}</button>
    <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="exportNotice" role="status">{{ exportNotice }}</p>
    <template v-if="page">
      <p>本页核对 {{ page.scanned_count }} 项历史任务，显示 {{ page.items.length }} 项本机完整观测。失败、回传及未采到的数据不补零。</p>
      <svg v-if="plot.length" role="img" aria-label="本页实际收光数值散点（不插值）" viewBox="0 0 300 120" width="300" height="120">
        <circle v-for="point in plot" :key="point.row.task_id" :cx="point.x" :cy="point.y" r="4" fill="currentColor"><title>{{ displayTime(point.row.observed_at_ns) }} · {{ point.row.rx_dbm }} dBm</title></circle>
      </svg>
      <table v-if="page.items.length"><thead><tr><th>观测时间</th><th>原管理地址</th><th>收光(dBm)</th><th>发光(dBm)</th><th>依据</th><th>原始回显</th></tr></thead>
        <tbody><tr v-for="point in page.items" :key="point.task_id"><td>{{ displayTime(point.observed_at_ns) }}</td>
          <td>{{ point.captured_address }} · {{ point.role==='PRIMARY'?'主用':'备用' }} · {{ point.vendor }}</td>
          <td>{{ point.rx_dbm===null?'未知':point.rx_dbm }}</td><td>{{ point.tx_dbm===null?'未知':point.tx_dbm }}</td>
          <td>{{ labels[point.state] }}</td>
          <td><button type="button" :disabled="busy||fileAction!==null" :aria-label="'保存任务 '+point.task_id+' 的原始回显'"
            data-testid="switch-optical-history-raw" @click="saveRaw(point)">保存 Raw</button></td></tr></tbody></table>
      <p v-else>本页没有本机完整端口观测。</p>
      <button :disabled="!page.next_cursor||busy" data-testid="switch-optical-history-next" @click="load(true)">下一页</button>
    </template>
  </section>
</template>
<style scoped>
.switch-optical-history { margin: 12px 0; padding: 8px; border: 1px solid var(--el-border-color); }
.switch-optical-history label { display: inline-flex; gap: 4px; margin: 4px; }
.switch-optical-history table { width: 100%; text-align: left; }
</style>
