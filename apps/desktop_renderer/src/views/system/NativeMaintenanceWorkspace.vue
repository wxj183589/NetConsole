<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import NcDataTable from '../../components/table/NcDataTable.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'
import { activeSiteContext, siteContextState } from '../../stores/siteContext'
import { getPlatformAdapter,getRuntimeConfig,onPlatformRuntimeStatusChanged } from '../../platform/runtime'
import { readRuntimeRequests,type RuntimeRequestEvent } from './v2RuntimeDiagnostics'
const route=useRoute(),router=useRouter()
const tab=computed(()=>route.query.tab==='about'?'about':'logs')
const rows=ref<RuntimeRequestEvent[]>([]),total=ref<number|null>(null),loading=ref(false),error=ref('')
const keyword=ref(''),level=ref('all')
const appInfo=ref<{version:string;platform:string;isPackaged:boolean}>()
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
  pending?.abort();pending=undefined
  rows.value=[];total.value=null;loading.value=false;error.value=''
}
async function refresh(){
  invalidate()
  const binding=scope()
  if(!binding){error.value='当前 V2 运行绑定不可用。';return}
  const request=pending=new AbortController()
  loading.value=true
  try{
    const result=await readRuntimeRequests(binding,request.signal)
    const current=scope()
    if(disposed||pending!==request||current?.siteId!==binding.siteId||current.launchId!==binding.launchId)return
    rows.value=result.items;total.value=result.total_observed
  }catch{if(pending===request)error.value='当前运行 API 诊断记录暂不可读，请重试。'}
  finally{if(pending===request){pending=undefined;loading.value=false}}
}
function selectTab(name:unknown){
  if(name==='logs'||name==='about')void router.replace({name:'logs',query:{tab:name}})
}
watch(tab,value=>{invalidate();if(value==='logs')void refresh()})
watch([activeSiteContext,siteContextState],()=>invalidate())
onMounted(()=>{
  remove=onPlatformRuntimeStatusChanged(()=>invalidate())
  if(tab.value==='logs')void refresh()
  void getPlatformAdapter().getAppInfo().then(info=>{if(!disposed&&info.version)appInfo.value=info}).catch(()=>undefined)
})
onBeforeUnmount(()=>{disposed=true;invalidate();remove?.()})
</script>
<template>
  <section class="maintenance-page">
    <header class="page-heading"><h1>应用运行日志与关于</h1>
      <el-button v-if="tab==='logs'" :loading="loading" @click="refresh">刷新日志</el-button>
    </header>
    <el-tabs :model-value="tab" type="border-card" class="maintenance-tabs" @tab-change="selectTab">
      <el-tab-pane label="当前运行诊断" name="logs">
        <p class="hint">仅保留当前正式 V2 后端最近 200 条已认证 API 请求元数据，关闭或切换局点后不保留。不是完整应用日志、设备原始日志或任务验收记录；不读取请求内容、地址、凭据或业务数据库。</p>
        <div class="log-tools"><el-input v-model="keyword" clearable placeholder="搜索接口模板或方法" />
          <el-select v-model="level" aria-label="响应筛选"><el-option label="全部" value="all"/><el-option label="正常响应" value="ok"/><el-option label="错误或未确认响应" value="error"/></el-select>
          <span v-if="total!==null">当前记录 {{rows.length}} / 本次运行累计 {{total}} 条；筛选 {{visibleRows.length}} 条</span>
        </div>
        <el-alert v-if="error" :title="error" type="error" :closable="false"/>
        <div class="log-table-host">
          <NcDataTable v-loading="loading" :data="visibleRows" :columns="columns" table-id="system-v2-runtime-diagnostics" route-key="/logs" height="100%" empty-text="当前没有可显示的 API 诊断记录"/>
        </div>
      </el-tab-pane>
      <el-tab-pane label="关于" name="about">
        <div class="about"><h2>NetConsole V2</h2><p v-if="appInfo">当前实际应用版本：{{appInfo.version}}</p><p v-else>当前版本信息未取得</p>
          <p v-if="appInfo">运行平台：{{appInfo.platform}} · {{appInfo.isPackaged?'正式随包运行':'开发运行'}}</p>
          <p>当前局点：{{activeSiteContext?.displayName||'未取得'}}</p>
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
