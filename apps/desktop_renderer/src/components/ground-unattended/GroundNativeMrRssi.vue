<script setup lang="ts">
import { computed } from 'vue'
import type { MrCommand } from '../../api/v2NativeMrHistory'
import { syslogHistoryDateNs } from '../../api/v2CopySyslogHistory'

const props=defineProps<{commands:MrCommand[];from:string;before:string;page:number}>()
const emit=defineEmits<{select:[taskId:string]}>()
// All points are actual rows of the already-verified bounded local command
// page. No active/standby inference, interpolation, normalization or resample.
const points=computed(()=>props.commands.flatMap(command=>command.observations.flatMap(row=>{
  if(!('interface' in row)||!Number.isSafeInteger(row.rssi))return []
  return [{key:`${command.task_id}:${row.ordinal}`,task:String(command.task_id),ns:command.received_ns,
    value:row.rssi,peer:row.peer_mac,bssid:row.bssid,iface:row.interface,state:row.reported_link_state}]
})))
const bounds=computed(()=>{
  if(!points.value.length)return {low:0,high:1}
  let low=Math.min(...points.value.map(p=>p.value)),high=Math.max(...points.value.map(p=>p.value))
  if(low===high){low--;high++}
  return {low,high}
})
const start=computed(()=>syslogHistoryDateNs(props.from)),end=computed(()=>syslogHistoryDateNs(props.before))
const x=(ns:string)=>44+Math.max(0,Math.min(1,Number(BigInt(ns)-start.value)/Number(end.value-start.value)))*680
const y=(value:number)=>12+(bounds.value.high-value)/(bounds.value.high-bounds.value.low)*136
const description=(point:typeof points.value[number])=>`原始接收 ${point.ns} ns UTC；RSSI ${point.value}；${point.peer} · BSSID ${point.bssid} · ${point.iface} · ${point.state}`
</script>
<template>
  <section v-if="points.length" class="mr-rssi" aria-label="MR 已核证 RSSI 观测散点">
    <h5>MR RSSI 观测 · 第 {{page}} 页 · {{points.length}} 个实际报告值</h5>
    <p>横轴为所选接收时间窗，纵轴保留设备报告原值（不转换单位）。同一时刻多链路保留为独立点；不连线、不补采、不推断主链路或切换，未解析及其他页不绘制。Channel Busy 尚无正式原生采集证据。</p>
    <svg viewBox="0 0 744 165" role="group" aria-label="按命令接收时刻绘制本页 RSSI">
      <path d="M44 12V148H724" fill="none" stroke="currentColor" opacity=".5"/>
      <text x="40" y="16" text-anchor="end">{{bounds.high}}</text><text x="40" y="149" text-anchor="end">{{bounds.low}}</text>
      <circle v-for="point in points" :key="point.key" data-testid="native-mr-rssi-point" :data-task="point.task" :data-received-ns="point.ns" :data-rssi="point.value"
        :cx="x(point.ns)" :cy="y(point.value)" r="3.5" tabindex="0" role="button" :aria-label="description(point)"
        @click="emit('select',point.task)" @keydown.enter.prevent="emit('select',point.task)" @keydown.space.prevent="emit('select',point.task)"><title>{{description(point)}}</title></circle>
    </svg>
    <div class="axis"><span>{{from}}</span><span>{{before}}（不含）</span></div>
  </section>
</template>
<style scoped>.mr-rssi{padding:8px;border:1px solid var(--el-border-color-light);border-radius:6px}.mr-rssi h5{margin:0}.mr-rssi svg{width:100%;max-height:260px;color:var(--el-text-color-regular);font-size:10px}.mr-rssi text{fill:currentColor}.mr-rssi circle{fill:var(--el-color-primary);stroke:var(--el-bg-color);stroke-width:1;cursor:pointer}.mr-rssi circle:focus{stroke:var(--el-text-color-primary);stroke-width:2}.axis{display:flex;justify-content:space-between;flex-wrap:wrap;font-size:12px;color:var(--el-text-color-secondary)}</style>
