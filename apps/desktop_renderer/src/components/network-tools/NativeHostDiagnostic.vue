<script setup lang="ts">
import { ref,shallowRef,onBeforeUnmount,watch } from 'vue'
import type { ActiveRuntimeConfig } from '../../platform/types'
import { getRuntimeConfig,getPlatformAdapter,onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { ApiRequestError } from '../../api/client'
import { runLocalHostDiagnostic,stopLocalHostDiagnostic,type HostDiagnosticKind,type HostDiagnosticResult } from '../../api/v2LocalHostDiagnostic'
type Scope=NonNullable<ActiveRuntimeConfig['integerPersistentReadOnly']>
type Running={scope:Scope;kind:HostDiagnosticKind;token:string;target:string}
const props=withDefaults(defineProps<{trafficOnly?:boolean;wirelessOnly?:boolean}>(),{trafficOnly:false,wirelessOnly:false})
const kind=ref<HostDiagnosticKind>(props.trafficOnly?'iperf_client':props.wirelessOnly?'wireless_scan':'dns'),target=ref(props.trafficOnly?'127.0.0.1':'localhost'),port=ref(5201),authorized=ref(false)
watch([target,port],()=>{authorized.value=false})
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
  const address=(kind.value==='interfaces'||kind.value==='wireless_scan')?'local':target.value.trim()
  if(kind.value==='iperf_client'&&(!authorized.value||!Number.isInteger(port.value)||port.value<1||port.value>65535)){error.value='请填写有效端口并确认目标授权';return}
  const value=kind.value==='iperf_client'?`${address}:${port.value}`:address
  if(!value||value.length>253||/\s/.test(value)){error.value='请输入单个明确目标';return}
  const run=running.value={scope,kind:kind.value,token:token(),target:value}
  result.value=undefined;resultRun.value=undefined;copyStatus.value='';error.value='';stopping.value=false
  try{
    const approved=authorized.value
    authorized.value=false
    const answer=await runLocalHostDiagnostic(scope,run.kind,run.token,value,approved)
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
  running.value=undefined;result.value=undefined;resultRun.value=undefined;copyStatus.value='';error.value='';stopping.value=false;authorized.value=false
}
const unsubscribe=onPlatformRuntimeStatusChanged(status=>{if(status.state!=='ready'||(running.value&&!sameScope(running.value.scope))||(resultRun.value&&!sameScope(resultRun.value.scope)))invalidate()})
async function copyResult(){
  const run=resultRun.value, value=result.value
  if(!run||!value||!sameScope(run.scope))return
  copyStatus.value=''
  const text=[`诊断类型：${run.kind}`,`目标：${(run.kind==='interfaces'||run.kind==='wireless_scan')?'本机':run.target}`,`状态：${statusNames[value.status]}`,`退出码：${value.returncode??'未确认'}`,`输出截断：${value.output_truncated?'是（非完整）':'否'}`,'',value.output].join('\n')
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
    <template #header><h2 v-if="trafficOnly">流量测试 · iPerf TCP 客户端</h2><h2 v-else-if="wirelessOnly">无线扫描 · 本机当前观测</h2><h2 v-else>网络诊断 · 单个 Ping / DNS 查询 / Traceroute / 本机网卡</h2></template>
    <p v-if="trafficOnly">当前已接管本机 iPerf TCP 客户端，单流上传 3 秒、目标速率 1 Mbps；仅向明确授权的 IPv4 服务端发起测试。服务端启动、高频 Ping、UDP、历史流量任务尚未接管。</p>
    <p v-else-if="wirelessOnly">仅在点击后使用本机 Windows 无线网络工具读取当前可见 BSSID；不连接或配置无线网络。显示系统实际返回的字段，不推断轨旁 AP 归属。项目、历史、自动刷新、AP 身份关联尚未接管。</p>
    <p v-else>仅在开始后使用 Windows 标准系统工具处理单个明确目标。DNS 为主机名，单个 Ping 与 Traceroute 为单个 IP。Ping 仅发送一次请求（等待上限 1 秒），不启动采集任务、不生成历史记录。本机网卡仅读取本机当前配置，不修改网卡或连接设备。诊断命令最长 25 秒，不执行扫描。只检测有权限的目标。</p>
    <div class="host-controls">
      <label v-if="!trafficOnly&&!wirelessOnly">类型 <select v-model="kind" :disabled="Boolean(running)" @change="target=kind==='dns'?'localhost':'127.0.0.1'"><option value="dns">DNS 查询</option><option value="single_ping">单个 Ping</option><option value="interfaces">本机网卡</option><option value="traceroute">Traceroute</option></select></label>
      <label v-if="kind!=='interfaces'&&!wirelessOnly">目标 <el-input v-model="target" :disabled="Boolean(running)"/></label>
      <label v-if="trafficOnly">端口 <input type="number" min="1" max="65535" v-model.number="port" :disabled="Boolean(running)" /></label>
      <label v-if="trafficOnly"><input type="checkbox" v-model="authorized" :disabled="Boolean(running)" />我确认目标及流量测试已获授权</label>
      <el-button type="primary" :disabled="Boolean(running)||(trafficOnly&&!authorized)" data-testid="native-host-start" @click="start">{{trafficOnly?'开始 iPerf Client':wirelessOnly?'扫描本机无线网络':'开始诊断'}}</el-button>
      <el-button v-if="running" :disabled="stopping" data-testid="native-host-stop" @click="stop">{{stopping?'等待原进程退出':result?.status==='drain_unconfirmed'?'重试确认退出':'停止'}}</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <template v-if="result">
      <p>{{statusNames[result.status]}}<span v-if="result.returncode!==null">（退出码 {{result.returncode}}）</span>。{{trafficOnly?'请依据实际输出判断带宽测试结果。':wirelessOnly?'请依据实际输出判断扫描结果。':'请依据实际输出判断解析或路径结果。'}}</p>
      <el-button data-testid="native-host-copy" @click="copyResult">复制诊断结果</el-button><span role="status">{{copyStatus}}</span>
      <template v-if="wirelessOnly&&result.wireless">
        <p v-if="result.wireless.status==='observed'">已解析 {{result.wireless.rows.length}} 条 BSSID 观测（不代表全部无线网络）。</p>
        <p v-else-if="result.wireless.status==='truncated'">结果达到输出上限，显示不完整。</p>
        <p v-else-if="result.wireless.status==='not_parsed'">未解析出可核证 BSSID；不代表附近没有无线网络。</p>
        <p v-else>无线扫描未完成，无法提供可核证观测。</p>
        <el-table v-if="result.wireless.rows.length" :data="result.wireless.rows" max-height="420">
          <el-table-column prop="ssid" label="SSID" /><el-table-column prop="bssid" label="BSSID" />
          <el-table-column prop="quality" label="信号质量 (%)" /><el-table-column prop="channel" label="频道" />
          <el-table-column prop="phy_type" label="无线类型" /><el-table-column prop="auth" label="认证" /><el-table-column prop="encryption" label="加密" />
        </el-table>
      </template>
      <pre class="host-output">{{result.output}}</pre>
      <p v-if="result.output_truncated">显示已达 64 KiB 上限，其余输出已排空，不伪造完整结果。</p>
    </template>
  </el-card>
</template>
<style scoped>
.host-controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.host-controls label{display:flex;align-items:center;gap:8px}
.host-output{white-space:pre-wrap;overflow-wrap:anywhere;max-height:25rem;overflow:auto}
</style>
