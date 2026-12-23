<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, computed, watch } from 'vue'
import TerminalPane from './TerminalPane.vue'
import NativeSftpPanel from './NativeSftpPanel.vue'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext } from '../../stores/siteContext'
import { listIntegerInventory, getIntegerInventoryDetail, type InventoryDevice, type InventoryDetail } from '../../api/v2DeviceInventory'
import { openNativeTerminal, closeNativeTerminal, releaseNativeSftp, type NativeTerminalScope, type NativeTerminalViewSession } from '../../api/v2NativeTerminal'

const props=withDefaults(defineProps<{workspaceVisible?:boolean}>(),{workspaceVisible:true})
const runtime=()=>getRuntimeConfig()
const scope = ():NativeTerminalScope|undefined => {
  const cfg=runtime(), value=cfg.integerPersistentReadOnly
  if (cfg.v2RuntimeTerminal!==true || !value || activeSiteContext.value?.siteId!==value.siteId) return
  return {siteId:value.siteId,launchId:value.launchId}
}
const same=(value:NativeTerminalScope) => scope()?.siteId===value.siteId && scope()?.launchId===value.launchId
const available=ref(false)
const devices=ref<InventoryDevice[]>([])
const selected=ref<InventoryDetail>()
const selectedAddress=ref('')
const protocol=ref<'SSH'|'TELNET'>('SSH')
const search=ref('')
const cursor=ref<string|number|null>(null)
const loading=ref(false)
const opening=ref(false)
const error=ref('')
const tabs=ref<Array<{id:string;scope:NativeTerminalScope;session:NativeTerminalViewSession;closing:boolean}>>([])
const activeTab=ref('')
const sftpTab=ref('')
const sftpBusy=ref(false),sftpClosing=ref(false)
let sftpCloseGeneration=0
const selectedSession=computed(()=>tabs.value.find(tab=>tab.id===activeTab.value))
let request:AbortController|undefined
let detailRequest:AbortController|undefined
let disposed=false

async function load(append=false) {
  const current=scope()
  available.value=!!current
  if (!current) return
  request?.abort()
  const call=request=new AbortController()
  loading.value=true;error.value=''
  try {
    const page=await listIntegerInventory(current.siteId,{search:search.value.trim(),organization:'',kind:''},{
      limit:100, ...(append && cursor.value!==null?{afterId:cursor.value}:{}),signal:call.signal,
    })
    if (disposed || call.signal.aborted || request!==call || !same(current)) return
    if (String(page.site_id)!==current.siteId || page.launch_id!==current.launchId) throw new Error('设备列表范围已变化')
    devices.value=append?[...devices.value,...page.items]:page.items
    cursor.value=page.has_more?page.next_cursor:null
  } catch { if (!call.signal.aborted && same(current)) error.value='设备列表读取失败' }
  finally { if (request===call) loading.value=false }
}
async function selectDevice(device:InventoryDevice) {
  const current=scope()
  if (!current || device.retired) return
  detailRequest?.abort()
  const call=detailRequest=new AbortController()
  selected.value=undefined;selectedAddress.value='';error.value=''
  try {
    const detail=await getIntegerInventoryDetail(current.siteId,String(device.device_id),{signal:call.signal})
    if (disposed || call.signal.aborted || detailRequest!==call || !same(current)) return
    if (String(detail.site_id)!==current.siteId || detail.launch_id!==current.launchId
      ||String(detail.device.device_id)!==String(device.device_id)||detail.device.retired) throw new Error('设备范围已变化')
    selected.value=detail
    const first=detail.addresses.items.find(item=>item.role==='PRIMARY') || detail.addresses.items[0]
    selectedAddress.value=first?String(first.address_id):''
  } catch { if (!call.signal.aborted && same(current)) error.value='管理地址读取失败' }
}
const addresses=computed(()=>selected.value?.addresses.items||[])
async function connect() {
  const current=scope(), device=selected.value?.device
  if (!current || !device || device.retired || opening.value
    || !addresses.value.some(item=>String(item.address_id)===selectedAddress.value)) return
  const pair={deviceId:String(device.device_id),addressId:selectedAddress.value,protocol:protocol.value}
  opening.value=true;error.value=''
  try {
    const result=await openNativeTerminal(current,pair)
    if (result.status==='opened') {
      if (disposed || !same(current)) {
        await closeNativeTerminal(current,result.session.session_handle).catch(()=>undefined);return
      }
      const id=String(result.session.session_handle)
      tabs.value.push({id,scope:current,session:{...result.session,deviceName:device.name},closing:false})
      activeTab.value=id
    } else if (result.status!=='cancelled' && same(current)) {
      error.value=result.status==='unconfirmed'?'连接状态未确认，请勿自动重试':'终端连接未成功'
    }
  } catch { if (same(current)) error.value='设备连接未确认' }
  finally { opening.value=false }
}
async function selectSftp(next:string) {
  if(sftpBusy.value||sftpClosing.value||disposed)return
  const previous=sftpTab.value
  if(previous===next)return
  if(!previous){sftpTab.value=next;return}
  const tab=tabs.value.find(value=>value.id===previous)
  if(!tab||!same(tab.scope))return
  const closing=++sftpCloseGeneration
  sftpClosing.value=true
  try{
    const result=await releaseNativeSftp(tab.scope,tab.id)
    if(disposed||closing!==sftpCloseGeneration||sftpTab.value!==previous||!same(tab.scope))return
    if(result!=='closed'){error.value=result==='busy'?'SFTP 正在处理请求，请稍后关闭':'SFTP 通道释放未确认，请再次尝试关闭';return}
    error.value=''
    sftpTab.value=next&&activeTab.value===next?next:''
    sftpBusy.value=false
  }catch{if(closing===sftpCloseGeneration&&sftpTab.value===previous&&same(tab.scope))error.value='SFTP 通道释放未确认，请再次尝试关闭'}
  finally{if(closing===sftpCloseGeneration)sftpClosing.value=false}
}
async function closeTab(id:string) {
  const tab=tabs.value.find(item=>item.id===id)
  if (!tab || tab.closing) return
  tab.closing=true
  try {
    let result=await closeNativeTerminal(tab.scope,id)
    for(let attempt=0;result==='drain_pending' && attempt<10;attempt++){
      await new Promise(resolve=>setTimeout(resolve,250))
      if (!same(tab.scope)) return
      result=await closeNativeTerminal(tab.scope,id)
    }
    if(result!=='closed') {error.value='终端尚未释放，请再次尝试关闭';return}
    tabs.value=tabs.value.filter(item=>item.id!==id)
    if(sftpTab.value===id){sftpCloseGeneration++;sftpTab.value='';sftpBusy.value=false;sftpClosing.value=false}
    if(activeTab.value===id) activeTab.value=tabs.value.at(-1)?.id||''
  } catch {error.value='终端关闭未确认'}
  finally {tab.closing=false}
}
function discard() {
  request?.abort();detailRequest?.abort()
  sftpCloseGeneration++
  const previous=tabs.value
  tabs.value=[];activeTab.value='';sftpTab.value='';sftpBusy.value=false;sftpClosing.value=false;selected.value=undefined;selectedAddress.value='';devices.value=[];cursor.value=null
  for(const tab of previous) void closeNativeTerminal(tab.scope,tab.id).catch(()=>undefined)
}
watch(()=>activeSiteContext.value?.revision,()=>{discard();void load()})
onMounted(()=>void load())
onBeforeUnmount(()=>{disposed=true;discard()})
</script>

<template>
  <section class="native-console-workspace" aria-label="NetConsole 控制台">
    <header class="native-console-toolbar">
      <strong>控制台</strong>
      <span>SSH / Telnet</span>
      <span v-if="!available">当前局点未提供原生终端连接</span>
      <span v-else>当前 {{ tabs.length }} 个会话</span>
      <button v-if="selectedSession?.session.protocol==='SSH'" :disabled="sftpBusy||sftpClosing" @click="selectSftp(sftpTab===activeTab?'':activeTab)">SFTP</button>
    </header>
    <div class="native-console-body">
      <aside class="native-console-sidebar">
        <form class="native-console-search" @submit.prevent="load()">
          <input v-model="search" aria-label="搜索设备" placeholder="设备名称 / 管理地址">
          <button type="submit" :disabled="loading||!available">搜索</button>
        </form>
        <div class="native-console-devices" aria-label="局点设备">
          <button v-for="device in devices" :key="String(device.device_id)" class="native-console-device"
            :class="{selected:selected?.device.device_id===device.device_id}" :disabled="device.retired"
            @click="selectDevice(device)">
            <strong>{{ device.name }}</strong><small>{{ device.primary_address || device.backup_address || '未登记管理地址' }}</small>
          </button>
          <button v-if="cursor!==null" :disabled="loading" @click="load(true)">更多设备</button>
        </div>
        <div v-if="selected" class="native-console-connect">
          <strong>{{ selected.device.name }}</strong>
          <label>管理地址<select v-model="selectedAddress"><option v-for="address in addresses" :key="String(address.address_id)" :value="String(address.address_id)">{{ address.role==='PRIMARY'?'主用':'备用' }} · {{address.address}}</option></select></label>
          <label>协议<select v-model="protocol"><option>SSH</option><option value="TELNET">Telnet</option></select></label>
          <button type="button" :disabled="!selectedAddress||opening" @click="connect">{{opening?'正在连接…':'连接控制台'}}</button>
        </div>
        <p v-if="error" role="alert">{{error}}</p>
      </aside>
      <div class="native-console-main">
        <div class="terminal-tabs">
          <div v-for="tab in tabs" :key="tab.id" class="terminal-tab" :class="{active:activeTab===tab.id}">
            <button class="terminal-tab__select" @click="activeTab=tab.id">{{tab.session.deviceName}} · {{tab.session.protocol}}</button>
            <button class="terminal-tab__close" aria-label="关闭终端" :disabled="tab.closing" @click="closeTab(tab.id)">×</button>
          </div>
        </div>
        <div v-if="!tabs.length" class="terminal-empty-state"><strong>选择设备连接控制台</strong><span>使用当前局点管理地址；连接凭据不保存。</span></div>
        <div v-for="tab in tabs" v-show="activeTab===tab.id" :key="tab.id" class="terminal-grid__pane" :class="{'with-sftp':sftpTab===tab.id}">
          <div class="terminal-pane__header">{{tab.session.deviceName}} · {{tab.session.address}} · {{tab.session.protocol}}</div>
          <TerminalPane :session="tab.session" :native-scope="tab.scope" :active="activeTab===tab.id" :closing="tab.closing" :workspace-visible="props.workspaceVisible" @notice="error=$event"/>
          <NativeSftpPanel v-if="sftpTab===tab.id && tab.session.protocol==='SSH'" :scope="tab.scope" :session="tab.session" :closing="sftpClosing" @busy="sftpBusy=$event" @close="selectSftp('')"/>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.native-console-workspace {display:grid; height:100%; min-height:0; grid-template-rows:auto minmax(0,1fr); background:var(--nc-bg-code);}
.native-console-toolbar {display:flex; gap:16px; padding:10px 14px; border-bottom:1px solid var(--nc-border); background:var(--nc-bg-surface);}
.native-console-body {display:grid; grid-template-columns:270px minmax(0,1fr); min-height:0;}
.native-console-sidebar {display:grid; grid-template-rows:auto minmax(0,1fr) auto auto; min-height:0; gap:8px; padding:12px; background:var(--nc-bg-surface); border-right:1px solid var(--nc-border);}
.native-console-search {display:flex; gap:4px;} .native-console-search input {min-width:0; width:100%;}
.native-console-devices {overflow:auto;} .native-console-device {display:grid; text-align:left; width:100%; background:transparent; color:inherit; border:0; border-bottom:1px solid var(--nc-border); padding:8px; cursor:pointer;}
.native-console-device.selected {background:color-mix(in srgb,var(--nc-primary) 15%,transparent);}
.native-console-connect {display:grid; gap:8px;} .native-console-connect label {display:grid; gap:4px;}
.native-console-main {display:grid; grid-template-rows:auto minmax(0,1fr); min-height:0; overflow:hidden;}
.terminal-tabs {display:flex; overflow:auto; min-height:35px; background:var(--nc-bg-code-header);}
.terminal-tab {display:flex; align-items:center; gap:7px; height:35px; padding:0 10px; border-right:1px solid var(--nc-border-code); color:var(--nc-text-code-success); white-space:nowrap;}
.terminal-tab.active {color:var(--nc-text-code); background:color-mix(in srgb,var(--nc-primary) 18%,var(--nc-bg-code-header)); box-shadow:inset 0 -3px 0 var(--nc-primary);}
.terminal-tab__select,.terminal-tab__close {color:inherit; border:0; background:transparent; cursor:pointer;}
.terminal-grid__pane {display:grid; grid-template-rows:28px minmax(0,1fr); min-width:0; min-height:0; overflow:hidden;}
.terminal-grid__pane.with-sftp {grid-template-columns:minmax(0,1fr) minmax(0,430px);}
.terminal-grid__pane.with-sftp .terminal-pane__header{grid-column:1/3}.terminal-grid__pane.with-sftp :deep(.sftp-panel){border-left:1px solid var(--nc-border);}
.terminal-pane__header {display:flex; align-items:center; padding:0 10px; color:var(--nc-text-code-muted); background:var(--nc-bg-code-header);}
.terminal-empty-state {display:grid; place-content:center; justify-items:center; gap:10px; color:var(--nc-text-code-muted); background:var(--nc-bg-code);}
</style>
