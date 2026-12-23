<script setup lang="ts">
import { ref, watch, onBeforeUnmount } from 'vue'
import { getNativeMrHistory, type MrHistoryTarget, type MrCommand, type MrHistoryCursor } from '../../api/v2NativeMrHistory'
import type { HistoryV2Event } from '../../types/historyV2'
import { formatBusinessDateTime } from '../../utils/dateTime'
const props=defineProps<{target:MrHistoryTarget;focused:string|null}>()
const emit=defineEmits<{markers:[events:HistoryV2Event[]]}>()
const commands=ref<MrCommand[]>([]), loading=ref(false), error=ref(false), cancelled=ref(false), loaded=ref(false)
const index=ref(0), next=ref<MrHistoryCursor|null>(null), cursors=ref<(MrHistoryCursor|undefined)[]>([undefined])
let controller:AbortController|undefined
const key=(item:MrCommand)=>'MR:'+item.received_ns+':'+item.task_id
const utc=(ns:string)=>new Date(Number(BigInt(ns)/1_000_000n)).toISOString()
const stamp=(ns:string)=>formatBusinessDateTime(utc(ns))+'.'+String(BigInt(ns)%1_000_000_000n).padStart(9,'0')
function stop(){controller?.abort();controller=undefined;loading.value=false;cancelled.value=true}
async function load(page=0,after?:MrHistoryCursor){
  controller?.abort();const request=controller=new AbortController()
  loading.value=true;error.value=false;cancelled.value=false
  try{
    const result=await getNativeMrHistory(props.target,{after,signal:request.signal})
    if(controller!==request||request.signal.aborted)return
    commands.value=result.items;next.value=result.next_cursor;loaded.value=true;index.value=page;cursors.value[page]=after;cursors.value.splice(page+1)
    emit('markers',result.items.map(item=>({event_id:key(item),timestamp:utc(item.received_ns),event_type:'MR_COMMAND_OBSERVATION',
      label:'MR 已核证命令观测',severity:'info',source_id:String(item.source_id),time_semantic:'receive_time'})))
  }catch{if(controller===request&&!request.signal.aborted)error.value=true}
  finally{if(controller===request){loading.value=false;controller=undefined}}
}
watch(()=>props.target,()=>{stop();commands.value=[];loaded.value=false;next.value=null;index.value=0;cursors.value=[undefined];emit('markers',[]);void load()},{immediate:true})
onBeforeUnmount(()=>{stop();emit('markers',[])})
defineExpose({stop,restart:()=>load()})
</script>
<template>
<section aria-label="MR Mesh-Link历史观测" class="mr-lane">
  <h4>MR Mesh-Link 命令观察</h4>
  <p>本机当前已登记来源的已提交观测，原始命令回显、回执与持久化事实已核证；仅显示命令真实报告的链路状态，不是连接/断开时间或日志事件因果。其他来源、原始未解析和缺失数据未枚举。</p>
  <p v-if="loading">正在读取 MR</p><p v-if="error" role="alert">MR 本页读取或原始证据核验失败。</p><p v-if="cancelled">已停止 MR 查询。</p>
  <p v-if="loaded&&!commands.length">没有匹配的已提交 MR 观测。</p>
  <el-button v-if="loading" @click="stop">停止 MR 查询</el-button>
  <el-button @click="load()">重新读取 MR</el-button>
  <div v-for="item in commands" :key="key(item)" :class="{focused:focused===key(item)}">
    <details :open="focused===key(item)"><summary>{{stamp(item.received_ns)}} · {{item.observed_address}} · 来源 {{item.source_id}} / 代次 {{item.generation_id}} · {{item.observations.length}} 条真实观测</summary>
      <ul><li v-for="row in item.observations" :key="row.ordinal">{{row.peer_name || row.peer_mac}} · {{row.interface}} · {{row.reported_link_state}} · RSSI {{row.rssi}} · {{row.radio_mode}} · 在线时长 {{row.reported_online_time}} · BSSID {{row.bssid}}</li></ul>
    </details>
  </div>
  <el-button :disabled="loading||index===0" @click="load(index-1,cursors[index-1])">MR 上一页</el-button> 第 {{index+1}} 页
  <el-button :disabled="loading||!next" @click="load(index+1,next ?? undefined)">MR 下一页</el-button>
</section>
</template>
<style scoped>.mr-lane{border:1px solid var(--el-border-color-light);padding:12px;border-radius:8px}.mr-lane ul{max-height:220px;overflow:auto}.focused{background:var(--el-color-primary-light-9)}</style>
