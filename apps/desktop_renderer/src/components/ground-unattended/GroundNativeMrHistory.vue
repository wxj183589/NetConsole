<script setup lang="ts">
import { ref, watch, onBeforeUnmount } from 'vue'
import { downloadBackendResource } from '../../platform/runtime'
import { getNativeMrHistory, meshObservationDownloadRequest, type MrHistoryTarget, type MrCommand, type MrHistoryCursor } from '../../api/v2NativeMrHistory'
import type { HistoryV2Event } from '../../types/historyV2'
import { formatBusinessDateTime } from '../../utils/dateTime'
import { t } from '../../i18n/runtime'
import GroundNativeMrRssi from './GroundNativeMrRssi.vue'
const props=defineProps<{target:MrHistoryTarget;focused:string|null;ac?:boolean;peer?:boolean;copied?:boolean}>()
const emit=defineEmits<{markers:[events:HistoryV2Event[]]}>()
const commands=ref<MrCommand[]>([]), loading=ref(false), error=ref(false), cancelled=ref(false), loaded=ref(false)
const index=ref(0), next=ref<MrHistoryCursor|null>(null), cursors=ref<(MrHistoryCursor|undefined)[]>([undefined])
const chartFocused=ref<string|null>(null)
let controller:AbortController|undefined
const attempted=ref<{page:number;after?:MrHistoryCursor}>()
let visible=true
let exportGeneration=0
const exporting=ref(false),exportNotice=ref('')
const key=(item:MrCommand)=>(props.copied?'COPY:':props.peer?'PEER:':'LOCAL:')+(props.ac?'AC:':'MR:')+item.received_ns+':'+item.task_id
const utc=(ns:string)=>new Date(Number(BigInt(ns)/1_000_000n)).toISOString()
const stamp=(ns:string)=>formatBusinessDateTime(utc(ns))+'.'+String(BigInt(ns)%1_000_000_000n).padStart(9,'0')
function stop(){controller?.abort();controller=undefined;loading.value=false;cancelled.value=true}
async function load(page=0,after?:MrHistoryCursor){
  controller?.abort();const request=controller=new AbortController()
  attempted.value={page,after}
  loading.value=true;error.value=false;cancelled.value=false
  try{
    const result=await getNativeMrHistory(props.target,{after,signal:request.signal,...(props.ac?{operation:'AC_MESH_LINK' as const}:{}),...(props.peer?{peer:true}:{}),...(props.copied?{copied:true}:{})})
    if(controller!==request||request.signal.aborted)return
    attempted.value=undefined
    chartFocused.value=null;commands.value=result.items;next.value=result.next_cursor;loaded.value=true;index.value=page;cursors.value[page]=after;cursors.value.splice(page+1)
    emit('markers',result.items.map(item=>({event_id:key(item),timestamp:utc(item.received_ns),event_type:props.ac?'AC_COMMAND_OBSERVATION':'MR_COMMAND_OBSERVATION',
      label:(props.copied?'副本 ':props.peer?'回传 ':'本机 ')+(props.ac?'AC':'MR')+' 已核证命令观测',severity:'info',source_id:String(item.source_id),time_semantic:'receive_time'})))
  }catch{if(controller===request&&!request.signal.aborted)error.value=true}
  finally{if(controller===request){loading.value=false;controller=undefined}}
}
function retry(){
  const previous=attempted.value
  if(previous&&!loading.value&&(error.value||cancelled.value))void load(previous.page,previous.after)
}
async function exportObservations(){
  if(exporting.value||!visible||props.copied)return
  const generation=exportGeneration
  const failed=()=>t('ground.history.export_failed', '导出未完成，可重试。')
  exporting.value=true;exportNotice.value=''
  try{
    const request=meshObservationDownloadRequest({...props.target},{ac:props.ac,peer:props.peer})
    const result=await downloadBackendResource(request)
    if(!visible||generation!==exportGeneration)return
    exportNotice.value=result.status==='saved'?'已保存选定范围全部已核证命令观测及原始回显。':
      result.status==='cancelled'?'已取消保存。':result.status==='started'?'已发起保存，尚未确认完成。':failed()
  }catch{if(visible&&generation===exportGeneration)exportNotice.value=failed()}
  finally{exporting.value=false}
}
watch(()=>[props.target,props.ac,props.peer,props.copied],()=>{exportGeneration++;exportNotice.value='';stop();chartFocused.value=null;commands.value=[];loaded.value=false;next.value=null;index.value=0;cursors.value=[undefined];emit('markers',[]);void load()},{immediate:true})
onBeforeUnmount(()=>{visible=false;stop();emit('markers',[])})
defineExpose({stop,restart:()=>load(),loading})
</script>
<template>
<section  :aria-label="(ac?'AC':'MR')+' Mesh-Link历史观测'" class="mr-lane">
  <h4>{{copied?'整站副本':peer?'其他电脑回传':'本机'}} {{ac?'AC':'MR'}} Mesh-Link 命令观察</h4>
  <p>{{copied ? '整站副本依据已验证清单，保留原设备、来源与代次；不代表原机器物理文件身份，暂不包含其他电脑回传。' : peer ? '其他电脑来源已核对原始回执及本机持久映射；需停止采集后读取。' : '本机当前已登记来源的已提交观测。'}}原始命令回显、回执与持久化事实已核证；仅显示命令真实报告的链路状态，不是连接/断开时间或日志事件因果。{{copied ? "回传、原始未解析及缺失数据未枚举。" : "其他来源、原始未解析和缺失数据未枚举。"}}</p>
  <p v-if="loading">正在读取 {{ac?'AC':'MR'}}</p><p v-if="error" role="alert">{{ac?'AC':'MR'}} 本页读取或原始证据核验失败。</p><p v-if="cancelled">已停止 {{ac?'AC':'MR'}} 查询。</p>
  <p v-if="loaded&&!commands.length&&!loading&&!error&&!cancelled">没有匹配的已提交 {{ac?'AC':'MR'}} 观测。</p>
  <el-button v-if="loading" @click="stop">停止 {{ac?'AC':'MR'}} 查询</el-button>
  <el-button v-if="attempted && (error || cancelled)" data-testid="mesh-observation-retry" @click="retry">{{ t('common.retry', '重试') }}</el-button>
  <el-button @click="load()">重新读取 {{ac?'AC':'MR'}}</el-button>
  <el-button v-if="!copied" :disabled="exporting" :loading="exporting" @click="exportObservations">导出所选范围全部{{peer?'回传':'本机'}}观测及原始回显</el-button>
  <p v-if="!copied">导出需停止采集，最多256个完整命令、16384条观测、32 MiB；超过上限不保存部分文件。</p>
  <p v-if="exporting || exportNotice" role="status" data-testid="mesh-observation-export-status">{{ exporting ? t('ground.history.export_pending', '导出仍在进行。如已打开保存对话框，请先完成或取消。') : exportNotice }}</p>
  <GroundNativeMrRssi v-if="!ac&&!peer&&!copied&&loaded&&!loading&&!error&&!cancelled" :commands="commands" :from="target.from" :before="target.before" :page="index+1" @select="chartFocused=$event" />
  <div v-for="item in commands" :key="key(item)" :class="{focused:focused===key(item)||chartFocused===String(item.task_id)}">
    <details :open="focused===key(item)||chartFocused===String(item.task_id)"><summary>{{stamp(item.received_ns)}} · {{item.observed_address}} · 来源 {{item.source_id}} / 代次 {{item.generation_id}} · {{item.observations.length}} 条真实观测</summary>
      <p v-if="item.terminal_at_ns">原接收时间见标题，任务终态记录：{{stamp(item.terminal_at_ns)}}</p>
      <ul><li v-for="row in item.observations" :key="row.ordinal">{{row.peer_name || row.peer_mac}} · {{row.reported_link_state}} · RSSI {{row.rssi ?? '未报告'}} ·
        <template v-if="'local_ap_name' in row">本端 {{row.local_ap_name}} · MAC {{row.local_mac}} · RX {{row.rx_packets}} / TX {{row.tx_packets}} · 设备报告时间 {{row.device_clock ?? '未报告'}}</template>
        <template v-else>{{row.interface}} · {{row.radio_mode}} · 在线时长 {{row.reported_online_time}} · BSSID {{row.bssid}}</template></li></ul>
    </details>
  </div>
  <el-button :disabled="loading||index===0" @click="load(index-1,cursors[index-1])">{{ac?'AC':'MR'}} 上一页</el-button> 第 {{index+1}} 页
  <el-button :disabled="loading||!next" @click="load(index+1,next ?? undefined)">{{ac?'AC':'MR'}} 下一页</el-button>
</section>
</template>
<style scoped>.mr-lane{border:1px solid var(--el-border-color-light);padding:12px;border-radius:8px}.mr-lane ul{max-height:220px;overflow:auto}.focused{background:var(--el-color-primary-light-9)}</style>
