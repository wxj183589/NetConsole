<script setup lang="ts">
import { inject, onBeforeUnmount, onMounted, ref, computed, watch } from 'vue'
import { routeLocationKey } from 'vue-router'
import TerminalPane from './TerminalPane.vue'
import NativeSftpPanel from './NativeSftpPanel.vue'
import { currentNativeConsoleScope as scope } from '../../composables/useNativeDeviceConsole'
import { activeSiteContext,siteContextState } from '../../stores/siteContext'
import { getRuntimeConfig } from '../../platform/runtime'
import { validIntegerId } from '../../api/v2IntegerCatalog'
import { listIntegerInventory, getIntegerInventoryDetail, type InventoryDevice, type InventoryDetail } from '../../api/v2DeviceInventory'
import { openNativeTerminal, closeNativeTerminal, releaseNativeSftp, type NativeTerminalScope, type NativeTerminalViewSession } from '../../api/v2NativeTerminal'
import type { V2NativeTerminalDrain } from '../../../../desktop_electron/src/shared/bridge'

const props=withDefaults(defineProps<{workspaceVisible?:boolean;fileManager?:boolean}>(),{workspaceVisible:true,fileManager:false})
const route = inject(routeLocationKey, undefined)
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
const error=ref(''),targetError=ref('')
const tabs=ref<Array<{id:string;scope:NativeTerminalScope;session:NativeTerminalViewSession;closing:boolean;disconnected:boolean}>>([])
type PendingTerminal = { scope: NativeTerminalScope; drain: V2NativeTerminalDrain; deviceName: string; closing: boolean }
const pendingTerminals = ref<PendingTerminal[]>([])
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
async function selectDevice(deviceId: string, preferredAddress?: string, preferredRole?: 'PRIMARY' | 'BACKUP') {
  const current=scope()
  if (!current) return
  detailRequest?.abort()
  const call=detailRequest=new AbortController()
  const isCurrent = () => !disposed && !call.signal.aborted && detailRequest === call && same(current)
  const verify = (detail: InventoryDetail) => {
    if (String(detail.site_id) !== current.siteId || detail.launch_id !== current.launchId
      || String(detail.device.device_id) !== deviceId || detail.device.retired) throw new Error('设备范围已变化')
  }
  selected.value=undefined;selectedAddress.value='';error.value='';targetError.value=''
  try {
    let detail = await getIntegerInventoryDetail(current.siteId, deviceId, { signal: call.signal })
    if (!isCurrent()) return
    verify(detail)
    const cursor = String(detail.addresses.next_cursor)
    if (preferredAddress && detail.addresses.has_more && validIntegerId(cursor) && BigInt(preferredAddress) > BigInt(cursor)) {
      // The exclusive cursor can start directly before the requested address ID.
      const following = await getIntegerInventoryDetail(current.siteId, deviceId, {
        afterAddressId: String(BigInt(preferredAddress) - 1n), signal: call.signal,
      })
      if (!isCurrent()) return
      verify(following)
      const requested = following.addresses.items.find(item => String(item.address_id) === preferredAddress)
      if (requested) detail = { ...detail, addresses: { ...detail.addresses, items: [...detail.addresses.items, requested] } }
    }
    selected.value=detail
    const management = detail.addresses.items.filter(item => item.role === 'PRIMARY' || item.role === 'BACKUP')
    const address = preferredAddress ? management.find(item => String(item.address_id) === preferredAddress && (!preferredRole || item.role === preferredRole))
      : preferredRole ? management.find(item => item.role === preferredRole)
      : management.find(item => item.role === 'PRIMARY') ?? management[0]
    selectedAddress.value = address ? String(address.address_id) : ''
    if (!address) error.value = '所选管理地址不可用，请核对设备资料后选择地址'
  } catch { if (isCurrent()) error.value='管理地址读取失败' }
}
const addresses = computed(() => selected.value?.addresses.items.filter(item => item.role === 'PRIMARY' || item.role === 'BACKUP') ?? [])
type RouteTarget={kind:'target';deviceId:string;address?:string;role?:'PRIMARY'|'BACKUP'}|{kind:'manual'|'invalid'}
const routeTarget = computed<RouteTarget|undefined>(() => {
  if (route?.name !== (props.fileManager?'device-file-manager':'device-console') || !props.workspaceVisible) return
  const current = scope()
  const { site_id, terminal_launch, terminal_device, terminal_address, terminal_role, device_uuid } = route.query
  if([site_id,terminal_launch,terminal_device,terminal_address,terminal_role,device_uuid].every(value=>value===undefined))return {kind:'manual'}
  if (!current || site_id !== current.siteId || terminal_launch !== current.launchId
    || device_uuid!==undefined || typeof terminal_device !== 'string' || !validIntegerId(terminal_device)
    || terminal_address !== undefined && (typeof terminal_address !== 'string' || !validIntegerId(terminal_address))
    || terminal_role!==undefined&&terminal_role!=='PRIMARY'&&terminal_role!=='BACKUP') return {kind:'invalid'}
  const address = typeof terminal_address === 'string' ? terminal_address : undefined
  const role: 'PRIMARY' | 'BACKUP' | undefined = terminal_role === 'PRIMARY' || terminal_role === 'BACKUP' ? terminal_role : undefined
  return {kind:'target', deviceId: terminal_device, address, role }
})
async function connect() {
  const current=scope(), device=selected.value?.device
  if (!current || !device || device.retired || opening.value || (props.fileManager&&tabs.value.some(tab=>!tab.disconnected))
    || !addresses.value.some(item=>String(item.address_id)===selectedAddress.value)) return
  await openSession(current, String(device.device_id), selectedAddress.value, props.fileManager?'SSH':protocol.value, device.name)
}
function terminalAwaitingClose(deviceId: string | number, addressId: string | number) {
  return pendingTerminals.value.some(({scope: pendingScope, drain}) => same(pendingScope)
    && drain.device_id === String(deviceId) && drain.address_id === String(addressId))
}
async function openSession(current: NativeTerminalScope, deviceId: string, addressId: string, protocol: 'SSH' | 'TELNET', deviceName: string) {
  if (terminalAwaitingClose(deviceId, addressId)) return false
  opening.value=true;error.value=''
  try {
    const result=await openNativeTerminal(current,{ deviceId, addressId, protocol })
    if (result.status==='opened') {
      if (disposed || !same(current)) {
        await drainSession(current, String(result.session.session_handle)).catch(()=>undefined);return false
      }
      const id=String(result.session.session_handle)
      tabs.value.push({id,scope:current,session:{...result.session,deviceName},closing:false,disconnected:false})
      activeTab.value=id
      if(props.fileManager)sftpTab.value=id
      return true
    } else if (result.status === 'unconfirmed' && result.drain && !disposed && same(current)) {
      pendingTerminals.value.push({scope:current, drain:result.drain, deviceName, closing:false})
    } else if (result.status!=='cancelled' && same(current)) {
      error.value=result.status==='unconfirmed'?'连接状态未确认，请勿自动重试':'终端连接未成功'
    }
  } catch { if (same(current)) error.value='设备连接未确认' }
  finally { opening.value=false }
  return false
}
async function closePendingTerminal(terminal: PendingTerminal) {
  if (terminal.closing || disposed || !same(terminal.scope)) return
  terminal.closing = true
  error.value = ''
  try {
    const status = await closeNativeTerminal(terminal.scope, terminal.drain.session_handle)
    if (disposed || !same(terminal.scope)) return
    if (status === 'closed') pendingTerminals.value = pendingTerminals.value.filter(item => item !== terminal)
    else error.value = '终端尚未释放，请再次尝试关闭'
  } catch {
    if (!disposed && same(terminal.scope)) error.value = '终端关闭未确认'
  } finally { terminal.closing = false }
}
function sftpBlocksClose(id:string) {return sftpTab.value===id && (sftpBusy.value||sftpClosing.value)}
async function selectSftp(next:string) {
  if(sftpBusy.value||sftpClosing.value||disposed||selectedSession.value?.closing)return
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
async function closeTab(id: string, keepTab = false): Promise<boolean> {
  const tab=tabs.value.find(item=>item.id===id)
  if (tab?.disconnected) {
    if (!keepTab) removeTab(id)
    return true
  }
  if (!tab || tab.closing) return false
  if(sftpBlocksClose(id)){error.value='SFTP 正在处理请求，请等待完成或状态确认后关闭终端';return false}
  tab.closing=true
  try {
    if (!await drainSession(tab.scope, id)) {
      error.value='终端尚未释放，请再次尝试关闭'
      return false
    }
    tab.disconnected = true
    if(sftpTab.value===id){sftpCloseGeneration++;sftpTab.value='';sftpBusy.value=false;sftpClosing.value=false}
    if (!keepTab) removeTab(id)
    return true
  } catch {error.value='终端关闭未确认'; return false}
  finally {tab.closing=false}
}
async function drainSession(current: NativeTerminalScope, id: string) {
  const transportSame=()=>{const binding=getRuntimeConfig().integerPersistentReadOnly;return binding?.siteId===current.siteId&&binding.launchId===current.launchId}
  for (let attempt = 0; attempt <= 10 && transportSame(); attempt++) {
    if (await closeNativeTerminal(current, id) === 'closed') return true
    await new Promise(resolve => setTimeout(resolve, 250))
  }
  return false
}
function removeTab(id: string) {
  tabs.value = tabs.value.filter(item => item.id !== id)
  if (activeTab.value === id) activeTab.value = tabs.value.at(-1)?.id || ''
}
async function reconnect(tab: (typeof tabs.value)[number]) {
  if (opening.value || !same(tab.scope) || !tab.disconnected || (props.fileManager&&tabs.value.some(item=>!item.disconnected))) return
  const { device_id, address_id, protocol, deviceName } = tab.session
  if (await openSession(tab.scope, String(device_id), String(address_id), protocol, deviceName)) removeTab(tab.id)
}
function discard() {
  request?.abort();detailRequest?.abort()
  sftpCloseGeneration++
  const previous=tabs.value
  const pending=pendingTerminals.value
  pendingTerminals.value=[]
  tabs.value=[];activeTab.value='';sftpTab.value='';sftpBusy.value=false;sftpClosing.value=false;selected.value=undefined;selectedAddress.value='';devices.value=[];cursor.value=null
  for (const tab of previous) {
    if (!tab.disconnected) void drainSession(tab.scope, tab.id).catch(() => undefined)
  }
  for (const terminal of pending) {
    if (!terminal.closing && same(terminal.scope)) void drainSession(terminal.scope, terminal.drain.session_handle).catch(() => undefined)
  }
}
watch([()=>activeSiteContext.value?.siteId,()=>activeSiteContext.value?.revision],([site,launch])=>{
  // A transient readiness check does not retire a live native terminal.
  // Only a new actual site/launch replaces its workspace.
  if(site&&launch){discard();void load()}
})
watch(siteContextState,status=>{
  if(status==='ready')void load()
  else{request?.abort();detailRequest?.abort();selected.value=undefined;selectedAddress.value='';available.value=false}
},{flush:'sync'})
watch(routeTarget, target => {
  if (!target) return // inactive workspace keeps existing sessions
  if (target.kind==='target') void selectDevice(target.deviceId, target.address, target.role)
  else {
    detailRequest?.abort();detailRequest=undefined;selected.value=undefined;selectedAddress.value='';error.value=''
    targetError.value=target.kind==='invalid'?'终端入口目标无效或局点已变化，请重新选择设备和管理地址。':''
  }
}, { immediate: true })
onMounted(()=>void load())
onBeforeUnmount(()=>{disposed=true;discard()})
</script>

<template>
  <section class="native-console-workspace" :class="{'file-manager-mode':props.fileManager}" :aria-label="props.fileManager?'NetConsole 文件管理':'NetConsole 控制台'">
    <header class="native-console-toolbar">
      <strong>{{props.fileManager?'文件管理':'控制台'}}</strong>
      <span>{{props.fileManager?'SSH / SFTP':'SSH / Telnet'}}</span>
      <small v-if="props.fileManager">远程文件浏览、上传、下载与维护；本地目录及历史下载尚未接管。</small>
      <span v-if="!available">当前局点未提供原生终端连接</span>
      <span v-else>当前 {{ tabs.length }} 个会话</span>
      <button v-if="selectedSession?.disconnected" :disabled="opening||terminalAwaitingClose(selectedSession.session.device_id, selectedSession.session.address_id)||(props.fileManager&&tabs.some(tab=>!tab.disconnected))" @click="reconnect(selectedSession)">重新连接</button>
      <button v-else-if="selectedSession" :disabled="selectedSession.closing || sftpBlocksClose(selectedSession.id)" @click="closeTab(selectedSession.id, true)">断开连接</button>
      <button v-if="selectedSession?.session.protocol==='SSH' && !selectedSession.disconnected" :disabled="selectedSession.closing||sftpBusy||sftpClosing" @click="selectSftp(sftpTab===activeTab?'':activeTab)">SFTP</button>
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
            @click="selectDevice(String(device.device_id))">
            <strong>{{ device.name }}</strong><small>{{ device.primary_address || device.backup_address || '未登记管理地址' }}</small>
          </button>
          <button v-if="cursor!==null" :disabled="loading" @click="load(true)">更多设备</button>
        </div>
        <div v-if="selected" class="native-console-connect">
          <strong>{{ selected.device.name }}</strong>
          <label>管理地址<select v-model="selectedAddress"><option v-for="address in addresses" :key="String(address.address_id)" :value="String(address.address_id)">{{ address.role==='PRIMARY'?'主用':'备用' }} · {{address.address}}</option></select></label>
          <label v-if="!props.fileManager">协议<select v-model="protocol"><option>SSH</option><option value="TELNET">Telnet</option></select></label>
          <button type="button" :disabled="!selectedAddress||opening||terminalAwaitingClose(selected.device.device_id, selectedAddress)||(props.fileManager&&tabs.some(tab=>!tab.disconnected))" @click="connect">{{opening?'正在连接…':props.fileManager?'连接远程文件管理':'连接控制台'}}</button>
        </div>
        <div v-if="pendingTerminals.length||targetError||error">
          <ul v-if="pendingTerminals.length" class="native-console-pending" aria-label="关闭未确认的终端">
            <li v-for="terminal in pendingTerminals" :key="terminal.drain.session_handle">
              <span>{{terminal.deviceName}} · {{terminal.drain.address}} · {{terminal.drain.protocol}}</span>
              <button type="button" :disabled="terminal.closing||!same(terminal.scope)" @click="closePendingTerminal(terminal)">{{terminal.closing?'正在关闭…':'重试关闭'}}</button>
            </li>
          </ul>
          <p v-if="targetError||error" role="alert">{{targetError||error}}</p>
        </div>
      </aside>
      <div class="native-console-main">
        <div class="terminal-tabs">
          <div v-for="tab in tabs" :key="tab.id" class="terminal-tab" :class="{active:activeTab===tab.id}">
            <button class="terminal-tab__select" @click="activeTab=tab.id">{{tab.session.deviceName}} · {{tab.session.protocol}}</button>
            <button class="terminal-tab__close" aria-label="关闭终端" :disabled="tab.closing||sftpBlocksClose(tab.id)" @click="closeTab(tab.id)">×</button>
          </div>
        </div>
        <div v-if="!tabs.length" class="terminal-empty-state"><strong>{{props.fileManager?'选择设备连接远程文件管理':'选择设备连接控制台'}}</strong><span>使用当前局点管理地址；连接凭据不保存。</span></div>
        <div v-for="tab in tabs" v-show="activeTab===tab.id" :key="tab.id" class="terminal-grid__pane" :class="{'with-sftp':sftpTab===tab.id}">
          <div class="terminal-pane__header">{{tab.session.deviceName}} · {{tab.session.address}} · {{tab.session.protocol}}</div>
          <div v-if="tab.disconnected" class="terminal-empty-state">终端已断开</div>
          <TerminalPane v-else :session="tab.session" :native-scope="tab.scope" :active="activeTab===tab.id" :closing="tab.closing" :workspace-visible="props.workspaceVisible" @notice="error=$event"/>
          <NativeSftpPanel v-if="sftpTab===tab.id && tab.session.protocol==='SSH'" :scope="tab.scope" :session="tab.session" :closing="sftpClosing||tab.closing" @busy="sftpBusy=$event" @close="selectSftp('')"/>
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
.native-console-pending {list-style:none; max-height:10rem; overflow:auto; margin:0; padding:0;}
.native-console-pending li {display:grid; gap:4px; padding:8px 0; border-top:1px solid var(--nc-border);}
.native-console-pending button {justify-self:start;}
.native-console-main {display:grid; grid-template-rows:auto minmax(0,1fr); min-height:0; overflow:hidden;}
.terminal-tabs {display:flex; overflow:auto; min-height:35px; background:var(--nc-bg-code-header);}
.terminal-tab {display:flex; align-items:center; gap:7px; height:35px; padding:0 10px; border-right:1px solid var(--nc-border-code); color:var(--nc-text-code-success); white-space:nowrap;}
.terminal-tab.active {color:var(--nc-text-code); background:color-mix(in srgb,var(--nc-primary) 18%,var(--nc-bg-code-header)); box-shadow:inset 0 -3px 0 var(--nc-primary);}
.terminal-tab__select,.terminal-tab__close {color:inherit; border:0; background:transparent; cursor:pointer;}
.terminal-grid__pane {display:grid; grid-template-rows:28px minmax(0,1fr); min-width:0; min-height:0; overflow:hidden;}
.terminal-grid__pane.with-sftp {grid-template-columns:minmax(0,1fr) minmax(0,430px);}
.file-manager-mode .terminal-grid__pane.with-sftp {grid-template-columns:minmax(200px,1fr) minmax(0,2fr);}
.terminal-grid__pane.with-sftp .terminal-pane__header{grid-column:1/3}.terminal-grid__pane.with-sftp :deep(.sftp-panel){border-left:1px solid var(--nc-border);}
.terminal-pane__header {display:flex; align-items:center; padding:0 10px; color:var(--nc-text-code-muted); background:var(--nc-bg-code-header);}
.terminal-empty-state {display:grid; place-content:center; justify-items:center; gap:10px; color:var(--nc-text-code-muted); background:var(--nc-bg-code);}
</style>
