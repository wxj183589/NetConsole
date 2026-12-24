<script setup lang="ts">
import { ref,shallowRef,onBeforeUnmount,watch } from 'vue'
import type { ActiveRuntimeConfig } from '../../platform/types'
import { getRuntimeConfig,getPlatformAdapter,onPlatformRuntimeStatusChanged,downloadBackendResource } from '../../platform/runtime'
import { ApiRequestError } from '../../api/client'
import { runLocalHostDiagnostic,stopLocalHostDiagnostic,type HostDiagnosticKind,type HostDiagnosticResult } from '../../api/v2LocalHostDiagnostic'
type Scope=NonNullable<ActiveRuntimeConfig['integerPersistentReadOnly']>
type Running={scope:Scope;kind:HostDiagnosticKind;token:string;target:string;count?:number}
const props=withDefaults(defineProps<{trafficOnly?:boolean;wirelessOnly?:boolean}>(),{trafficOnly:false,wirelessOnly:false})
const kind=ref<HostDiagnosticKind>(props.trafficOnly?'iperf_client':props.wirelessOnly?'wireless_scan':'dns'),target=ref(props.trafficOnly?'127.0.0.1':'localhost'),port=ref(5201),authorized=ref(false),pingCount=ref(4)
watch([target,port],()=>{authorized.value=false})
const running=shallowRef<Running>(),result=shallowRef<HostDiagnosticResult>(),error=ref(''),stopping=ref(false)
const resultRun=shallowRef<Running>(),copyStatus=ref('')
const selectedRows=ref<number[]>([]),exportBusy=ref(false),exportStatus=ref('')
type TrafficEntry={run:Running;result:HostDiagnosticResult;sequence:number}
const trafficResults=shallowRef<TrafficEntry[]>([])
let trafficSequence=0
const statusNames={completed:'系统命令已退出',failed:'系统命令失败',timeout:'已超时并结束',cancelled:'已取消并结束',drain_unconfirmed:'原进程退出尚未确认'}
function sameScope(scope:Scope) {
  const current=getRuntimeConfig().integerPersistentReadOnly
  return current?.siteId===scope.siteId&&current.launchId===scope.launchId
}
function rememberTraffic(run:Running,answer:HostDiagnosticResult){
  if(!props.trafficOnly||run.kind!=='iperf_client'||answer.status==='drain_unconfirmed'||!sameScope(run.scope)||trafficResults.value.some(entry=>entry.run.token===run.token))return
  trafficResults.value=[{run,result:answer,sequence:++trafficSequence},...trafficResults.value].slice(0,8)
}
function selectTraffic(entry:TrafficEntry){
  if(running.value||!sameScope(entry.run.scope))return
  resultRun.value=entry.run;result.value=entry.result;copyStatus.value='';error.value=''
}
function token(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')}
async function start() {
  const scope=getRuntimeConfig().integerPersistentReadOnly
  if(!scope||running.value||exportBusy.value)return
  const address=(kind.value==='interfaces'||kind.value==='wireless_scan')?'local':target.value.trim()
  if(kind.value==='iperf_client'&&(!authorized.value||!Number.isInteger(port.value)||port.value<1||port.value>65535)){error.value='请填写有效端口并确认目标授权';return}
  if(kind.value==='repeat_ping'&&(!Number.isInteger(pingCount.value)||pingCount.value<2||pingCount.value>10)){error.value='请输入2–10次有限连续 Ping';return}
  const value=kind.value==='iperf_client'?`${address}:${port.value}`:address
  if(!value||value.length>253||/\s/.test(value)){error.value='请输入单个明确目标';return}
  const run=running.value={scope,kind:kind.value,token:token(),target:value,...(kind.value==='repeat_ping'?{count:pingCount.value}:{})}
  result.value=undefined;resultRun.value=undefined;copyStatus.value='';selectedRows.value=[];exportStatus.value='';error.value='';stopping.value=false
  try{
    const approved=authorized.value
    authorized.value=false
    const answer=await runLocalHostDiagnostic(scope,run.kind,run.token,value,approved,run.count)
    if(running.value!==run||!sameScope(scope))return
    resultRun.value=run
    result.value=answer
    selectedRows.value=answer.wireless?.status==='observed'?answer.wireless.rows.map((_,index)=>index):[]
    if(answer.status!=='drain_unconfirmed'){
      rememberTraffic(run,answer)
      running.value=undefined
    }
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
      rememberTraffic(run,result.value)
    }else if(status!=='requested'){
      stopping.value=false
      error.value=status==='not_owned'?'停止尚未被本次诊断确认。':'进程退出尚未确认，请重试。'
    }
  }catch(cause){if(running.value===run){stopping.value=false;error.value=String(cause)}}
}
function invalidate(){
  const run=running.value
  if(run&&sameScope(run.scope))void stopLocalHostDiagnostic(run.scope,run.kind,run.token).catch(()=>undefined)
  running.value=undefined;result.value=undefined;resultRun.value=undefined;copyStatus.value='';selectedRows.value=[];exportStatus.value='';error.value='';stopping.value=false;authorized.value=false;exportBusy.value=false;trafficResults.value=[];trafficSequence=0
}
const unsubscribe=onPlatformRuntimeStatusChanged(status=>{if(status.state!=='ready'||(running.value&&!sameScope(running.value.scope))||(resultRun.value&&!sameScope(resultRun.value.scope))||trafficResults.value.some(entry=>!sameScope(entry.run.scope)))invalidate()})
async function copyResult(){
  const run=resultRun.value, value=result.value
  if(!run||!value||!sameScope(run.scope))return
  copyStatus.value=''
  const text=[`诊断类型：${run.kind}`,...(run.count!==undefined?[`计划请求次数：${run.count}`]:[]),`目标：${(run.kind==='interfaces'||run.kind==='wireless_scan')?'本机':run.target}`,`状态：${statusNames[value.status]}`,`退出码：${value.returncode??'未确认'}`,`输出截断：${value.output_truncated?'是（非完整）':'否'}`,'',value.output].join('\n')
  try{
    const answer=await getPlatformAdapter().writeClipboardText(text)
    if(resultRun.value===run&&result.value===value&&sameScope(run.scope))copyStatus.value=answer.success?'已复制诊断结果':'复制失败'
  }catch{
    if(resultRun.value===run&&result.value===value&&sameScope(run.scope))copyStatus.value='复制失败'
  }
}
function selectAllWireless(){
  if(!exportBusy.value&&result.value?.wireless?.status==='observed')selectedRows.value=result.value.wireless.rows.map((_,index)=>index)
}
function toggleWirelessRow(index:number){
  if(exportBusy.value)return
  selectedRows.value=selectedRows.value.includes(index)?selectedRows.value.filter(value=>value!==index):[...selectedRows.value,index].sort((a,b)=>a-b)
}
async function exportWireless(format:'csv'|'xlsx'){
  const run=resultRun.value,value=result.value,wireless=value?.wireless
  if(!run||!value||wireless?.status!=='observed'||!wireless.scan_ref||!selectedRows.value.length||exportBusy.value||!sameScope(run.scope))return
  exportBusy.value=true;exportStatus.value=''
  const rows=selectedRows.value.join(',')
  try{
    const answer=await downloadBackendResource({apiPath:'/api/v2/integer/local-diagnostic/wireless-export',
      query:{site_id:run.scope.siteId,requested_launch_id:run.scope.launchId,scan_ref:wireless.scan_ref,rows,format},
      suggestedName:`NetConsole-V2-本机无线观测.${format}`,filters:[{name:format==='csv'?'CSV 文件':'Excel 工作簿',extensions:[format]}]})
    if(resultRun.value!==run||result.value!==value||!sameScope(run.scope))return
    exportStatus.value=answer.status==='saved'?'已保存选定无线观测':answer.status==='cancelled'?'已取消保存':'导出失败，未确认保存'
  }catch{
    if(resultRun.value===run&&result.value===value&&sameScope(run.scope))exportStatus.value='导出失败，未确认保存'
  }finally{
    if(resultRun.value===run&&result.value===value&&sameScope(run.scope))exportBusy.value=false
  }
}
onBeforeUnmount(()=>{unsubscribe();invalidate()})
</script>
<template>
  <el-card shadow="never">
    <template #header><h2 v-if="trafficOnly">流量测试 · iPerf TCP 客户端</h2><h2 v-else-if="wirelessOnly">无线扫描 · 本机当前观测</h2><h2 v-else>网络诊断 · 单个/有限连续 Ping / DNS 查询 / Traceroute / 本机网卡</h2></template>
    <p v-if="trafficOnly">当前已接管本机 iPerf TCP 客户端，单流上传 3 秒、目标速率 1 Mbps；仅向明确授权的 IPv4 服务端发起测试。服务端启动、高频 Ping、UDP、历史流量任务尚未接管。</p>
    <p v-else-if="wirelessOnly">仅在点击后使用本机 Windows 无线网络工具读取当前可见 BSSID；不连接或配置无线网络。显示系统实际返回的字段，不推断轨旁 AP 归属。项目、历史、自动刷新、AP 身份关联尚未接管。</p>
    <p v-else>仅在开始后使用 Windows 标准系统工具处理单个明确目标。DNS 为主机名，单个 Ping 与 Traceroute 为单个 IP。单个 Ping 发送一次请求；有限连续 Ping 对同一目标发送 2–10 次（每次等待上限 1 秒），不启动采集任务、不生成历史记录。本机网卡仅读取本机当前配置，不修改网卡或连接设备。诊断命令最长 25 秒，不执行扫描。只检测有权限的目标。</p>
    <div class="host-controls">
      <label v-if="!trafficOnly&&!wirelessOnly">类型 <select v-model="kind" :disabled="Boolean(running)" @change="target=kind==='dns'?'localhost':'127.0.0.1'"><option value="dns">DNS 查询</option><option value="single_ping">单个 Ping</option><option value="repeat_ping">有限连续 Ping</option><option value="interfaces">本机网卡</option><option value="traceroute">Traceroute</option></select></label>
      <label v-if="kind!=='interfaces'&&!wirelessOnly">目标 <el-input v-model="target" :disabled="Boolean(running)"/></label>
      <label v-if="kind==='repeat_ping'">请求次数 <input aria-label="请求次数" type="number" v-model.number="pingCount" min="2" max="10" :disabled="Boolean(running)" /></label>
      <label v-if="trafficOnly">端口 <input type="number" min="1" max="65535" v-model.number="port" :disabled="Boolean(running)" /></label>
      <label v-if="trafficOnly"><input type="checkbox" v-model="authorized" :disabled="Boolean(running)" />我确认目标及流量测试已获授权</label>
      <el-button type="primary" :disabled="Boolean(running)||exportBusy||(trafficOnly&&!authorized)" data-testid="native-host-start" @click="start">{{trafficOnly?'开始 iPerf Client':wirelessOnly?'扫描本机无线网络':'开始诊断'}}</el-button>
      <el-button v-if="running" :disabled="stopping" data-testid="native-host-stop" @click="stop">{{stopping?'等待原进程退出':result?.status==='drain_unconfirmed'?'重试确认退出':'停止'}}</el-button>
    </div>
    <div v-if="trafficOnly">
      <p>仅保留本工作区最近 8 次已确认终态的独立运行；关闭工作区、切换局点或重启后清除，不属于持久历史。</p>
      <p v-if="running" role="status">当前运行：{{running.target}}，尚未确认退出；停止仅针对当前运行。</p>
      <div v-for="entry in trafficResults" :key="entry.sequence">
        <el-button data-testid="native-traffic-result" :disabled="Boolean(running)" @click="selectTraffic(entry)">
          第 {{entry.sequence}} 次 · {{entry.run.target}} · {{statusNames[entry.result.status]}}
        </el-button>
        <span v-if="resultRun===entry.run">当前查看</span>
      </div>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false"/>
    <template v-if="result">
      <p v-if="resultRun?.count!==undefined">目标 {{resultRun.target}} · 计划请求 {{resultRun.count}} 次；实际成功、失败及中止数量以系统原始输出为准。</p>
      <p>{{statusNames[result.status]}}<span v-if="result.returncode!==null">（退出码 {{result.returncode}}）</span>。{{trafficOnly?'请依据实际输出判断带宽测试结果。':wirelessOnly?'请依据实际输出判断扫描结果。':'请依据实际输出判断解析或路径结果。'}}</p>
      <el-button data-testid="native-host-copy" @click="copyResult">复制诊断结果</el-button><span role="status">{{copyStatus}}</span>
      <template v-if="wirelessOnly&&result.wireless">
        <p v-if="result.wireless.status==='observed'">已解析 {{result.wireless.rows.length}} 条 BSSID 观测（不代表全部无线网络）。本机读取完成：{{result.wireless.observed_at_utc}}</p>
        <div v-if="result.wireless.status==='observed'&&result.wireless.scan_ref">
          <el-button :disabled="exportBusy" @click="selectAllWireless">全选</el-button>
          <el-button :disabled="exportBusy" @click="selectedRows=[]">清空选择</el-button>
          已选择 {{selectedRows.length}} 项
          <el-button data-testid="native-wireless-export-csv" :disabled="exportBusy||!selectedRows.length" @click="exportWireless('csv')">导出选定 CSV</el-button>
          <el-button data-testid="native-wireless-export-xlsx" :disabled="exportBusy||!selectedRows.length" @click="exportWireless('xlsx')">导出选定 Excel</el-button>
          <p role="status">{{exportStatus}}</p>
        </div>
        <p v-else-if="result.wireless.status==='truncated'">结果达到输出上限，显示不完整。</p>
        <p v-else-if="result.wireless.status==='not_parsed'">未解析出可核证 BSSID；不代表附近没有无线网络。</p>
        <p v-else>无线扫描未完成，无法提供可核证观测。</p>
        <el-table v-if="result.wireless.rows.length" :data="result.wireless.rows" max-height="420">
          <el-table-column v-if="result.wireless.status==='observed'" label="选择" width="65">
            <template #default="{ $index }"><input type="checkbox" :aria-label="'选择观测 '+($index+1)" :checked="selectedRows.includes($index)" :disabled="exportBusy" @change="toggleWirelessRow($index)" /></template>
          </el-table-column>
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
