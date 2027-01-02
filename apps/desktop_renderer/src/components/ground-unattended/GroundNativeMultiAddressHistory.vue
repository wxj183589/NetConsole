<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getIntegerHistoryIndex, historyItemCursor, type HistoryCursor, type HistoryIndexItem, type HistorySelection } from '../../api/v2IntegerHistoryIndex'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { enrolledSyslogRawDownloadRequest, getEnrolledSyslogHistory, readEnrolledSyslogRaw, type CopySyslogCursor, type MappedSyslogFact, type SyslogReplaySelection } from '../../api/v2CopySyslogHistory'
import V2SyslogRadioEventCell from '../../views/devices/V2SyslogRadioEventCell.vue'
import HistoryV2TimeNavigator from '../charts/HistoryV2TimeNavigator.vue'
import { observationPageMarkers } from './nativeHistoryPageNavigation'
import { integerQuickPingIdText } from '../../api/v2IntegerCatalog'
import { decodeV2HistoryRawText } from '../../api/v2HistoryRawText'
import {
  getNativeMrHistory, getNativeMeshExactRaw, meshExactRawDownloadRequest, meshObservationDownloadRequest,
  type ExactMeshResultTarget, type MrCommand, type MrHistoryCursor,
} from '../../api/v2NativeMrHistory'
import { downloadBackendResource, getRuntimeConfig } from '../../platform/runtime'
import { syslogMessageDownloadRequest } from '../../api/v2WmeshEventExport'
import { v2UnattendedHistoryDownloadRequest } from '../../api/v2UnattendedExport'
import {t} from '../../i18n/runtime'
import type {HistoryV2Event,HistoryV2Viewport} from '../../types/historyV2'
import QuickPingChart from './QuickPingChart.vue'
import {verifyPageProbeChart, type VerifiedPageProbe, type VerifiedProbeChartRow} from './nativeHistoryPageProbeEvidence'
import type { SyslogContextSide } from './nativeHistoryNeighbors'
import GroundHistoryQualitySummary from './GroundHistoryQualitySummary.vue'

type ProbeTarget = HistorySelection & {name:string;address:string}
type LogTarget = Omit<ProbeTarget,'kind'> & {kind:'SYSLOG'}
type MeshTarget = Omit<ProbeTarget,'kind'> & {kind:'MR_MESH_LINK'|'AC_MESH_LINK';peer:boolean}
type Target = ProbeTarget | LogTarget | MeshTarget
type LogRow = {kind:'LOG';target:LogTarget;item:MappedSyslogFact;selection:SyslogReplaySelection;after?:CopySyslogCursor}
type Row = {kind:'PROBE';target:ProbeTarget;item:HistoryIndexItem}|LogRow|{kind:'MESH';target:MeshTarget;item:MrCommand}
type Lane = {target:Target; buffer:Row[]; after?:HistoryCursor|CopySyslogCursor|MrHistoryCursor; exhausted:boolean}
const syslogPageSize = 32
const props = defineProps<{targets:Target[]}>()
const emit = defineEmits<{detail:[row:HistoryIndexItem,selection:HistorySelection];nearby:[row:HistoryIndexItem,selection:HistorySelection];
  lossContext:[probe:VerifiedPageProbe,side:SyslogContextSide];clearDetail:[]}>()
const rows=ref<Row[]>([])
const chartEnabled=ref(false),chartRows=ref<VerifiedProbeChartRow[]>([]),chartLoading=ref(false),chartFailed=ref(false),chartCancelled=ref(false)
const chartBlocksPaging=computed(()=>chartEnabled.value&&(chartLoading.value||chartFailed.value||chartCancelled.value))
const qualityTargets = computed(() => props.targets.filter((target): target is ProbeTarget => target.kind === 'HEARTBEAT' || target.kind === 'QUICK_PING'))
let chartRequest:AbortController|undefined
function clearChart(){
  chartRequest?.abort();chartRequest=undefined;chartRows.value=[];chartLoading.value=false;chartFailed.value=false;chartCancelled.value=false
}
function cancelChart(){
  if(!chartRequest)return
  clearChart();chartCancelled.value=true;pause()
}
async function loadChart(){
  clearChart()
  if(!chartEnabled.value)return
  const pageRows=rows.value
  const probes=pageRows.flatMap(row=>row.kind==='PROBE'?[{target:row.target,item:row.item}]:[])
  if(!probes.length)return
  const pending=chartRequest=new AbortController();chartLoading.value=true
  try{
    const result=await verifyPageProbeChart(probes,pending.signal)
    if(chartRequest!==pending||pending.signal.aborted||rows.value!==pageRows||!chartEnabled.value)return
    chartRows.value=result
  }catch{if(chartRequest===pending&&!pending.signal.aborted){chartFailed.value=true;pause()}}
  finally{if(chartRequest===pending){chartRequest=undefined;chartLoading.value=false;lastTick=performance.now()}}
}
function toggleChart(){
  chartEnabled.value=!chartEnabled.value
  if(chartEnabled.value){pause();void loadChart()}else clearChart()
}
let lanes:Lane[]=[]
let controller:AbortController|undefined
let queryGeneration=0
const loading=ref(false),failed=ref(false),cancelled=ref(false),page=ref(0),more=ref(false)
const pageReadComplete=computed(()=>page.value>0&&!loading.value&&!failed.value&&!cancelled.value)
const failedTargets=ref<string[]>([])
const targetCount=computed(()=>new Set(props.targets.map(t=>t.deviceId+':'+t.addressId)).size)
const focused=ref<string|null>(null)
const selectedMrRaw = computed<{ target: ExactMeshResultTarget; digest: string } | undefined>(() => {
  const row = rows.value.find(row => rowKey(row) === focused.value)
  if (row?.kind !== 'MESH' || row.target.kind !== 'MR_MESH_LINK' || row.target.peer) return
  const { target, item } = row
  const taskId = integerQuickPingIdText(item.task_id), sessionId = integerQuickPingIdText(item.session_id)
  const receiptSha256 = item.raw_receipt_sha256, digest = item.raw_sha256
  if (item.origin !== 'NATIVE_CAPTURE' || integerQuickPingIdText(item.site_id) !== target.siteId
    || integerQuickPingIdText(item.device_id) !== target.deviceId || integerQuickPingIdText(item.address_id) !== target.addressId
    || item.historical_role !== target.role || !taskId || !sessionId || !receiptSha256 || !digest
    || !/^[a-f0-9]{64}$/.test(receiptSha256) || !/^[a-f0-9]{64}$/.test(digest)
    || item.original_receipt_sha256 !== receiptSha256) return
  return {
    target: { siteId: target.siteId, launchId: target.launchId, deviceId: target.deviceId, addressId: target.addressId,
      address: item.observed_address, role: target.role, operation: target.kind, taskId, sessionId, receiptSha256,
      outcome: 'OBSERVED', factCount: item.observations.length },
    digest,
  }
})
const mrRawPreview = ref(''), mrRawReadFailed = ref(false), mrRawLoading = ref(false)
const mrRawSaving = ref(false), mrRawSaveNotice = ref('')
let mrRawRequest: AbortController | undefined
function clearMrRaw() {
  mrRawRequest?.abort()
  mrRawRequest = undefined
  mrRawLoading.value = false
  mrRawPreview.value = ''
  mrRawReadFailed.value = false
  mrRawSaveNotice.value = ''
}
watch(selectedMrRaw, clearMrRaw, { flush: 'sync' })
async function readMrRaw() {
  const selected = selectedMrRaw.value
  if (!selected || mrRawLoading.value || loading.value) return
  const pending = mrRawRequest = new AbortController()
  const current = () => mrRawRequest === pending && !pending.signal.aborted
  mrRawLoading.value = true
  mrRawPreview.value = ''
  mrRawReadFailed.value = false
  try {
    const bytes = await getNativeMeshExactRaw(selected.target, selected.digest, pending.signal)
    if (!current()) return
    const preview = bytes.subarray(0, 64 * 1024)
    const truncated = preview.length < bytes.length
    mrRawPreview.value = decodeV2HistoryRawText(preview, truncated)
      + (truncated ? '\n【仅显示前 64 KiB，完整原始响应已核证】' : '')
  } catch {
    if (current()) mrRawReadFailed.value = true
  } finally {
    if (current()) {
      mrRawRequest = undefined
      mrRawLoading.value = false
    }
  }
}
async function saveMrRaw() {
  const selected = selectedMrRaw.value
  if (!selected || mrRawSaving.value || loading.value) return
  const current = () => visible && selectedMrRaw.value === selected
  const failure = '保存原始回显失败，请重试。'
  mrRawSaving.value = true
  mrRawSaveNotice.value = ''
  try {
    const result = await downloadBackendResource(meshExactRawDownloadRequest(selected.target))
    if (current()) mrRawSaveNotice.value = result.status === 'saved' ? '完整原始回显已保存。'
      : result.status === 'cancelled' ? '已取消保存。' : result.status === 'started' ? '已发起下载，尚未确认保存。' : failure
  } catch {
    if (current()) mrRawSaveNotice.value = failure
  } finally { mrRawSaving.value = false }
}
const selectedSyslogRaw = computed(() => {
  const row = rows.value.find(row => rowKey(row) === focused.value)
  if (row?.kind === 'LOG' && row.item.origin && row.item.raw_evidence) return row
})
const syslogRawPreview = ref<{ text: string; bytes: number }>()
const syslogRawLoading = ref(false), syslogRawReadFailed = ref(false)
const syslogRawSaving = ref(false), syslogRawSaveNotice = ref('')
let syslogRawRequest: AbortController | undefined
function clearSyslogRaw() {
  syslogRawRequest?.abort()
  syslogRawRequest = undefined
  syslogRawPreview.value = undefined
  syslogRawLoading.value = false
  syslogRawReadFailed.value = false
  syslogRawSaveNotice.value = ''
}
watch(selectedSyslogRaw, clearSyslogRaw, { flush: 'sync' })

async function readSyslogRaw(row: LogRow) {
  if (loading.value || !rows.value.includes(row) || !row.item.origin || !row.item.raw_evidence) return
  if (selectedSyslogRaw.value === row && syslogRawRequest) return
  selectMarker(rowKey(row))
  if (selectedSyslogRaw.value !== row) return

  clearSyslogRaw()
  const pending = syslogRawRequest = new AbortController()
  const current = () => syslogRawRequest === pending && !pending.signal.aborted
  syslogRawLoading.value = true
  try {
    const bytes = await readEnrolledSyslogRaw(row.selection, row.item, { after: row.after, limit: syslogPageSize, signal: pending.signal })
    if (current()) syslogRawPreview.value = { text: new TextDecoder().decode(bytes), bytes: bytes.length }
  } catch {
    if (current()) syslogRawReadFailed.value = true
  } finally {
    if (syslogRawRequest === pending) {
      syslogRawRequest = undefined
      syslogRawLoading.value = false
    }
  }
}

function canSaveSyslogRaw() { return getRuntimeConfig().hostType === 'electron' }
async function saveSyslogRaw() {
  const row = selectedSyslogRaw.value, preview = syslogRawPreview.value
  if (!visible || loading.value || syslogRawSaving.value || !row || !preview || !canSaveSyslogRaw()) return
  const current = () => visible && selectedSyslogRaw.value === row && syslogRawPreview.value === preview

  syslogRawSaving.value = true
  syslogRawSaveNotice.value = ''
  const failure = 'Syslog 原始报文保存失败，可重试。'
  try {
    const result = await downloadBackendResource(enrolledSyslogRawDownloadRequest(row.selection, row.item, { after: row.after, limit: syslogPageSize }))
    if (current()) syslogRawSaveNotice.value = result.status === 'saved' ? '已核验并保存所选 Syslog 原始报文。'
      : result.status === 'cancelled' ? '已取消保存 Syslog 原始报文。'
      : result.status === 'started' ? '已发起保存，尚未确认完成。' : failure
  } catch {
    if (current()) syslogRawSaveNotice.value = failure
  } finally { syslogRawSaving.value = false }
}
function targetLabel(target:Target){
  const source=target.kind==='QUICK_PING'?'快速 Ping':target.kind==='HEARTBEAT'?'Heartbeat':target.kind==='SYSLOG'?'Syslog':target.kind==='MR_MESH_LINK'?'MR Mesh-Link':'AC Mesh-Link'
  return `${source} · ${target.name} · ${target.address}${'peer' in target ? (target.peer ? ' · 其他电脑回传' : ' · 本机') : ''}`
}
function rowKey(row:Row){
  const t=row.target
  if(row.kind==='MESH')return [t.kind,row.target.peer?'PEER':'LOCAL',t.deviceId,t.addressId,row.item.received_ns,row.item.task_id].join(':')
  return t.kind+':'+t.deviceId+':'+t.addressId+':'+(row.kind==='LOG'?
    [row.item.received_ns,row.item.session_id,row.item.raw_stream_id,row.item.sequence].join(':'):
    [row.item.received_utc,row.item.run_id??row.item.session_id,row.item.sequence].join(':'))
}
function rowMarkers(row:Row):HistoryV2Event[]{
  if(row.kind==='MESH')return [{event_id:rowKey(row),timestamp:new Date(Number(BigInt(row.item.received_ns)/1_000_000n)).toISOString(),
    event_type:row.target.kind==='AC_MESH_LINK'?'AC_COMMAND_OBSERVATION':'MR_COMMAND_OBSERVATION',
    label:(row.target.peer?'回传 ':'本机 ')+(row.target.kind==='AC_MESH_LINK'?'AC':'MR')+' 已核证命令观测',
    severity:'info',source_id:String(row.item.source_id),time_semantic:'receive_time'}]
  return (row.kind==='LOG'?observationPageMarkers('SYSLOG',[],[row.item]):
    observationPageMarkers(row.target.kind,[row.item],[])).map(marker=>({...marker,event_id:rowKey(row)}))
}
const markers=computed(()=>rows.value.flatMap(rowMarkers))
const fullStart=computed(()=>props.targets[0]?.from??''),fullEnd=computed(()=>props.targets[0]?.before??'')
const viewport=ref<HistoryV2Viewport|null>(null)
const playhead=ref<bigint|null>(null),playing=ref(false),speed=ref<0.5|1|2|5>(1)
const viewStart=computed(()=>Date.parse(viewport.value?.start_time??fullStart.value))
const viewEnd=computed(()=>Date.parse(viewport.value?.end_time??fullEnd.value))
const exportTargets=computed(()=>props.targets)
const exportIndex=ref(''), exporting=ref(false), exportNotice=ref('')
const exportTarget=computed(()=>exportIndex.value===''?undefined:exportTargets.value[Number(exportIndex.value)])
const exportRange=computed(()=>({from:viewport.value?.start_time??fullStart.value,before:viewport.value?.end_time??fullEnd.value}))
let exportGeneration=0
let visible=true
watch(exportTargets,()=>{exportIndex.value=''}, {flush:'sync'})
watch([exportTarget,exportRange],()=>{exportGeneration++;exportNotice.value=''}, {flush:'sync'})
async function exportLane(){
  const target=exportTarget.value, range=exportRange.value
  if(!visible||!target||exporting.value||!Number.isFinite(viewStart.value)||!Number.isFinite(viewEnd.value)||viewStart.value>=viewEnd.value)return
  const generation=exportGeneration
  exporting.value=true;exportNotice.value=''
  const current=()=>visible&&generation===exportGeneration
  const failure=()=>t('ground.history.export_failed','导出未完成，可重试。')
  try{
    const request=target.kind==='SYSLOG'
      ? syslogMessageDownloadRequest(target,{...target,startTime:range.from,endTime:range.before})
      : 'peer' in target
        ? meshObservationDownloadRequest({...target,...range},{ac:target.kind==='AC_MESH_LINK',peer:target.peer})
        : v2UnattendedHistoryDownloadRequest({...target,...range,operation:target.kind})
    const result=await downloadBackendResource(request)
    if(!current())return
    const saved=target.kind==='SYSLOG'
      ? t('ground.history.syslog_export_saved','已保存所选地址与时间窗口的原始日志及已核证事实。')
      : target.kind==='HEARTBEAT'
        ? t('ground.history.heartbeat_export_saved','已保存所选地址与时间窗口的 Heartbeat Raw/Facts 对账文件。')
        : target.kind==='QUICK_PING'
          ? t('ground.history.quick_ping_export_saved','已保存所选地址与时间窗口的完整快速 Ping 原始证据和三探针事实。')
          : t('ground.history.mesh_export_saved','已保存所选来源与时间窗的已核证命令观测及原始回显。')
    exportNotice.value=result.status==='saved'?saved:
      result.status==='cancelled'?t('ground.history.mesh_export_cancelled','已取消保存。'):
      result.status==='started'?t('ground.history.mesh_export_started','已发起保存，尚未确认完成。'):failure()
  }catch{if(current())exportNotice.value=failure()}
  finally{exporting.value=false}
}
const nsPerMs=1_000_000n
const cursorMs=computed(()=>playhead.value===null?null:Number((playhead.value<0n?playhead.value-(nsPerMs-1n):playhead.value)/nsPerMs))
const cursorTime=computed(()=>cursorMs.value===null?null:new Date(cursorMs.value).toISOString())
const reachedCount=computed(()=>{
  const cursor=playhead.value
  return cursor===null?0:rows.value.filter(row=>order(row)[0]!<=cursor).length
})
let timer:ReturnType<typeof setInterval>|undefined
let lastTick=0
function pause(){
  if(timer!==undefined){clearInterval(timer);timer=undefined}
  playing.value=false
}
function cancelRead(){
  if(!controller)return
  pause();controller.abort();controller=undefined;loading.value=false;cancelled.value=true
}
function stop(){
  pause();clearChart()
  if(controller){controller.abort();controller=undefined;loading.value=false;cancelled.value=true}
}
function reset(from:number|null){
  queryGeneration+=1
  stop();focused.value=null;rows.value=[];page.value=0;failed.value=false;cancelled.value=false;failedTargets.value=[]
  playhead.value=from===null?null:BigInt(from)*nsPerMs
  if(from===null){lanes=[]}
  else {
    const start=new Date(from).toISOString(),before=new Date(viewEnd.value).toISOString()
    lanes=props.targets.map(target=>({target:{...target,from:start,before},buffer:[],exhausted:false}))
  }
  more.value=lanes.length>0
  emit('clearDetail')
}
function order(row:Row):bigint[]{
  if(row.kind==='MESH')return [BigInt(row.item.received_ns),row.target.kind==='MR_MESH_LINK'?3n:4n,BigInt(row.item.task_id),row.target.peer?1n:0n,BigInt(row.item.session_id),BigInt(row.target.deviceId),BigInt(row.target.addressId)]
  if(row.kind==='LOG')return [BigInt(row.item.received_ns),2n,BigInt(row.item.session_id),BigInt(row.item.raw_stream_id),BigInt(row.item.sequence),BigInt(row.target.deviceId),BigInt(row.target.addressId)]
  const key=historyItemCursor(row.item,row.target.kind)
  return [BigInt(Date.parse(key.received_utc))*1_000_000n,row.target.kind==='QUICK_PING'?0n:1n,BigInt(key.collection_id),0n,BigInt(key.sequence),BigInt(row.target.deviceId),BigInt(row.target.addressId)]
}
function compare(a:Row,b:Row){
  const x=order(a),y=order(b)
  for(let i=0;i<x.length;i++){if(x[i]!==y[i])return x[i]!<y[i]!?-1:1}
  return 0
}
async function read(resumePlayback=false):Promise<boolean>{
  if(loading.value||!more.value||!lanes.length||lanes.length>56 || targetCount.value>16 || lanes.filter(l=>l.target.kind==='MR_MESH_LINK'||l.target.kind==='AC_MESH_LINK').length>8)return false
  clearSyslogRaw()
  const pending=controller=new AbortController()
  // Clone only one bounded page per lane; failures/cancellation preserve the previous committed view and cursor.
  const draft=lanes.map(lane=>({...lane,buffer:[...lane.buffer]}))
  const nextRows:Row[]=[]
  let readingTarget:Target|undefined
  loading.value=true;failed.value=false;cancelled.value=false;failedTargets.value=[]
  try{
    for(let i=0;i<32;i++){
      // At most one in-flight request; obtain each lane's next head before choosing the earliest actual observation.
      for(const lane of draft){
        if(lane.buffer.length||lane.exhausted)continue
        const target=lane.target
        readingTarget=target
        if(target.kind==='SYSLOG'){
          const {role:_role,name:_name,address:_address,...selection}=target
          const after = lane.after
          if(after&&!('raw_stream_id' in after))throw new Error('cursor')
          const result=await getEnrolledSyslogHistory(selection,{after,limit:syslogPageSize,signal:pending.signal})
          if(controller!==pending||pending.signal.aborted)return false
          lane.buffer=result.items.map(item=>({kind:'LOG',target,item,selection,after}))
          lane.exhausted=!result.has_more;lane.after=result.next_cursor??undefined
        }else if(target.kind==='MR_MESH_LINK'||target.kind==='AC_MESH_LINK'){
          const {kind,peer,name:_name,address:_address,...selection}=target
          if(lane.after&&!('task_id' in lane.after))throw new Error('cursor')
          const result=await getNativeMrHistory(selection,{after:lane.after,signal:pending.signal,operation:kind,peer})
          if(controller!==pending||pending.signal.aborted)return false
          lane.buffer=result.items.map(item=>({kind:'MESH',target,item}))
          lane.exhausted=!result.has_more;lane.after=result.next_cursor??undefined
        }else if(target.kind==='QUICK_PING'||target.kind==='HEARTBEAT'){
          if(lane.after&&!('received_utc' in lane.after))throw new Error('cursor')
          const result=await getIntegerHistoryIndex(target,{after:lane.after,limit:32,signal:pending.signal})
          if(controller!==pending||pending.signal.aborted)return false
          lane.buffer=result.items.map(item=>({kind:'PROBE',target,item}))
          lane.exhausted=!result.has_more;lane.after=result.next_cursor??undefined
        }else throw new Error('unsupported selected history source')
      }
      let earliest:Lane|undefined
      for(const lane of draft){
        if(lane.buffer.length&&(!earliest||compare(lane.buffer[0]!,earliest.buffer[0]!)<0))earliest=lane
      }
      if(!earliest)break
      nextRows.push(earliest.buffer.shift()!)
    }
    if(controller!==pending||pending.signal.aborted)return false
    lanes=draft;focused.value=null;rows.value=nextRows;page.value+=1;more.value=draft.some(lane=>lane.buffer.length||!lane.exhausted)
    emit('clearDetail');if(chartEnabled.value)void loadChart()
    if(resumePlayback&&controller===pending&&!pending.signal.aborted&&!chartFailed.value)startPlayback()
    return true
  }catch{
    if(controller===pending&&!pending.signal.aborted){
      failed.value=true;pause()
      failedTargets.value=readingTarget ? [targetLabel(readingTarget)] : []
    }
    return false
  }
  finally{if(controller===pending){loading.value=false;controller=undefined;lastTick=performance.now()}}
}
function restart(resumePlayback=false){
  if(Number.isFinite(viewStart.value)&&viewEnd.value>viewStart.value){reset(viewStart.value);void read(resumePlayback)}
}
function resetFull(){
  viewport.value=null
  const start=viewStart.value,end=viewEnd.value
  if(!props.targets.length||!Number.isFinite(start)||!Number.isFinite(end)||end<=start){reset(null);return}
  restart()
}
function changeViewport(next:HistoryV2Viewport){
  const from=Date.parse(next.start_time),before=Date.parse(next.end_time)
  if(!Number.isFinite(from)||!Number.isFinite(before)||from<Date.parse(fullStart.value)||before>Date.parse(fullEnd.value)||before<=from)return
  if(from===viewStart.value&&before===viewEnd.value)return
  viewport.value={start_time:new Date(from).toISOString(),end_time:new Date(before).toISOString()};restart()
}
function seek(ms:number){
  if(!Number.isFinite(ms)||ms<viewStart.value||ms>=viewEnd.value)return
  reset(Math.floor(ms));void read()
}
function seekInput(event:Event){seek(viewStart.value+Number((event.target as HTMLInputElement).value))}
function selectMarker(eventId:string){
  const row=rows.value.find(row=>rowKey(row)===eventId)
  if(!row)return
  const received=order(row)[0]!
  if(received<BigInt(viewStart.value)*nsPerMs||received>=BigInt(viewEnd.value)*nsPerMs)return
  pause()
  focused.value=eventId
  playhead.value=received
  emit('clearDetail')
}
function tick(){
  const now=performance.now(),elapsed=Math.max(0,now-lastTick);lastTick=now
  if(!playing.value||loading.value||failed.value||cancelled.value||playhead.value===null||chartBlocksPaging.value)return
  const end=BigInt(viewEnd.value)*nsPerMs
  const advanced=playhead.value+BigInt(Math.floor(elapsed*speed.value*Number(nsPerMs)))
  const proposed=advanced<end?advanced:end
  const last=rows.value.at(-1)
  // Keep the replay cursor on the last verified receipt while loading the next page.
  const frontier=last?order(last)[0]!:playhead.value
  if(more.value&&proposed>=frontier){
    if(frontier>playhead.value)playhead.value=frontier
    void read();return
  }
  playhead.value=proposed
  if(proposed>=end)pause()
}
function startPlayback(){
  lastTick=performance.now();playing.value=true;timer=setInterval(tick,100)
}
function toggleReplay(){
  if(playing.value){pause();return}
  if(loading.value||failed.value||cancelled.value||playhead.value===null||!page.value||chartBlocksPaging.value)return
  if(playhead.value>=BigInt(viewEnd.value)*nsPerMs){restart(true);return}
  startPlayback()
}
function updateSpeed(value:0.5|1|2|5){if([0.5,1,2,5].includes(value)){lastTick=performance.now();speed.value=value}}
async function manualNext(){
  if(chartBlocksPaging.value)return
  pause();const generation=queryGeneration,previous=page.value
  if(!await read()||queryGeneration!==generation||page.value===previous||!rows.value.length)return
  playhead.value=order(rows.value[0]!)[0]!
}
watch(()=>props.targets,resetFull,{immediate:true,flush:'sync'})
onBeforeUnmount(()=>{visible=false;stop();clearMrRaw();clearSyslogRaw()})
const time=(stamp:string)=>formatBusinessDateTime(stamp)+'.'+String(new Date(stamp).getUTCMilliseconds()).padStart(3,'0')
function logTime(ns:string){
  const value=BigInt(ns)
  return time(new Date(Number(value/1_000_000n)).toISOString())+String(value%1_000_000n).padStart(6,'0')
}
function showLossContext(probe:VerifiedPageProbe, side:SyslogContextSide){
  if(loading.value || !chartRows.value.some(row=>row.proof===probe))return
  pause();focused.value=null;playhead.value=BigInt(Date.parse(probe.receivedAt))*nsPerMs
  emit('clearDetail')
  emit('lossContext',probe,side)
}
function locateQualityProbe(probe:VerifiedPageProbe){
  if(loading.value||chartLoading.value||!chartRows.value.some(row=>row.proof===probe))return
  const row=rows.value.find((candidate):candidate is Extract<Row,{kind:'PROBE'}>=>candidate.kind==='PROBE'
    && candidate.target===probe.target&&candidate.item.received_utc===probe.receivedAt
    && String(candidate.item.source_id)===probe.source&&String(candidate.item.generation_id)===probe.generation
    && String(candidate.item.run_id??candidate.item.session_id)===probe.collection
    && BigInt(candidate.item.sequence)===probe.sequence
    && (candidate.target.kind!=='QUICK_PING'||String(candidate.item.task_id)===probe.task))
  if(!row)return
  pause();focused.value=rowKey(row);playhead.value=order(row)[0]!;emit('clearDetail')
}
function show(row:Row,nearby=false){
  if(row.kind!=='PROBE')return
  const key=rowKey(row)
  if(focused.value!==key)emit('clearDetail')
  pause();focused.value=key;playhead.value=order(row)[0]!
  const {name:_name,address:_address,...selection}=row.target
  if(nearby)emit('nearby',row.item,selection)
  else emit('detail',row.item,selection)
}
function toggleMeshDetail(row: Extract<Row,{kind:'MESH'}>){
  const key=rowKey(row)
  if(focused.value!==key)emit('clearDetail')
  pause();focused.value=focused.value===key?null:key;playhead.value=order(row)[0]!
}
</script>
<template>
  <section aria-label="多地址接收时间轴" class="multi-history">
    <h3>所选 {{targetCount}} 个地址的接收时间顺序</h3>
    <p>每页最多32条，按真实接收时间合并各明确地址与所选来源的独立分页；探测索引保留来源/代次，已映射 Syslog 保留实际接收纳秒与原始证据类型。Syslog 无历史地址角色；MR/AC 命令仅是已核证状态观测，不是切换时刻。回传观测需停止采集后读取。不以当前角色推断历史位置或事件因果。没有记录不代表丢包。运行期间新事实可能变化；停止采集后导出完整获证范围，不以当前页为完整区间。</p>
    <el-button :disabled="loading" @click="restart()">从起始时间重新查询</el-button>
    <el-button v-if="loading" @click="cancelRead">停止多地址查询</el-button>
    <p v-if="failed" role="alert">读取失败，未跳过任何地址。此前页面保持不变，可重试。</p>
    <div v-if="failedTargets.length" data-testid="ground-multi-history-failed-targets">
      <p v-for="target in failedTargets" :key="target">{{ target }}</p>
    </div>
    <p v-if="cancelled" role="status">查询已停止，此前已核验的记录和图表保持不变。</p>
    <p v-if="pageReadComplete&&!rows.length">没有已提交的匹配事实。</p>
    <HistoryV2TimeNavigator v-if="targets.length" :full-start="fullStart" :full-end="fullEnd" :viewport="viewport" :events="markers" :selected-time="cursorTime" select-marker-by-id
      source-mode="archive-read-only" :replay-playing="playing" :playback-speed="speed" @toggle-replay="toggleReplay" @reset-replay="restart()"
      @update:playback-speed="updateSpeed" @update:viewport="changeViewport" @select-event="selectMarker"/>
    <label v-if="cursorTime && viewEnd>viewStart">回放时间游标
      <input type="range" aria-label="回放时间游标" :min="0" :max="viewEnd-viewStart-1" :step="1"
        :value="Math.min(viewEnd-viewStart-1,Math.max(0,cursorMs!-viewStart))" @change="seekInput"/>
    </label>
    <p v-if="cursorTime" role="status" data-testid="native-replay-clock">游标 {{time(cursorTime)}} · {{loading?'读取所选来源，游标等待':chartLoading?'核验本页探测，游标等待':playing?'播放中':cursorMs!>=viewEnd?'到达范围终点':'已暂停'}} · 本页游标已到达 {{reachedCount}} / {{rows.length}} 条观测。空白时段没有已核证显示，不代表在线或丢包；图示游标为毫秒，原始日志/命令时间仍保留纳秒。</p>
    <p>调整时间范围或拖动游标将从新起点重新分页读取已选地址和来源；播放到未读取页时暂停时间推进，读取失败不会跳过。仅当前页标记，并非证明整个区间连续采集。</p>
    <div v-if="exportTargets.length" class="history-export">
      <label>{{ t('ground.history.history_export_source','导出来源') }}
        <select v-model="exportIndex" data-testid="history-export-source">
          <option value="">{{ t('ground.history.mesh_export_choose','请选择一个来源') }}</option>
          <option v-for="(target,index) in exportTargets" :key="index" :value="String(index)">
            {{ targetLabel(target) }} · #{{ target.deviceId }}/{{ target.addressId }} · {{ target.role }}
            <template v-if="target.kind === 'HEARTBEAT' && target.collectionId"> · {{ t('ground.history.heartbeat_export_run', '运行') }} #{{ target.collectionId }}</template>
            <template v-if="target.kind === 'QUICK_PING' && target.collectionId"> · {{ t('ground.history.quick_ping_export_session', '会话') }} #{{ target.collectionId }}</template>
          </option>
        </select>
      </label>
      <el-button :disabled="!exportTarget||exporting" :loading="exporting" @click="exportLane">{{ t('ground.history.mesh_export_window','导出此来源的时间窗口') }}</el-button>
      <p v-if="exportTarget">{{ exportTarget.kind === 'SYSLOG'
        ? t('ground.history.syslog_export_boundary','按当前缩放窗口导出所选地址的已提交原始日志及事实（含起点、不含终点），不受游标或页码限制。请先停止采集。')
        : exportTarget.kind === 'HEARTBEAT'
          ? t('ground.history.heartbeat_export_boundary','按当前缩放窗口及运行筛选导出所选地址已提交的 Heartbeat 事实和对应原始证据（含起点、不含终点）。仅有原始证据的记录不会导出。请先停止采集。')
          : exportTarget.kind === 'QUICK_PING'
            ? t('ground.history.quick_ping_export_boundary','按当前缩放窗口和会话筛选导出（含起点、不含终点），不受游标或页码限制。快速 Ping 的原始证据和三次探测必须完整落在窗口内。窗口截断任一运行时，整个导出不生成文件。请先停止采集。')
            : t('ground.history.mesh_export_boundary','按当前缩放窗口导出单一来源的已提交完整命令（含起点、不含终点），不受游标或页码限制。请先停止采集。') }}
        <time :datetime="exportRange.from">{{ time(exportRange.from) }}</time> → <time :datetime="exportRange.before">{{ time(exportRange.before) }}</time>
      </p>
      <p v-if="exporting||exportNotice" role="status" data-testid="multi-history-export-status">{{ exporting?t('ground.history.export_pending','导出仍在进行。如已打开保存对话框，请先完成或取消。'):exportNotice }}</p>
    </div>
    <section aria-label="本页真实探测趋势">
      <el-button :disabled="loading" @click="toggleChart">{{chartEnabled?'关闭本页探测图':'核验本页探测并绘图'}}</el-button>
      <el-button v-if="chartLoading" @click="cancelChart">停止核验探测</el-button>
      <el-button v-if="chartFailed||chartCancelled" @click="loadChart">重新核验本页</el-button>
      <template v-if="chartEnabled">
        <p>只绘制本页已逐项核对 Raw/Tasks/Facts 的真实快速 Ping/Heartbeat 单包结果，与上方同一时间游标及事件标记对齐。未收到回复为已观察单包失败，不是持续离线；空白不补零、不连线。跨页会重新核验，不累计所有历史到内存。</p>
        <p v-if="chartLoading" role="status">正在独立核验本页真实采样；未核验完成前不绘图。</p>
        <p v-if="chartFailed" role="alert">本页存在探测证据核验失败，未绘制部分结果；重新核验或关闭图表后继续。</p>
        <p v-if="chartCancelled" role="status">已停止核验。重新核验本页或关闭图表后继续。</p>
        <p v-if="pageReadComplete&&!chartLoading&&!chartFailed&&!chartCancelled&&!chartRows.length">本页没有已核证的探测结果。</p>
        <GroundHistoryQualitySummary v-if="!chartLoading && !chartFailed && !chartCancelled && (pageReadComplete || chartRows.length)"
          :targets="qualityTargets" :rows="chartRows" :context-disabled="loading" @context="showLossContext" @locate="locateQualityProbe" />
        <QuickPingChart v-if="chartRows.length" :rows="chartRows" :interval-ms="0" :active="true" :start="fullStart" :end="fullEnd"
          :visible-start="viewport?.start_time??fullStart" :visible-end="viewport?.end_time??fullEnd" :selected-time="cursorTime??''" discrete-samples
          @viewport-change="changeViewport({start_time:$event.start,end_time:$event.end})"/>
        <p v-if="chartRows.length">本页已核证 {{chartRows.length}} 个实际探测样本；同毫秒多条记录仍分别保留于图表提示及原始明细。</p>
      </template>
    </section>
    <ol>
      <li v-for="row in rows" :key="rowKey(row)" :class="{focused:focused===rowKey(row)}">
        <template v-if="row.kind==='PROBE'">
          {{time(row.item.received_utc)}} · {{row.target.kind==='QUICK_PING'?'快速 Ping':'Heartbeat'}} · {{row.target.name}} · 当前目录 {{row.target.address}} · {{row.item.role==='PRIMARY'?'主管理地址':'备用管理地址'}} · 来源 {{row.item.source_id}} / 代次 {{row.item.generation_id}}
          <el-button link @click="show(row)">查看采样证据</el-button>
          <el-button link @click="show(row,true)">附近5秒日志</el-button>
        </template>
        <template v-else-if="row.kind==='LOG'">
          {{logTime(row.item.received_ns)}} · Syslog · {{row.target.name}} · 实际来源 {{row.item.source_ip}} · {{row.item.transport}} · {{row.item.origin==='MACHINE_RETURN'?'其他电脑回传':row.item.origin==='NATIVE_CAPTURE'?'本机采集':'来源性质未标记'}} · {{row.item.message??'未解析'}}
          <V2SyslogRadioEventCell :event="row.item.radio_event"/>
          <span v-if="row.item.reported_time_text">设备钟原文：{{row.item.reported_time_text}}</span>
          <el-button v-if="row.item.origin && row.item.raw_evidence" link
            :disabled="loading || (selectedSyslogRaw === row && syslogRawLoading)" :loading="selectedSyslogRaw === row && syslogRawLoading"
            data-testid="multi-syslog-raw-read" @click="readSyslogRaw(row)">读取原始报文</el-button>
          <template v-if="selectedSyslogRaw === row">
            <p v-if="syslogRawReadFailed" role="alert">所选 Syslog 原始报文核验失败，可重试。</p>
            <template v-if="syslogRawPreview">
              <p>已核证 {{ syslogRawPreview.bytes }} 字节 · UTF-8 预览</p>
              <pre class="history-raw-preview" data-testid="multi-syslog-raw-preview">{{ syslogRawPreview.text }}</pre>
              <el-button v-if="canSaveSyslogRaw()" link :disabled="loading || syslogRawSaving" :loading="syslogRawSaving"
                data-testid="multi-syslog-raw-save" @click="saveSyslogRaw">另存原始报文</el-button>
              <p v-if="syslogRawSaveNotice" role="status" data-testid="multi-syslog-raw-save-status">{{ syslogRawSaveNotice }}</p>
            </template>
          </template>
        </template>
        <template v-else>
          {{logTime(row.item.received_ns)}} · {{row.target.peer?'其他电脑回传':'本机'}} {{row.target.kind==='AC_MESH_LINK'?'AC':'MR'}} Mesh-Link 命令观测 · {{row.target.name}} · 实际地址 {{row.item.observed_address}} · {{row.target.role==='PRIMARY'?'主管理地址':'备用管理地址'}} · 来源 {{row.item.source_id}} / 代次 {{row.item.generation_id}} · {{row.item.observations.length}} 条真实观测
          <el-button link @click="toggleMeshDetail(row)">查看已核证命令观测</el-button>
          <div v-if="focused===rowKey(row)">
            <p v-if="row.item.terminal_at_ns">任务终态时间：{{logTime(row.item.terminal_at_ns)}}，原始接收时刻见上方。</p>
            <ul><li v-for="obs in row.item.observations" :key="obs.ordinal">
              {{obs.peer_name||obs.peer_mac}} · MAC {{obs.peer_mac}} · {{obs.reported_link_state}} · RSSI {{obs.rssi??'未报告'}}
              <template v-if="'local_ap_name' in obs"> · 本端 {{obs.local_ap_name}} · MAC {{obs.local_mac}} · RX {{obs.rx_packets}} / TX {{obs.tx_packets}} · 设备报告时间 {{obs.device_clock??'未报告'}}</template>
              <template v-else> · {{obs.interface}} · {{obs.radio_mode}} · 在线时长 {{obs.reported_online_time}} · BSSID {{obs.bssid}}</template>
            </li></ul>
            <template v-if="selectedMrRaw">
              <el-button link :disabled="loading || mrRawLoading" :loading="mrRawLoading"
                data-testid="multi-mr-raw-read" @click="readMrRaw">读取原始回显</el-button>
              <el-button link :disabled="loading || mrRawSaving" :loading="mrRawSaving"
                data-testid="multi-mr-raw-save" @click="saveMrRaw">保存完整原始回显</el-button>
              <p v-if="mrRawReadFailed" role="alert">原始回显核证失败，请重试。</p>
              <p v-if="mrRawSaveNotice" role="status">{{ mrRawSaveNotice }}</p>
              <pre v-if="mrRawPreview" class="history-raw-preview" data-testid="multi-mr-raw-preview">{{ mrRawPreview }}</pre>
            </template>
          </div>
        </template>
      </li>
    </ol>
    <span v-if="page">第 {{page}} 页</span>
    <el-button :disabled="loading||!more||chartBlocksPaging" @click="manualNext">{{failed||cancelled?'重试当前读取':'下一页'}}</el-button>
  </section>
</template>
<style scoped>
.multi-history{border:1px solid var(--el-border-color-light);padding:12px;border-radius:8px}.multi-history ol{max-height:420px;overflow:auto}.multi-history li{padding:4px}.focused{background:var(--el-color-primary-light-9)}.multi-history p{font-size:13px;color:var(--el-text-color-secondary)}
.history-raw-preview { max-height: 16rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
