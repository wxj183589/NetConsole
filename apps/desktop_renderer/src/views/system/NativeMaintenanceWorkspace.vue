<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getPlatformAdapter,getRuntimeConfig,getPlatformRuntimeStatus,onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { readRuntimeRequests,type RuntimeRequestEvent } from './v2RuntimeDiagnostics'
import type { AppInfo } from '../../../../desktop_electron/src/shared/bridge'
const route=useRoute(),router=useRouter()
const CommandReferenceView=defineAsyncComponent(()=>import('../command-reference/CommandReferenceView.vue'))
const tab=computed(()=>route.query.tab==='about'?'about':route.query.tab==='command-reference'?'command-reference':'logs')
const rows=ref<RuntimeRequestEvent[]>([]),total=ref<number|null>(null),loading=ref(false),error=ref('')
const keyword=ref(''),level=ref('all')
const copying=ref(false),copyNotice=ref('')
const runtimeReady=ref(getPlatformRuntimeStatus().state==='ready')
let confirmedScope: {siteId:string;launchId:string}|undefined
let generation=0
const appInfo=ref<AppInfo>()
const backendBuild = computed(() => runtimeReady.value && appInfo.value?.backendBuild?.status === 'VERIFIED'
  ? appInfo.value.backendBuild : undefined)
let appInfoRead = 0
const build = computed(() => {
  if (tab.value !== 'about' || !appInfo.value?.isPackaged) return
  const tag = document.querySelector<HTMLMetaElement>('meta[name="nc-renderer-build"]')
  const match = tag?.content.match(/^([\w.-]+)\+([a-f0-9]{40})(-dirty)?$/)
  const time = tag?.dataset.time
  if (!match || !time || !/^\d{4}-\d\d-\d\dT[\d:.+Z-]+$/.test(time) || !Number.isFinite(Date.parse(time))) return
  return { id: match[0], sha: match[2], dirty: !!match[3], time,
    mismatch: match[1].replace(/^v/i,'') !== appInfo.value.version.replace(/^v/i,'') }
})
const scope=()=>getRuntimeConfig().integerPersistentReadOnly
const visibleRows=computed(()=>rows.value.filter(item=>{
  const failed=!item.completed||item.http_status===null||item.http_status>=400
  return (level.value==='all'||(level.value==='error')===failed)&&
    `${item.method} ${item.route_template} ${item.http_status??''}`.toLowerCase().includes(keyword.value.trim().toLowerCase())
}))
const columns:NcTableColumn<RuntimeRequestEvent>[]=[
  {key:'observed_at',label:'时间',valueType:'datetime'},
  {key:'method',label:'方法',valueType:'status'},
  {key:'route_template',label:'接口路径模板',valueType:'description',stretch:'fill'},
  {key:'http_status',label:'HTTP 状态',valueType:'status',displayValue:row=>row.http_status??'未确认'},
  {key:'completed',label:'响应完成',valueType:'status',displayValue:row=>row.completed?'已发送':'未确认'},
  {key:'elapsed_ms',label:'耗时 (ms)',valueType:'number'},
]
let pending:AbortController|undefined
let remove:undefined|(()=>void)
let disposed=false
function invalidate(){
  generation++;confirmedScope=undefined;copying.value=false;copyNotice.value=''
  pending?.abort();pending=undefined
  rows.value=[];total.value=null;loading.value=false;error.value=''
}
async function refresh(){
  invalidate()
  const binding=scope()
  if(!binding||!runtimeReady.value||getPlatformRuntimeStatus().state!=='ready'){error.value='当前 V2 运行绑定不可用。';return}
  const request=pending=new AbortController()
  loading.value=true
  try{
    const result=await readRuntimeRequests(binding,request.signal)
    const current=scope()
    if(disposed||pending!==request||current?.siteId!==binding.siteId||current.launchId!==binding.launchId)return
    confirmedScope={siteId:binding.siteId,launchId:binding.launchId}
    rows.value=result.items;total.value=result.total_observed
  }catch{if(pending===request)error.value='当前运行 API 诊断记录暂不可读，请重试。'}
  finally{if(pending===request){pending=undefined;loading.value=false}}
}
async function copyVisibleDiagnostics(){
  const binding=scope()
  if(disposed||loading.value||copying.value||!runtimeReady.value||getPlatformRuntimeStatus().state!=='ready'||
    !binding||!confirmedScope||binding.siteId!==confirmedScope.siteId||binding.launchId!==confirmedScope.launchId||
    total.value===null||visibleRows.value.length===0)return
  const currentGeneration=generation
  copying.value=true;copyNotice.value=''
  // Copy only exact fields the native journal explicitly exposes. In
  // particular, do not include runtime identifiers, free-text user filter
  // keywords or additional keys supplied by the response.
  const items=visibleRows.value.map(item=>({
    sequence:item.sequence,observed_at:item.observed_at,method:item.method,route_template:item.route_template,
    http_status:item.http_status,completed:item.completed,elapsed_ms:item.elapsed_ms,
  }))
  const report=JSON.stringify({kind:'netconsole-v2-runtime-request-diagnostics',schema:1,
    retention:'CURRENT_LAUNCH_BOUNDED',capacity:200,total_observed:total.value,
    retained_count:rows.value.length,selection:'CURRENT_VISIBLE_FILTERED_METADATA',selected_count:items.length,items,
    note:'仅当前运行的筛选请求元数据，不是完整应用日志或业务验收记录。未包含实际请求路径、内容、凭据、局点或运行编号。'},null,2)
  try{
    const result=await getPlatformAdapter().writeClipboardText(report)
    if(!disposed&&generation===currentGeneration)
      copyNotice.value=result.success?`已复制点击时筛选的 ${items.length} 条诊断，可粘贴保存。未上传任何数据。`:'复制诊断未确认，请重试。'
  }catch{
    if(!disposed&&generation===currentGeneration)copyNotice.value='复制诊断未确认，请重试。'
  }finally{
    if(!disposed&&generation===currentGeneration)copying.value=false
  }
}
function selectTab(name:unknown){
  if(name==='logs'||name==='about'||name==='command-reference')void router.replace({name:'logs',query:{tab:name}})
}
async function refreshAppInfo() {
  const read = ++appInfoRead
  appInfo.value = undefined
  try {
    const info = await getPlatformAdapter().getAppInfo()
    if (!disposed && read === appInfoRead && tab.value === 'about' && info.version) appInfo.value = info
  } catch {
    // Leave the identity unverified when the desktop bridge is unavailable.
  }
}
watch(tab,value=>{
  invalidate()
  if(value==='logs')void refresh()
  if(value==='about')void refreshAppInfo()
})
watch([activeSiteContext,siteContextState],()=>invalidate())
onMounted(()=>{
  remove=onPlatformRuntimeStatusChanged(status=>{
    runtimeReady.value=status.state==='ready'
    invalidate()
    if(tab.value==='about')void refreshAppInfo()
  })
  if(tab.value==='logs')void refresh()
  if(tab.value==='about')void refreshAppInfo()
})
onBeforeUnmount(()=>{disposed=true;invalidate();remove?.()})
</script>
<template>
  <section class="maintenance-page">
    <header class="page-heading"><h1>应用运行日志与关于</h1>
      <el-button v-if="tab==='logs'" :loading="loading" :disabled="!runtimeReady" @click="refresh">刷新日志</el-button>
    </header>
    <el-tabs :model-value="tab" type="border-card" class="maintenance-tabs" @tab-change="selectTab">
      <el-tab-pane label="当前运行诊断" name="logs">
        <p class="hint">仅保留当前正式 V2 后端最近 200 条已认证 API 请求元数据，关闭或切换局点后不保留。不是完整应用日志、设备原始日志或任务验收记录；不读取请求内容、地址、凭据或业务数据库。</p>
        <div class="log-tools"><el-input v-model="keyword" clearable placeholder="搜索接口模板或方法" />
          <el-select v-model="level" aria-label="响应筛选"><el-option label="全部" value="all"/><el-option label="正常响应" value="ok"/><el-option label="错误或未确认响应" value="error"/></el-select>
          <span v-if="total!==null">当前记录 {{rows.length}} / 本次运行累计 {{total}} 条；筛选 {{visibleRows.length}} 条</span>
          <el-button data-testid="copy-runtime-diagnostics" :disabled="!runtimeReady||loading||copying||visibleRows.length===0" :loading="copying" @click="copyVisibleDiagnostics">复制当前筛选诊断</el-button>
        </div>
        <el-alert v-if="error" :title="error" type="error" :closable="false"/>
        <p v-if="copyNotice" role="status">{{copyNotice}}</p>
        <div class="log-table-host">
          <NcDataTable v-loading="loading" :data="visibleRows" :columns="columns" table-id="system-v2-runtime-diagnostics" route-key="/logs" height="100%" empty-text="当前没有可显示的 API 诊断记录"/>
        </div>
      </el-tab-pane>
      <el-tab-pane label="命令说明" name="command-reference" lazy>
        <CommandReferenceView v-if="tab==='command-reference'" embedded bundled-only/>
      </el-tab-pane>
      <el-tab-pane label="关于" name="about">
        <div class="about"><h2>NetConsole V2</h2><p v-if="appInfo">当前实际应用版本：{{appInfo.version}}</p><p v-else>当前版本信息未取得</p>
          <p v-if="appInfo">运行平台：{{appInfo.platform}} · {{appInfo.isPackaged?'正式随包运行':'开发运行'}}</p>
          <p>当前局点：{{activeSiteContext?.displayName||'未取得'}}</p>
          <template v-if="build">
            <p v-if="build.mismatch" role="alert">应用与 Renderer 版本不一致</p>
            <p>源码 SHA {{ build.sha }}</p><p>Renderer Build ID {{ build.id }}</p>
            <p>构建时间 {{ build.time }} · 工作树 {{ build.dirty ? '有修改' : '干净' }}</p>
          </template>
          <p v-else>未核验随包 Renderer 构建身份</p>
          <p data-testid="backend-build-status">Backend Build ID {{ backendBuild?.buildId ?? '未核验（UNKNOWN）' }}</p>
          <p v-if="backendBuild" data-testid="backend-build-details">后端版本 {{ backendBuild.version }} · commit {{ backendBuild.commit }}</p>
          <router-link :to="{name:'runtime-self-check'}">正式包环境自检</router-link>
          <p class="hint">此处仅显示实际运行信息，不表示 RC1 已验收，不提供旧版日志清理、旧版任务日志或远程诊断。</p>
        </div>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>
<style scoped>
.maintenance-page{height:100%;min-height:0;padding:14px;display:flex;flex-direction:column;gap:12px}
.page-heading,.log-tools{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.page-heading{justify-content:space-between}.log-tools .el-input{max-width:320px}.log-tools .el-select{width:180px}
.maintenance-tabs{flex:1;min-height:0;display:flex;flex-direction:column}
.maintenance-tabs :deep(.el-tabs__content),.maintenance-tabs :deep(.el-tab-pane){flex:1;min-height:0;display:flex;flex-direction:column;gap:12px}
.log-table-host{min-height:260px;flex:1}.hint{color:var(--nc-text-secondary)}.about{padding:14px}
</style>
