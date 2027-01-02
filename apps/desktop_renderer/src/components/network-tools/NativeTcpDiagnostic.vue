<script setup lang="ts">
import { onBeforeUnmount,ref,shallowRef } from 'vue'
import { getRuntimeConfig,getPlatformAdapter,onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { requestLocalTcp,stopLocalTcp,type LocalTcpResult } from '../../api/v2LocalTcpDiagnostic'
import type { ActiveRuntimeConfig } from '../../platform/types'
import NcDataTable from '../table/NcDataTable.vue'
import type { NcTableColumn } from '../table/NcTableColumn'

type Scope=NonNullable<ActiveRuntimeConfig['integerPersistentReadOnly']>
type Running={scope:Scope;token:string}
const target=ref('127.0.0.1'),port=ref(443),timeout=ref(1000)
const active=shallowRef<Running>(),result=shallowRef<LocalTcpResult>(),error=ref(''),stopping=ref(false)
const resultRun=shallowRef<Running>(),copyStatus=ref('')
const names={open:'端口可连接',closed:'连接被拒绝',timeout:'连接超时',failed:'检测失败',cancelled:'已取消'}
const columns:NcTableColumn<LocalTcpResult>[]=[
  {key:'target',label:'目标地址',valueType:'text'},{key:'resolved_ip',label:'实际连接 IP',valueType:'text'},{key:'port',label:'端口',valueType:'text'},
  {key:'status',label:'状态',valueType:'text',displayValue:r=>names[r.status]},
  {key:'latency_ms',label:'连接时延 (ms)',valueType:'text'},
  {key:'timestamp',label:'时间',valueType:'text'},{key:'error',label:'错误信息',valueType:'text'},
]
function sameScope(scope:Scope) {
  const current=getRuntimeConfig().integerPersistentReadOnly
  return current?.siteId===scope.siteId&&current.launchId===scope.launchId
}
function token() {return Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')}
function validIpv4(value:string) {
  const parts=value.split('.')
  return parts.length===4&&parts.every(p=>/^(0|[1-9][0-9]{0,2})$/.test(p)&&Number(p)<=255)
}
async function start() {
  const scope=getRuntimeConfig().integerPersistentReadOnly
  if(active.value||!scope)return
  if(!validIpv4(target.value)||!Number.isInteger(port.value)||port.value<1||port.value>65535||!Number.isInteger(timeout.value)||timeout.value<100||timeout.value>5000){error.value='请输入单个 IPv4 地址、有效 TCP 端口及超时。';return}
  const run=active.value={scope,token:token()}
  result.value=undefined;resultRun.value=undefined;copyStatus.value='';error.value='';stopping.value=false
  try {
    const value=await requestLocalTcp(scope,run.token,target.value,port.value,timeout.value)
    if(active.value===run&&sameScope(scope)){resultRun.value=run;result.value=value}
  }catch(cause){if(active.value===run&&sameScope(scope))error.value=String(cause)}
  finally{if(active.value===run){active.value=undefined;stopping.value=false}}
}
async function stop() {
  const run=active.value
  if(!run||stopping.value||!sameScope(run.scope))return
  stopping.value=true
  try{
    const accepted=await stopLocalTcp(run.scope,run.token)
    if(active.value===run&&!accepted){stopping.value=false;error.value='停止尚未被本次检测确认，可重试。'}
  }catch(cause){if(active.value===run){stopping.value=false;error.value=String(cause)}}
}
function invalidate() {
  const run=active.value
  if(run&&sameScope(run.scope))void stopLocalTcp(run.scope,run.token).catch(()=>undefined)
  active.value=undefined;result.value=undefined;resultRun.value=undefined;copyStatus.value='';error.value='';stopping.value=false
}
const unsubscribe=onPlatformRuntimeStatusChanged(status=>{if(status.state!=='ready'||(active.value&&!sameScope(active.value.scope))||(resultRun.value&&!sameScope(resultRun.value.scope)))invalidate()})
async function copyResult(){
  const run=resultRun.value,value=result.value
  if(!run||!value||!sameScope(run.scope))return
  copyStatus.value=''
  const text=[`TCP 单次诊断`,`目标：${value.target}:${value.port}`,`实际连接 IP：${value.resolved_ip||'未确认'}`,
    `状态：${names[value.status]}`,`连接时延：${value.latency_ms===null?'未确认':value.latency_ms+' ms'}`,
    `时间：${value.timestamp||'未确认'}`,`错误信息：${value.error||'无'}`].join('\n')
  try {
    const answer=await getPlatformAdapter().writeClipboardText(text)
    if(resultRun.value===run&&result.value===value&&sameScope(run.scope))copyStatus.value=answer.success?'已复制本次 TCP 诊断结果':'复制失败'
  }catch{if(resultRun.value===run&&result.value===value&&sameScope(run.scope))copyStatus.value='复制失败'}
}
onBeforeUnmount(()=>{unsubscribe();invalidate()})
</script>
<template>
  <el-card shadow="never">
    <template #header><h2>网络诊断 · TCP Ping</h2></template>
    <p>仅在点击开始后连接明确指定的单个 IPv4 端口，不发送应用数据，不执行扫描。请仅检测有权限的目标；其他网络诊断尚未接管。</p>
    <div class="tcp-controls">
      <label>目标地址 <el-input v-model="target" :disabled="Boolean(active)" /></label>
      <label>端口 <el-input-number v-model="port" :min="1" :max="65535" :disabled="Boolean(active)" /></label>
      <label>超时 ms <el-input-number v-model="timeout" :min="100" :max="5000" :disabled="Boolean(active)" /></label>
      <el-button type="primary" :disabled="Boolean(active)" data-testid="native-tcp-start" @click="start">开始检测</el-button>
      <el-button v-if="active" :disabled="stopping" data-testid="native-tcp-stop" @click="stop">{{stopping?'正在停止，等待连接关闭':'停止'}}</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <div v-if="result"><el-button data-testid="native-tcp-copy" @click="copyResult">复制本次结果</el-button><span role="status">{{copyStatus}}</span></div>
    <NcDataTable v-if="result" :data="[result]" :columns="columns" table-id="network-toolbox-native-tcp" route-key="/network-tools" />
  </el-card>
</template>
<style scoped>
.tcp-controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.tcp-controls label{display:flex;align-items:center;gap:8px}
</style>
