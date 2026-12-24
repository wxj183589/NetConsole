<script setup lang="ts">
import { ref,shallowRef,onBeforeUnmount } from 'vue'
import type { ActiveRuntimeConfig } from '../../platform/types'
import { getRuntimeConfig,getPlatformAdapter,onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { ApiRequestError } from '../../api/client'
import { runLocalHostDiagnostic,stopLocalHostDiagnostic,type HostDiagnosticKind,type HostDiagnosticResult } from '../../api/v2LocalHostDiagnostic'
type Scope=NonNullable<ActiveRuntimeConfig['integerPersistentReadOnly']>
type Running={scope:Scope;kind:HostDiagnosticKind;token:string;target:string}
const kind=ref<HostDiagnosticKind>('dns'),target=ref('localhost')
const running=shallowRef<Running>(),result=shallowRef<HostDiagnosticResult>(),error=ref(''),stopping=ref(false)
const resultRun=shallowRef<Running>(),copyStatus=ref('')
const statusNames={completed:'系统命令已退出',failed:'系统命令失败',timeout:'已超时并结束',cancelled:'已取消并结束',drain_unconfirmed:'原进程退出尚未确认'}
function sameScope(scope:Scope) {
  const current=getRuntimeConfig().integerPersistentReadOnly
  return current?.siteId===scope.siteId&&current.launchId===scope.launchId
}
function token(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')}
async function start() {
  const scope=getRuntimeConfig().integerPersistentReadOnly
  if(!scope||running.value)return
  const value=kind.value==='interfaces'?'local':target.value.trim()
  if(!value||value.length>253||/\s/.test(value)){error.value='请输入单个明确目标';return}
  const run=running.value={scope,kind:kind.value,token:token(),target:value}
  result.value=undefined;resultRun.value=undefined;copyStatus.value='';error.value='';stopping.value=false
  try{
    const answer=await runLocalHostDiagnostic(scope,run.kind,run.token,value)
    if(running.value!==run||!sameScope(scope))return
    resultRun.value=run
    result.value=answer
    if(answer.status!=='drain_unconfirmed') running.value=undefined
  }catch(cause){
    if(running.value===run&&sameScope(scope)){
      error.value=String(cause)
      if(cause instanceof ApiRequestError&&[400,401,403,404,409,422].includes(cause.status))running.value=undefined
      else { resultRun.value=run;result.value={status:'drain_unconfirmed',returncode:null,output:'诊断响应未核实，请确认原进程退出。',output_truncated:false} }
    }
  }finally{if(running.value===run||!running.value)stopping.value=false}
}
async function stop() {
  const run=running.value
  if(!run||stopping.value||!sameScope(run.scope))return
  stopping.value=true
  try{
    const status=await stopLocalHostDiagnostic(run.scope,run.kind,run.token)
    if(running.value!==run)return
    if(status==='drained'){
      running.value=undefined
      resultRun.value=run
      result.value={status:'cancelled',returncode:null,output:'原进程退出及输出排空已确认；不代表目标诊断成功。',output_truncated:false}
    }else if(status!=='requested'){
      stopping.value=false
      error.value=status==='not_owned'?'停止尚未被本次诊断确认。':'进程退出尚未确认，请重试。'
    }
  }catch(cause){if(running.value===run){stopping.value=false;error.value=String(cause)}}
}
function invalidate(){
  const run=running.value
  if(run&&sameScope(run.scope))void stopLocalHostDiagnostic(run.scope,run.kind,run.token).catch(()=>undefined)
  running.value=undefined;result.value=undefined;resultRun.value=undefined;copyStatus.value='';error.value='';stopping.value=false
}
const unsubscribe=onPlatformRuntimeStatusChanged(status=>{if(status.state!=='ready'||(running.value&&!sameScope(running.value.scope))||(resultRun.value&&!sameScope(resultRun.value.scope)))invalidate()})
async function copyResult(){
  const run=resultRun.value, value=result.value
  if(!run||!value||!sameScope(run.scope))return
  copyStatus.value=''
  const text=[`诊断类型：${run.kind}`,`目标：${run.kind==='interfaces'?'本机':run.target}`,`状态：${statusNames[value.status]}`,`退出码：${value.returncode??'未确认'}`,`输出截断：${value.output_truncated?'是（非完整）':'否'}`,'',value.output].join('\n')
  try{
    const answer=await getPlatformAdapter().writeClipboardText(text)
    if(resultRun.value===run&&result.value===value&&sameScope(run.scope))copyStatus.value=answer.success?'已复制诊断结果':'复制失败'
  }catch{
    if(resultRun.value===run&&result.value===value&&sameScope(run.scope))copyStatus.value='复制失败'
  }
}
onBeforeUnmount(()=>{unsubscribe();invalidate()})
</script>
<template>
  <el-card shadow="never">
    <template #header><h2>网络诊断 · 单个 Ping / DNS 查询 / Traceroute / 本机网卡</h2></template>
    <p>仅在开始后使用 Windows 标准系统工具处理单个明确目标。DNS 为主机名，单个 Ping 与 Traceroute 为单个 IP。Ping 仅发送一次请求（等待上限 1 秒），不启动采集任务、不生成历史记录。本机网卡仅读取本机当前配置，不修改网卡或连接设备。诊断命令最长 25 秒，不执行扫描。只检测有权限的目标。</p>
    <div class="host-controls">
      <label>类型 <select v-model="kind" :disabled="Boolean(running)" @change="target=kind==='dns'?'localhost':'127.0.0.1'"><option value="dns">DNS 查询</option><option value="single_ping">单个 Ping</option><option value="interfaces">本机网卡</option><option value="traceroute">Traceroute</option></select></label>
      <label v-if="kind!=='interfaces'">目标 <el-input v-model="target" :disabled="Boolean(running)"/></label>
      <el-button type="primary" :disabled="Boolean(running)" data-testid="native-host-start" @click="start">开始诊断</el-button>
      <el-button v-if="running" :disabled="stopping" data-testid="native-host-stop" @click="stop">{{stopping?'等待原进程退出':result?.status==='drain_unconfirmed'?'重试确认退出':'停止'}}</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <template v-if="result">
      <p>{{statusNames[result.status]}}<span v-if="result.returncode!==null">（退出码 {{result.returncode}}）</span>。请依据实际输出判断解析或路径结果。</p>
      <el-button data-testid="native-host-copy" @click="copyResult">复制诊断结果</el-button><span role="status">{{copyStatus}}</span>
      <pre class="host-output">{{result.output}}</pre>
      <p v-if="result.output_truncated">显示已达 64 KiB 上限，其余输出已排空，不伪造完整结果。</p>
    </template>
  </el-card>
</template>
<style scoped>
.host-controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.host-controls label{display:flex;align-items:center;gap:8px}
.host-output{white-space:pre-wrap;overflow-wrap:anywhere;max-height:25rem;overflow:auto}
</style>
