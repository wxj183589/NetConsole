<script setup lang="ts">
import { computed, h, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Close,
  Connection,
  Delete,
  Download,
  FolderOpened,
  FullScreen,
  Grid,
  Monitor,
  Plus,
  Refresh,
  Search,
  Setting,
  VideoPlay,
} from '@element-plus/icons-vue'

import TerminalPane from './TerminalPane.vue'
import NcContextMenu from '../../components/NcContextMenu.vue'
import TerminalPasteDialog from './TerminalPasteDialog.vue'
import { activeSiteContext } from '../../stores/siteContext'
import TerminalQuickConnectDialog from './TerminalQuickConnectDialog.vue'
import TerminalSettingsDialog from './TerminalSettingsDialog.vue'
import TerminalReplaySearch from './TerminalReplaySearch.vue'
import TerminalSerialConnectDialog from './TerminalSerialConnectDialog.vue'
import TerminalSftpPanel from './TerminalSftpPanel.vue'
import ConsoleCommandBar from './ConsoleCommandBar.vue'
import { useConsoleWorkspace } from './useConsoleWorkspace'
import { isFeatureEnabled } from '../../features'
import { getPlatformAdapter } from '../../platform/runtime'
import { deviceWebUrl } from './terminalContextActions'
import { t } from '../../i18n/runtime'
import { useRoute } from 'vue-router'
import type { TerminalSyncRequest, TerminalSyncTarget } from '../../../../desktop_electron/src/shared/bridge'
const props = withDefaults(defineProps<{ workspaceVisible?: boolean }>(), { workspaceVisible: true })
async function openDeviceWeb(url: string) {
  if (!url) return
  try {
    const result = await getPlatformAdapter().openExternalUrl(url)
    if (result.success) return
  } catch {
    // The desktop bridge can also reject before invoking the system browser.
  }
  ElMessage.error(t('console.web_open_failed', '无法打开设备网页'))
}
const replaySearch = ref<InstanceType<typeof TerminalReplaySearch> | null>(null)
const externalTerminalAvailable = computed(() => getPlatformAdapter().hostType === 'electron' && isFeatureEnabled('capability.devices.desktop_actions'))

const sftpWidth = ref(430)
const sidebarWidth = ref(270)
const sidebarCollapsed = ref(false)
const sftpActivity = ref(0)
const layoutKey = 'netconsole.console.layout'
function saveLayout() {
  const value = { collapsed: sidebarCollapsed.value, sidebarWidth: sidebarWidth.value, sftpWidth: sftpWidth.value }
  if (window.netconsoleDesktop?.setUiPreference) void window.netconsoleDesktop.setUiPreference('console.layout', value).catch(() => undefined)
  else localStorage.setItem(layoutKey, JSON.stringify(value))
}
onMounted(async () => {
  try {
    const value = window.netconsoleDesktop?.getUiPreference ? await window.netconsoleDesktop.getUiPreference('console.layout') : JSON.parse(localStorage.getItem(layoutKey) || 'null')
    if (value && typeof value === 'object') {
      const saved = value as { collapsed: boolean; sidebarWidth: number; sftpWidth: number }
      sidebarCollapsed.value = Boolean(saved.collapsed)
      sidebarWidth.value = Math.max(180, Math.min(500, Number(saved.sidebarWidth) || 270))
      sftpWidth.value = Math.max(280, Math.min(900, Number(saved.sftpWidth) || 430))
    }
  } catch { /* Invalid UI preference does not affect live transports. */ }
})
let stopSftpResize: (() => void) | undefined
let stopSidebarResize: (() => void) | undefined
function resizeSftp(event: PointerEvent) {
  const start = event.clientX
  const width = sftpWidth.value
  stopSftpResize?.()
  const move = (e: PointerEvent) => { sftpWidth.value = Math.max(280, Math.min(window.innerWidth * 0.5, width + e.clientX - start)) }
  const stop = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', stop); stopSftpResize = undefined; saveLayout() }
  stopSftpResize = stop
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', stop, { once: true })
}
function resizeSidebar(event: PointerEvent) {
  stopSidebarResize?.()
  const start = event.clientX, width = sidebarWidth.value
  const move = (e: PointerEvent) => { sidebarWidth.value = Math.max(180, Math.min(500, width + e.clientX - start)) }
  const stop = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', stop); stopSidebarResize = undefined; saveLayout() }
  stopSidebarResize = stop
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', stop, { once: true })
}
onBeforeUnmount(() => { stopSftpResize?.(); stopSidebarResize?.() })

const {
  sessionStateFilter,
  cloneSession,
  renameSession,
  saveConnectionTemplate,
  deleteRecording,
  addTerminalTab,
  devices,
  sessions,
  profiles,
  profileFolders,
  history,
  tabs,
  selectedDeviceUuid,
  selectedDeviceUuids,
  selectedSessionIds,
  activeTabId,
  closingTabIds,
  primaryTabId,
  secondaryTabId,
  navigationMode,
  deviceSearch,
  sessionSearch,
  loadingDevices,
  loadSessions,
  splitOrientation,
  workspace,
  historyVisible,
  historyLoading,
  replayVisible,
  replayLoading,
  replaySession,
  contextDevice,
  contextMenu,
  contextSession,
  contextProfile,
  sessionContextMenu,
  profileContextMenu,
  collapsedProfileGroups,
  settingsVisible,
  serialConnectVisible,
  sftpVisible,
  quickConnectVisible,
  quickConnectLoading,
  editingProfile,
  terminalSettings,
  highlightRules,
  expandedGroups,
  groupedDevices,
  groupedProfiles,
  filteredSessions,
  activeTab,
  visibleTabIds,
  workspaceStyle,
  paneClass,
  setTerminalRef,
  terminalRefs,
  openDevice,
  openSerialTab,
  openDeviceExternalTerminal,
  copyConnectionAddress,
  externalTerminalBusy,
  quickConnect,
  openProfile,
  editProfile,
  saveProfileAction,
  toggleProfileGroup,
  showProfileMenu,
  startProfileDrag,
  dropProfileOnFolder,
  createProfileFolder,
  renameProfileFolder,
  removeProfileFolder,
  removeProfile,
  openSelectedDevices,
  openSession,
  toggleDeviceSelection,
  selectTab,
  closeTab,
  closeOtherTabs,
  closeAllTabs,
  startTabDrag,
  dropTab,
  terminateActiveSession,
  reconnectActiveSession,
  reconnectSession,
  terminateSession,
  updateSession,
  setSplit,
  closeSplit,
  startDividerDrag,
  executeActiveTerminalMenuFunction,
  toggleGroup,
  expandAllGroups,
  collapseAllGroups,
  startManualLog,
  pauseOrResumeManualLog,
  stopManualLog,
  loadDevices,
  applyTerminalPreferences,
  showHistory,
  showReplay,
  exportReplay,
  connectProfileAtAddress,
  importProfiles,
  exportProfiles,
  sessionStatusClass,
  sessionStatusText,
  showDeviceMenu,
  showSessionMenu,
  openDeviceDetail,
  hideContextMenu,
  formatTime,
  recordingText,
  replayText,
  replayTruncated,
} = useConsoleWorkspace()

const terminalTabMenu = ref<{ id: string; x: number; y: number } | null>(null)
const terminalMenuTab = computed(() => tabs.value.find(tab => tab.id === terminalTabMenu.value?.id))

function openTerminalTabMenu(event: MouseEvent | KeyboardEvent, id: string): void {
  const anchor = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const x = event instanceof MouseEvent ? event.clientX : anchor.left
  const y = event instanceof MouseEvent ? event.clientY : anchor.bottom
  terminalTabMenu.value = { id, x, y }
}

function closeTerminalTabMenu(): void {
  terminalTabMenu.value = null
}

const syncSelection = ref<string[]>([])
const connectedTabs = ref(new Set<string>())
const syncEnabled = ref(false)
const detachedId = computed(() => String(useRouteSnapshot.query.terminal_session || ''))
const useRouteSnapshot = useRoute()
const detachedTargets = ref<TerminalSyncTarget[]>([])
const detachedSelected = ref(false)
const bridge = window.netconsoleDesktop
let syncRevision = 0
let unsubscribeSync: (() => void) | undefined
const syncTargets = computed(() => tabs.value.filter((tab) =>
  syncSelection.value.includes(tab.id) && connectedTabs.value.has(tab.id) && !closingTabIds.value.has(tab.id)))
const remoteIds = computed(() => detachedTargets.value.filter(target => target.ready && syncSelection.value.includes(target.id)).map(target => target.id))
const targetCount = computed(() => syncTargets.value.length + remoteIds.value.length)
const showSyncToolbar = computed(() => !detachedId.value && tabs.value.length + detachedTargets.value.length > 1)
const syncEnabledFor = (id: string) => props.workspaceVisible && (detachedId.value
  ? detachedSelected.value && id === detachedId.value && connectedTabs.value.has(id)
  : syncEnabled.value && syncTargets.value.some((tab) => tab.id === id))
const syncTargetLabel = (tab: typeof tabs.value[number]) =>
  [tab.session.session_name || tab.session.device_name, tab.session.address || tab.session.serial_port].filter(Boolean).join(' · ')
const remoteLabel = (id: string) => {
  const session = sessions.value.find(item => item.session_id === id)
  return session ? syncTargetLabel({ id, session } as typeof tabs.value[number]) : `独立终端 · ${id.slice(0, 8)}`
}
const targetLabels = computed(() => [...syncTargets.value.map(syncTargetLabel), ...remoteIds.value.map(remoteLabel)])

function relay(request: TerminalSyncRequest): void {
  void bridge?.terminalSync?.(request).catch(() => {
    if (request.action === 'input') ElMessage.error(t('console.sync.channel_error', '独立终端同步失败'))
  })
}

function clearSync(): void {
  if (detachedId.value) {
    detachedSelected.value = false
    relay({ action: 'ready', ready: false })
  } else if (syncEnabled.value) relay({ action: 'select', ids: [] })
  syncEnabled.value = false
  syncSelection.value = []
  syncRevision++
}

function setSocketConnection(id: string, connected: boolean): void {
  if (connected) connectedTabs.value.add(id)
  else connectedTabs.value.delete(id)
  if (id === detachedId.value) relay({ action: 'ready', ready: connected && props.workspaceVisible })
}

async function enableSync(): Promise<void> {
  if (targetCount.value < 2) return
  const revision = syncRevision
  try {
    await ElMessageBox.confirm(
      h('div', [
        h('p', targetLabels.value.join('、')),
        h('p', t('console.sync.enable_warning', '键盘输入将同步发送到以上终端，包括配置修改命令。')),
      ]),
      t('console.sync.start', '开启同步输入'),
      { type: 'warning' },
    )
  } catch {
    return
  }
  if (props.workspaceVisible && revision === syncRevision && targetCount.value > 1) {
    syncEnabled.value = true
    relay({ action: 'select', ids: remoteIds.value })
  }
}

watch(() => JSON.stringify([syncTargets.value.map(tab => tab.id), remoteIds.value]), () => {
  if (syncEnabled.value) relay({ action: 'select', ids: remoteIds.value })
  syncRevision++
}, { flush: 'sync' })
watch(() => props.workspaceVisible, (visible) => {
  if (!visible) {
    clearSync()
    hideContextMenu()
    closeTerminalTabMenu()
  }
  else {
    void loadDevices()
    if (detachedId.value && connectedTabs.value.has(detachedId.value)) relay({ action: 'ready', ready: true })
  }
}, { flush: 'sync' })
onDeactivated(() => {
  clearSync()
  hideContextMenu()
  closeTerminalTabMenu()
})
onBeforeUnmount(() => { clearSync(); unsubscribeSync?.() })
onMounted(() => {
  unsubscribeSync = bridge?.onTerminalSync?.((event) => {
    if (event.type === 'member') {
      syncRevision++
      detachedSelected.value = event.selected
    }
    else if (event.type === 'targets' && !detachedId.value) detachedTargets.value = event.targets
    else if (event.type === 'input' && props.workspaceVisible) {
      const ids = detachedId.value
        ? (detachedSelected.value ? [detachedId.value] : [])
        : (syncEnabled.value && event.origin && remoteIds.value.includes(event.origin) ? syncTargets.value.map(tab => tab.id) : [])
      for (const id of ids) {
        if (event.kind === 'keys') terminalRefs.value[id]?.sendInput(event.data, event.inputKey)
        else terminalRefs.value[id]?.receiveSynchronizedPaste(event.data)
      }
    }
  })
  if (!detachedId.value) void bridge?.terminalSync?.({ action: 'list' }).then(targets => { detachedTargets.value = targets }).catch(() => undefined)
})

function broadcastInput(source: string, data: string, inputKey: '' | 'Backspace' = ''): void {
  if (!syncEnabledFor(source)) return
  if (!detachedId.value) for (const tab of syncTargets.value) terminalRefs.value[tab.id]?.sendInput(data, inputKey)
  if (detachedId.value || remoteIds.value.length) relay({ action: 'input', kind: 'keys', data, ...(inputKey ? { inputKey } : {}) })
}

const broadcastDraft = ref<{ source: string; text: string; revision: number; target: string; generations: Array<number | undefined> }>()
function previewBroadcast(source: string, text: string): void {
  if (!syncEnabledFor(source) || broadcastDraft.value) return
  broadcastDraft.value = {
    source, text, revision: syncRevision, target: targetLabels.value.join('、') || '同步终端',
    generations: syncTargets.value.map(tab => tab.session.connection_generation),
  }
}

function confirmBroadcast(text: string): void {
  const draft = broadcastDraft.value
  broadcastDraft.value = undefined
  if (!draft || draft.revision !== syncRevision || !syncEnabledFor(draft.source)
    || syncTargets.value.some((tab, index) => tab.session.connection_generation !== draft.generations[index])) return
  for (const tab of syncTargets.value) terminalRefs.value[tab.id]?.receiveSynchronizedPaste(text)
  if (detachedId.value || remoteIds.value.length) relay({ action: 'input', kind: 'paste', data: text })
}
watch(() => JSON.stringify(tabs.value
  .filter(tab => tab.id === detachedId.value || syncSelection.value.includes(tab.id))
  .map(tab => [tab.id, tab.session.connection_generation])), () => { syncRevision++ }, { flush: 'sync' })

const sessionGroups = ref<Array<{ id: number; name: string }>>([])
const sessionGroupById = ref<Record<string, number>>({})
const groupFilter = ref<number | '' | 'ungrouped'>('')
const formalGroupFilter = ref('')
const collapsedSessionGroups = ref<number[]>([])
const currentGroup = computed(() => sessionGroups.value.find(group => group.id === groupFilter.value))
let groupSequence = 0
let draggedSession = ''
const shownSessions = computed(() => filteredSessions.value.filter(session =>
  (!formalGroupFilter.value || (assignedDevice(session)?.group_name || (assignedDevice(session) ? '未分组' : '未关联设备')) === formalGroupFilter.value)
  && (groupFilter.value === '' || (groupFilter.value === 'ungrouped'
    ? !sessionGroupById.value[session.session_id]
    : sessionGroupById.value[session.session_id] === groupFilter.value)),
))
function assignedDevice(session: typeof sessions.value[number]) {
  if (session.site_id !== activeSiteContext.value?.siteId) return undefined
  return devices.value.find(device => device.device_uuid === session.device_uuid)
}
function assignSessions(groupId: number | undefined, ids = selectedSessionIds.value) {
  const active = new Set(tabs.value.map(tab => tab.id))
  for (const id of ids) {
    if (groupId && active.has(id)) sessionGroupById.value[id] = groupId
    else delete sessionGroupById.value[id]
  }
}
async function nameSessionGroup(id?: number) {
  const group = sessionGroups.value.find(item => item.id === id)
  try {
    const { value } = await ElMessageBox.prompt('分组名称', group ? '重命名临时分组' : '新建临时分组', {
      inputValue: group?.name,
      inputValidator: value => (value.trim().length > 0 && value.trim().length <= 40
        && !sessionGroups.value.some(item => item.id !== id && item.name === value.trim())) || '请输入不同的分组名称（1–40 字）',
    })
    if (group) group.name = value.trim()
    else sessionGroups.value.push({ id: ++groupSequence, name: value.trim() })
  } catch { /* Dialog cancelled. */ }
}
function deleteSessionGroup(id: number) {
  assignSessions(undefined, Object.keys(sessionGroupById.value).filter(key => sessionGroupById.value[key] === id))
  sessionGroups.value = sessionGroups.value.filter(group => group.id !== id)
  if (groupFilter.value === id) groupFilter.value = ''
}
function chooseSessionGroup(id: number) {
  groupFilter.value = id
  selectedSessionIds.value = tabs.value.filter(tab => sessionGroupById.value[tab.id] === id).map(tab => tab.id)
}
function splitSessionGroup() {
  const [first, second] = tabs.value.filter(tab => selectedSessionIds.value.includes(tab.id))
  if (!first || !second) return
  primaryTabId.value = first.id
  activeTabId.value = first.id
  setSplit('horizontal')
  secondaryTabId.value = second.id
}
function disconnectSessionGroup() {
  const ids = new Set(selectedSessionIds.value)
  void Promise.all(tabs.value.filter(tab => ids.has(tab.id)).map(tab => terminateSession(tab.session)))
}
watch(() => tabs.value.map(tab => tab.id), ids => {
  const live = new Set(ids)
  for (const id of Object.keys(sessionGroupById.value)) {
    if (!live.has(id)) delete sessionGroupById.value[id]
  }
  if (!ids.length) { sessionGroups.value = []; groupFilter.value = '' }
})
const sftpDevice = computed(() => {
  const id = activeTab.value?.session.device_uuid || selectedDeviceUuid.value
  return devices.value.find(item => item.device_uuid === id)
})
const sftpAvailable = computed(() => activeTab.value ? activeTab.value.session.protocol === 'SSH' && Boolean(sftpDevice.value?.capabilities.ssh) : Boolean(sftpDevice.value?.capabilities.ssh))
const showSftp = computed(() => sftpVisible.value && sftpAvailable.value)
const sftpWorkspaces = ref<Array<{ id: string; deviceUuid: string; name: string }>>([])
const sftpWorkspaceId = computed(() => activeTab.value?.id || sftpDevice.value?.device_uuid || '')
const profileImportInput = ref<HTMLInputElement | null>(null)
async function onProfileImport(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  input.value = ''
  await importProfiles(file)
}
watch([showSftp, sftpWorkspaceId], () => {
  if (showSftp.value && sftpDevice.value && !sftpWorkspaces.value.some(item => item.id === sftpWorkspaceId.value)) sftpWorkspaces.value.push({ id: sftpWorkspaceId.value, deviceUuid: sftpDevice.value.device_uuid, name: sftpDevice.value.name })
}, { immediate: true })
</script>

<template>
  <section class="console-workspace">
    <header class="console-toolbar">
      <el-button title="展开或收起左侧列表" aria-label="展开或收起左侧列表" @click="sidebarCollapsed = !sidebarCollapsed; saveLayout()">☰</el-button>
      <div class="console-toolbar__title">
        <Monitor :size="18" />
        <strong>设备控制台</strong>
      </div>
      <el-button size="small" @click="quickConnectVisible = true">
        <el-icon><Connection /></el-icon>快速连接
      </el-button>
      <el-dropdown trigger="click">
        <el-button size="small"><el-icon><Connection /></el-icon>会话操作</el-button>
        <template #dropdown><el-dropdown-menu>
          <el-dropdown-item @click="serialConnectVisible = true">新建 COM 会话</el-dropdown-item>
          <el-dropdown-item :disabled="!selectedDeviceUuids.length" @click="openSelectedDevices">批量打开</el-dropdown-item>
          <el-dropdown-item :disabled="!activeTab || activeTab.session.temporary || closingTabIds.has(activeTab.id)" @click="activeTab && cloneSession(activeTab.session)">克隆会话</el-dropdown-item>
          <el-dropdown-item :disabled="!activeTab || closingTabIds.has(activeTab.id)" divided @click="terminateActiveSession">结束会话</el-dropdown-item>
        </el-dropdown-menu></template>
      </el-dropdown>
      <el-button size="small" :disabled="!activeTab || !['DISCONNECTED', 'FAILED', 'CLOSED'].includes(activeTab.session.state)" @click="reconnectActiveSession">
        <el-icon><Refresh /></el-icon>重连
      </el-button>
      <el-dropdown trigger="click" :disabled="tabs.length < 2">
        <el-button size="small" :disabled="tabs.length < 2"><el-icon><Grid /></el-icon>分屏</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item @click="setSplit('horizontal')">左右分屏</el-dropdown-item>
            <el-dropdown-item @click="setSplit('vertical')">上下分屏</el-dropdown-item>
            <el-dropdown-item :disabled="splitOrientation === 'none'" @click="closeSplit">关闭分屏</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <el-dropdown trigger="click" :disabled="!activeTab || activeTab.session.temporary">
        <el-button size="small" :disabled="!activeTab || activeTab.session.temporary"><el-icon><VideoPlay /></el-icon>会话日志</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item :disabled="activeTab?.session.manual_log_status !== 'STOPPED' && !['COMPLETE', 'INCOMPLETE'].includes(activeTab?.session.manual_log_status || '')" @click="startManualLog">开始记录</el-dropdown-item>
            <el-dropdown-item :disabled="!['RECORDING', 'PAUSED'].includes(activeTab?.session.manual_log_status || '')" @click="pauseOrResumeManualLog">
              {{ activeTab?.session.manual_log_status === 'PAUSED' ? '恢复记录' : '暂停记录' }}
            </el-dropdown-item>
            <el-dropdown-item :disabled="!['RECORDING', 'PAUSED'].includes(activeTab?.session.manual_log_status || '')" @click="stopManualLog">停止并保存</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <el-button v-if="sftpAvailable" size="small" :type="showSftp ? 'primary' : 'default'" @click="sftpVisible = !sftpVisible"><el-icon><FolderOpened /></el-icon>SFTP<span v-if="sftpActivity"> · {{ sftpActivity }}</span></el-button>
      <router-link v-if="sftpAvailable && sftpDevice && isFeatureEnabled('capability.file_management.remote')" :to="{ name: 'device-file-manager', query: { device_uuid: sftpDevice.device_uuid } }"><el-button size="small" :icon="FolderOpened">文件管理</el-button></router-link>
      <el-button size="small" @click="showHistory">
        <el-icon><FullScreen /></el-icon>会话记录
      </el-button>
      <el-button size="small" title="导出当前会话录制" :disabled="!activeTab || activeTab.session.temporary" @click="activeTab && exportReplay('jsonl', activeTab.session)"><el-icon><Download /></el-icon>导出</el-button>
      <el-button size="small" title="终端设置" @click="settingsVisible = true"><el-icon><Setting /></el-icon></el-button>
      <span class="console-toolbar__spacer" />
      <span class="console-toolbar__summary">{{ tabs.length }} 个标签 · {{ sessions.filter((item) => ['CONNECTED', 'RUNNING'].includes(item.state)).length }} 个活动会话</span>
    </header>

    <div class="console-body" :class="{ 'with-sftp': showSftp, 'sidebar-collapsed': sidebarCollapsed }" :style="{ '--sftp-width': `${sftpWidth}px`, '--sidebar-width': `${sidebarWidth}px` }">
      <nav v-show="sidebarCollapsed" class="console-icon-rail"><button title="终端会话" @click="sidebarCollapsed = false; navigationMode = 'sessions'; saveLayout()">▤</button><button v-if="sftpAvailable" title="SFTP" @click="sftpVisible = !sftpVisible">⇅</button><button title="录制历史" @click="showHistory">◷</button></nav>
      <aside v-show="!sidebarCollapsed" class="console-sidebar" @pointerdown="($event.target as HTMLElement).classList.contains('sidebar-resize') && resizeSidebar($event)">
        <div class="sidebar-resize" role="separator" aria-label="调整会话列表宽度" />
        <div class="console-sidebar__tabs">
          <button :class="{ active: navigationMode === 'devices' }" @click="navigationMode = 'devices'">设备</button>
          <button title="常用连接配置，不包含活动状态或历史日志" :class="{ active: navigationMode === 'profiles' }" @click="navigationMode = 'profiles'">已保存连接</button>
          <button title="独立终端及已关闭会话" :class="{ active: navigationMode === 'sessions' }" @click="navigationMode = 'sessions'; loadSessions()">终端会话</button>
        </div>
        <label class="console-search">
          <Search :size="15" />
          <input v-if="navigationMode === 'devices'" v-model="deviceSearch" placeholder="搜索设备名称或 IP" />
          <input v-else v-model="sessionSearch" :placeholder="navigationMode === 'profiles' ? '搜索保存会话' : '搜索会话'" />
        </label>

        <div v-if="navigationMode === 'devices'" v-loading="loadingDevices" class="console-tree">
          <div class="device-tree-actions">
            <el-button link title="刷新设备" @click="loadDevices"><el-icon><Refresh /></el-icon></el-button>
            <el-button link @click="expandAllGroups">展开全部</el-button>
            <el-button link @click="collapseAllGroups">收起全部</el-button>
            <el-button link title="前往设备管理新增设备" @click="$router.push({ name: 'device-management', query: { action: 'create' } })"><el-icon><Plus /></el-icon></el-button>
          </div>
          <section v-for="group in groupedDevices" :key="group.name" class="device-group">
            <button class="device-group__title" @click="toggleGroup(group.name)">
              <span>{{ expandedGroups.includes(group.name) ? '▾' : '▸' }} {{ group.name }}</span><small>{{ group.items.length }}</small>
            </button>
            <button
              v-for="device in expandedGroups.includes(group.name) ? group.items : []"
              :key="device.device_uuid"
              class="device-row"
              :class="{ active: selectedDeviceUuid === device.device_uuid }"
              :title="`${device.primary_address} · ${device.device_vendor || '未知厂商'} · ${device.capabilities.ssh ? 'SSH' : device.capabilities.telnet ? 'Telnet' : '无终端协议'}`"
              @click="selectedDeviceUuid = device.device_uuid"
              @dblclick="openDevice(device)"
              @contextmenu="showDeviceMenu($event, device)"
            >
              <input
                type="checkbox"
                :checked="selectedDeviceUuids.includes(device.device_uuid)"
                aria-label="选择设备"
                @click.stop
                @change="toggleDeviceSelection(device.device_uuid, ($event.target as HTMLInputElement).checked)"
              />
              <span class="device-row__state" :class="device.connection_status === 'REACHABLE' ? 'is-success' : ''" />
              <span class="device-row__body">
                <strong>{{ device.name || device.system_name }}</strong>
              </span>
              <span class="device-row__protocol">{{ device.capabilities.ssh ? 'SSH' : device.capabilities.telnet ? 'TELNET' : '—' }}</span>
            </button>
          </section>
          <div v-if="!groupedDevices.length && !loadingDevices" class="console-empty">暂无匹配设备</div>
        </div>

        <div v-else-if="navigationMode === 'profiles'" class="console-tree">
          <div class="device-tree-actions">
            <el-button link title="快速连接" @click="quickConnectVisible = true"><el-icon><Plus /></el-icon></el-button>
            <el-button link @click="createProfileFolder">新建文件夹</el-button>
            <el-button link title="导入会话配置 JSON" @click="profileImportInput?.click()">导入</el-button>
            <el-button link title="导出会话配置 JSON" @click="exportProfiles">导出</el-button>
            <input ref="profileImportInput" class="visually-hidden" type="file" accept=".json,application/json" @change="onProfileImport" />
          </div>
          <section v-for="group in groupedProfiles" :key="group.id || 'root'" class="device-group" @dragover.prevent @drop.prevent="dropProfileOnFolder(group.id)">
            <div class="device-group__title">
              <button class="profile-group-toggle" :aria-expanded="!collapsedProfileGroups.includes(group.id)" @click="toggleProfileGroup(group.id)">
                {{ collapsedProfileGroups.includes(group.id) ? '▸' : '▾' }} {{ group.name }}
              </button>
              <small>{{ group.items.length }}</small>
              <template v-if="group.id">
                <el-button link title="重命名文件夹" @click.stop="renameProfileFolder(profileFolders.find((item) => item.folder_id === group.id)!)">编辑</el-button>
                <el-button link type="danger" title="删除文件夹" @click.stop="removeProfileFolder(profileFolders.find((item) => item.folder_id === group.id)!)"><el-icon><Delete /></el-icon></el-button>
              </template>
            </div>
            <div
              v-for="profile in (sessionSearch.trim() || !collapsedProfileGroups.includes(group.id)) ? group.items : []"
              :key="profile.profile_id"
              class="profile-row"
              role="button"
              tabindex="0"
              draggable="true"
              :title="`${profile.host}:${profile.port}${profile.backup_host ? ` · 备用 ${profile.backup_host}:${profile.backup_port}` : ''} · ${profile.username} · ${profile.encoding.toUpperCase()}${profile.notes ? ` · ${profile.notes}` : ''}${profile.tags?.length ? ` · ${profile.tags.join(', ')}` : ''}`"
              @dblclick="openProfile(profile)"
              @keydown.enter.self.prevent="openProfile(profile)"
              @contextmenu="showProfileMenu($event, profile)"
              @dragstart="startProfileDrag(profile); $event.dataTransfer?.setData('text/plain', profile.profile_id)"
              @dragend="startProfileDrag(null)"
            >
              <span class="profile-row__favorite">{{ profile.favorite ? '★' : '☆' }}</span>
              <span class="profile-row__body">
                <strong>{{ profile.name }}</strong>
                <small>{{ profile.protocol }} · {{ profile.host }}</small>
              </span>
              <el-button link title="连接" @click.stop="openProfile(profile)"><el-icon><Connection /></el-icon></el-button>
              <el-button link title="编辑" @click.stop="editProfile(profile)"><el-icon><Setting /></el-icon></el-button>
              <el-button link title="连接操作" @click.stop="showProfileMenu($event, profile)">⋯</el-button>
              <el-button link type="danger" title="删除" @click.stop="removeProfile(profile)"><el-icon><Delete /></el-icon></el-button>
            </div>
          </section>
          <div v-if="!profiles.length" class="console-empty">暂无保存会话</div>
        </div>

        <div v-else class="console-tree">
          <select v-model="sessionStateFilter" aria-label="会话状态筛选"><option value="all">全部会话</option><option value="active">活动会话</option><option value="closed">已关闭</option></select>
          <select v-model="formalGroupFilter" aria-label="设备分组筛选">
            <option value="">全部设备分组</option>
            <option v-for="name in [...new Set(devices.map(device => device.group_name).filter(Boolean)), '未分组', '未关联设备']" :key="name" :value="name">{{ name }}</option>
          </select>
          <div class="session-group-tools">
            <button type="button" @click="groupFilter = ''">全部会话</button>
            <button type="button" @click="groupFilter = 'ungrouped'">未分组</button>
            <button type="button" @click="nameSessionGroup()">新建临时分组</button>
          </div>
          <div v-for="group in sessionGroups" :key="group.id" class="session-group-tools" @dragover.prevent
            @drop.prevent="draggedSession && assignSessions(group.id, [draggedSession]); draggedSession = ''">
            <button type="button" :aria-pressed="groupFilter === group.id" @click="chooseSessionGroup(group.id)">
              {{ group.name }} ({{ Object.values(sessionGroupById).filter(id => id === group.id).length }})
            </button>
            <button type="button" :aria-label="collapsedSessionGroups.includes(group.id) ? '展开会话' : '折叠会话'"
              @click="collapsedSessionGroups = collapsedSessionGroups.includes(group.id) ? collapsedSessionGroups.filter(id => id !== group.id) : [...collapsedSessionGroups, group.id]">
              {{ collapsedSessionGroups.includes(group.id) ? '▸' : '▾' }}
            </button>
            <button type="button" aria-label="重命名临时分组" @click="nameSessionGroup(group.id)">编辑</button>
            <button type="button" aria-label="删除临时分组" @click="deleteSessionGroup(group.id)">删除</button>
          </div>
          <div v-if="currentGroup" class="session-group-tools">
            <button type="button" :disabled="!selectedSessionIds.length" @click="assignSessions(currentGroup.id)">加入选中</button>
            <button type="button" :disabled="!selectedSessionIds.length" @click="assignSessions(undefined)">移出选中</button>
            <button type="button" :disabled="selectedSessionIds.length < 2" @click="splitSessionGroup">分屏</button>
            <button type="button" :disabled="syncEnabled || selectedSessionIds.length < 2" @click="syncSelection = [...selectedSessionIds]; enableSync()">同步输入</button>
            <button type="button" :disabled="!selectedSessionIds.length" @click="disconnectSessionGroup">断开选中</button>
          </div>
          <button
            v-for="session in currentGroup && collapsedSessionGroups.includes(currentGroup.id) ? [] : shownSessions"
            :key="session.session_id"
            class="session-row"
            :draggable="tabs.some(tab => tab.id === session.session_id)"
            @dragstart="draggedSession = session.session_id; $event.dataTransfer?.setData('text/plain', session.session_id)"
            @dragend="draggedSession = ''"
            @click="openSession(session)"
            @contextmenu="showSessionMenu($event, session)"
          >
            <input type="checkbox" :checked="selectedSessionIds.includes(session.session_id)" @click.stop @change="selectedSessionIds = ($event.target as HTMLInputElement).checked ? [...selectedSessionIds, session.session_id] : selectedSessionIds.filter(id => id !== session.session_id)" aria-label="选择终端会话" />
            <span class="session-row__state" :class="sessionStatusClass(session.state)" />
            <span>
              <strong>{{ session.session_name || session.device_name }}</strong>
              <small>{{ session.protocol }} · {{ sessionStatusText(session.state) }} · {{ formatTime(session.created_at_ms) }}</small>
              <small class="session-device-group" :title="assignedDevice(session)?.group_name || ''">
                {{ assignedDevice(session) ? assignedDevice(session)?.group_name || '未分组' : '未关联设备' }}
              </small>
            </span>
          </button>
          <div v-if="!shownSessions.length" class="console-empty">暂无匹配会话</div>
        </div>
      </aside>

      <aside v-show="showSftp" class="console-sftp">
        <div v-for="item in sftpWorkspaces" :key="item.id" v-show="item.id === sftpWorkspaceId" class="sftp-instance">
        <TerminalSftpPanel
          :device-uuid="item.deviceUuid" :device-name="item.name" :workspace-id="item.id"
          :workspace-visible="props.workspaceVisible && showSftp && item.id === sftpWorkspaceId"
          @activity="item.id === sftpWorkspaceId && (sftpActivity = $event)"
        />
        </div>
      </aside>
      <div v-show="showSftp" class="sftp-resizer" role="separator" aria-label="调整 SFTP 面板宽度" aria-orientation="vertical" @pointerdown.prevent="resizeSftp" />
      <main class="console-main" :class="{ 'has-sync-toolbar': showSyncToolbar || detachedSelected }">
        <div class="terminal-tabs">
          <div
            v-for="tab in tabs"
            :key="tab.id"
            class="terminal-tab"
            :class="{ active: activeTabId === tab.id, visible: visibleTabIds.has(tab.id) }"
            draggable="true"
            @contextmenu.prevent.stop="openTerminalTabMenu($event, tab.id)"
            @keydown.context-menu.prevent.stop="openTerminalTabMenu($event, tab.id)"
            @keydown.shift.f10.prevent.stop="openTerminalTabMenu($event, tab.id)"
            @dragstart="startTabDrag(tab.id)"
            @dragover.prevent
            @drop="dropTab(tab.id)"
          >
            <button class="terminal-tab__select" :aria-pressed="activeTabId === tab.id" :disabled="closingTabIds.has(tab.id)" @click="selectTab(tab.id)">
              <span class="terminal-tab__state" :class="sessionStatusClass(tab.session.state)" />
              <span>{{ tab.session.session_name || tab.session.device_name }}</span>
              <small>{{ tab.session.protocol }}</small>
            </button>
            <button class="terminal-tab__close" aria-label="关闭标签并结束会话" :disabled="closingTabIds.has(tab.id)" @click.stop="closeTab(tab.id)"><Close :size="13" /></button>
          </div>
          <span v-if="!tabs.length">双击左侧设备打开受控终端</span>
        </div>

        <div v-if="showSyncToolbar" class="terminal-sync-toolbar">
          <el-select v-model="syncSelection" multiple clearable collapse-tags :placeholder="t('console.sync.targets', '选择同步终端')" :aria-label="t('console.sync.targets', '选择同步终端')">
            <el-option v-for="tab in tabs" :key="tab.id" :value="tab.id" :label="syncTargetLabel(tab)" :disabled="!connectedTabs.has(tab.id) || closingTabIds.has(tab.id)" />
            <el-option v-for="target in detachedTargets" :key="target.id" :value="target.id" :label="remoteLabel(target.id)" :disabled="!target.ready" />
          </el-select>
          <el-button :disabled="!syncEnabled && targetCount < 2" :type="syncEnabled ? 'warning' : 'default'" @click="syncEnabled ? clearSync() : enableSync()">
            {{ syncEnabled ? t('console.sync.stop', '关闭同步输入') : t('console.sync.start', '开启同步输入') }}
          </el-button>
          <span v-if="syncEnabled" role="status">{{ t('console.sync.active_warning', '输入及配置命令将发往') }} {{ targetLabels.join('、') }}</span>
        </div>
        <div v-else-if="detachedSelected" class="terminal-sync-toolbar">
          <span role="status">{{ t('console.sync.detached_active', '同步输入已开启') }}</span>
          <el-button @click="clearSync(); relay({ action: 'ready', ready: true })">{{ t('console.sync.stop', '关闭同步输入') }}</el-button>
        </div>
        <div v-if="tabs.length" ref="workspace" class="terminal-grid" :class="`is-${splitOrientation}`" :style="workspaceStyle">
          <div v-for="tab in tabs" :key="tab.id" :class="paneClass(tab.id)" @focusin="activeTabId = tab.id">
            <div class="terminal-pane__header">
              <button class="terminal-pane__label" @click="selectTab(tab.id)">{{ tab.session.protocol === 'SERIAL' ? `${tab.session.serial_port} · ${tab.session.baud_rate} · ${tab.session.data_bits}${tab.session.parity}${tab.session.stop_bits}` : `${tab.session.device_name} · ${tab.session.address}:${tab.session.port}` }}</button>
              <span :class="sessionStatusClass(tab.session.state)">{{ closingTabIds.has(tab.id) ? '正在结束' : sessionStatusText(tab.session.state) }}</span>
              <span v-if="tab.session.automation_write_active" class="is-warning" :title="tab.session.automation_write_task_name">自动化写任务运行中</span>
              <span>{{ recordingText(tab.session) }}</span>
            </div>
            <TerminalPane
              :ref="(value) => setTerminalRef(tab.id, value)"
              :session="tab.session"
              :ticket="tab.ticket"
              :active="visibleTabIds.has(tab.id)"
              :focused="activeTabId === tab.id"
              :closing="closingTabIds.has(tab.id)"
              :workspace-visible="props.workspaceVisible"
              :settings="terminalSettings"
              :highlight-rules="highlightRules"
              :sync-input="syncEnabledFor(tab.id)"
              @connection="setSocketConnection(tab.id, $event)"
              @input="broadcastInput(tab.id, $event)"
              @synchronized-paste="previewBroadcast(tab.id, $event)"
              @session="updateSession(tab.id, $event)"
              @notice="ElMessage.info($event)"
            />
          </div>
          <button v-if="splitOrientation !== 'none'" class="terminal-divider" aria-label="调整分屏大小" @pointerdown="startDividerDrag" />
        </div>
        <div v-else class="terminal-empty-state">
          <Monitor :size="46" />
          <strong>尚未打开终端会话</strong>
          <span>设备凭据由后端受控引用，终端页面不会接收密码或私钥。</span>
        </div>
        <ConsoleCommandBar :sessions="sessions" :active="activeTab?.session || null" :selected="selectedSessionIds" :selected-devices="devices.filter(item => selectedDeviceUuids.includes(item.device_uuid))" @opened="addTerminalTab" @menu-action="executeActiveTerminalMenuFunction" />
      </main>
    </div>

    <TerminalPasteDialog v-if="broadcastDraft" :target="broadcastDraft.target" :initial-text="broadcastDraft.text"
      @confirm="confirmBroadcast" @cancel="broadcastDraft = undefined" />
    <NcContextMenu
      v-if="terminalTabMenu && terminalMenuTab"
      :x="terminalTabMenu.x" :y="terminalTabMenu.y" label="终端标签操作" focus-on-open @dismiss="closeTerminalTabMenu"
    >
      <button type="button" role="menuitem" :disabled="terminalMenuTab.session.temporary" @click="cloneSession(terminalMenuTab.session); closeTerminalTabMenu()">克隆会话</button>
      <button type="button" role="menuitem" @click="renameSession(terminalMenuTab.session); closeTerminalTabMenu()">重命名</button>
      <button type="button" role="menuitem" :disabled="terminalMenuTab.session.temporary" @click="saveConnectionTemplate(terminalMenuTab.session); closeTerminalTabMenu()">保存为连接模板</button>
      <button type="button" role="menuitem" :disabled="closingTabIds.has(terminalMenuTab.id)" @click="closeTab(terminalMenuTab.id); closeTerminalTabMenu()">关闭标签并结束会话</button>
      <button type="button" role="menuitem" @click="closeOtherTabs(terminalMenuTab.id); closeTerminalTabMenu()">关闭其他标签</button>
      <button type="button" role="menuitem" @click="closeAllTabs(); closeTerminalTabMenu()">关闭全部标签</button>
    </NcContextMenu>
    <NcContextMenu
      v-if="contextMenu.visible && contextDevice"
      class="console-context-menu"
      :x="contextMenu.x" :y="contextMenu.y" label="设备操作" @dismiss="hideContextMenu"
    >
      <button type="button" role="menuitem" @click="openDevice(contextDevice); hideContextMenu()">打开终端</button>
      <button type="button" role="menuitem" v-if="contextDevice.backup_address && contextDevice.backup_address !== contextDevice.primary_address" @click="openDevice(contextDevice, 'backup'); hideContextMenu()">使用备用地址连接</button>
      <button type="button" role="menuitem" v-if="externalTerminalAvailable" :disabled="externalTerminalBusy" @click="openDeviceExternalTerminal(contextDevice); hideContextMenu()">打开外部终端</button>
      <button type="button" role="menuitem" :disabled="!contextDevice.primary_address" @click="copyConnectionAddress(contextDevice.primary_address); hideContextMenu()">复制连接地址</button>
      <button type="button" role="menuitem" v-if="deviceWebUrl(contextDevice.primary_address)" @click="openDeviceWeb(deviceWebUrl(contextDevice.primary_address)); hideContextMenu()">
        {{ contextDevice.backup_address ? '打开主地址网页' : '打开网页' }}
      </button>
      <button type="button" role="menuitem" v-if="contextDevice.backup_address !== contextDevice.primary_address && deviceWebUrl(contextDevice.backup_address)"
        @click="openDeviceWeb(deviceWebUrl(contextDevice.backup_address)); hideContextMenu()">打开备用地址网页</button>
      <button type="button" role="menuitem" @click="openDeviceDetail(contextDevice)">查看设备详情</button>
      <button type="button" role="menuitem" @click="selectedDeviceUuids = [contextDevice.device_uuid]; openSelectedDevices(); hideContextMenu()">作为批量目标打开</button>
    </NcContextMenu>

    <NcContextMenu
      v-if="sessionContextMenu.visible && contextSession"
      class="console-context-menu"
      :x="sessionContextMenu.x" :y="sessionContextMenu.y" label="会话操作" @dismiss="hideContextMenu"
    >
      <button type="button" role="menuitem" v-if="deviceWebUrl(assignedDevice(contextSession)?.primary_address)"
        @click="openDeviceWeb(deviceWebUrl(assignedDevice(contextSession)?.primary_address)); hideContextMenu()">打开主地址网页</button>
      <button type="button" role="menuitem" v-if="assignedDevice(contextSession)?.backup_address !== assignedDevice(contextSession)?.primary_address && deviceWebUrl(assignedDevice(contextSession)?.backup_address)"
        @click="openDeviceWeb(deviceWebUrl(assignedDevice(contextSession)?.backup_address)); hideContextMenu()">打开备用地址网页</button>
      <button v-if="!contextSession.temporary" type="button" role="menuitem" @click="showReplay(contextSession); hideContextMenu()">查看会话记录</button>
      <button type="button" role="menuitem" :disabled="contextSession.temporary" @click="cloneSession(contextSession); hideContextMenu()">克隆会话</button>
      <button type="button" role="menuitem" @click="closeTab(contextSession.session_id); hideContextMenu()">关闭当前标签</button>
      <button type="button" role="menuitem" @click="closeOtherTabs(contextSession.session_id); hideContextMenu()">关闭其他标签</button>
      <button type="button" role="menuitem" @click="renameSession(contextSession); hideContextMenu()">重命名</button>
      <button type="button" role="menuitem" :disabled="contextSession.temporary" @click="saveConnectionTemplate(contextSession); hideContextMenu()">保存为连接模板</button>
      <button type="button" role="menuitem"
        v-if="!['CLOSED', 'FAILED', 'CANCELLED'].includes(contextSession.state)"
        @click="openSession(contextSession); hideContextMenu()"
      >重新打开终端</button>
      <button type="button" role="menuitem"
        v-if="!['CLOSED', 'FAILED', 'CANCELLED'].includes(contextSession.state)"
        @click="terminateSession(contextSession); hideContextMenu()"
      >结束后端会话</button>
      <button type="button" role="menuitem"
        v-if="['DISCONNECTED', 'FAILED', 'CLOSED'].includes(contextSession.state)"
        @click="reconnectSession(contextSession); hideContextMenu()"
      >重连为新会话</button>
    </NcContextMenu>

    <NcContextMenu
      v-if="profileContextMenu.visible && contextProfile"
      class="console-context-menu"
      :x="profileContextMenu.x" :y="profileContextMenu.y" label="连接操作" @dismiss="hideContextMenu"
    >
      <button type="button" role="menuitem" @click="openProfile(contextProfile); hideContextMenu()">连接</button>
      <button type="button" role="menuitem" v-if="contextProfile.backup_host" @click="connectProfileAtAddress(contextProfile, 'backup'); hideContextMenu()">使用备用地址连接</button>
      <button type="button" role="menuitem" @click="editProfile(contextProfile); hideContextMenu()">编辑</button>
      <button type="button" role="menuitem" @click="saveProfileAction(contextProfile, 'copy'); hideContextMenu()">复制连接</button>
      <button type="button" role="menuitem" @click="saveProfileAction(contextProfile, 'rename'); hideContextMenu()">重命名</button>
      <button type="button" role="menuitem" @click="copyConnectionAddress(`${contextProfile.host}:${contextProfile.port}`); hideContextMenu()">复制连接地址</button>
      <button type="button" role="menuitem" @click="createProfileFolder(); hideContextMenu()">新建文件夹</button>
      <label class="profile-move">
        移动至
        <select :value="contextProfile.folder_id" @change="saveProfileAction(contextProfile, 'move', ($event.target as HTMLSelectElement).value); hideContextMenu()">
          <option value="">未分组</option>
          <option v-for="folder in profileFolders" :key="folder.folder_id" :value="folder.folder_id">{{ folder.name }}</option>
        </select>
      </label>
      <button type="button" role="menuitem" @click="removeProfile(contextProfile); hideContextMenu()">删除</button>
    </NcContextMenu>

    <el-drawer v-model="historyVisible" title="会话历史" class="nc-shell-safe-drawer" size="720px" @open="showHistory">
      <div class="history-toolbar">
        <label class="console-search"><Search :size="15" /><input v-model="sessionSearch" placeholder="搜索设备、IP、Session ID" @keyup.enter="showHistory" /></label>
        <el-button :loading="historyLoading" @click="showHistory">搜索</el-button>
      </div>
      <el-table v-loading="historyLoading" :data="history" height="calc(100vh - 180px)" empty-text="暂无会话历史">
        <el-table-column prop="device_name" label="设备" min-width="150" />
        <el-table-column prop="protocol" label="协议" width="90" />
        <el-table-column label="开始时间" min-width="170"><template #default="scope">{{ formatTime(scope.row.created_at_ms) }}</template></el-table-column>
        <el-table-column prop="state" label="状态" width="110" />
        <el-table-column label="录制" width="110"><template #default="scope">{{ recordingText(scope.row) }}</template></el-table-column>
        <el-table-column label="操作" width="150"><template #default="scope"><el-button link type="primary" @click="showReplay(scope.row)">查看</el-button><el-button link type="danger" :disabled="['RECORDING', 'FINALIZING', 'COMPRESSING'].includes(scope.row.recording_status)" @click="deleteRecording(scope.row)">删除</el-button></template></el-table-column>
      </el-table>
    </el-drawer>

    <el-dialog v-model="replayVisible" width="min(980px, 92vw)" title="会话记录与导出" destroy-on-close :close-on-press-escape="false">
      <div @keydown.capture="replaySearch?.handleKey($event, () => replayVisible = false)">
      <div v-if="replaySession" class="replay-summary">
        <strong>{{ replaySession.device_name }}</strong>
        <span>{{ replaySession.protocol }} · {{ sessionStatusText(replaySession.state) }}</span>
        <span>{{ formatTime(replaySession.created_at_ms) }}</span>
        <span :class="replaySession.recording_status === 'INCOMPLETE' ? 'is-danger' : 'is-success'">{{ recordingText(replaySession) }}</span>
        <span class="console-toolbar__spacer" />
        <el-button size="small" :disabled="!replaySession.recording_log_name" @click="exportReplay('log')"><el-icon><Download /></el-icon>LOG</el-button>
        <el-button size="small" :disabled="!replaySession.recording_zip_name" @click="exportReplay('zip')"><el-icon><Download /></el-icon>ZIP</el-button>
        <el-button size="small" @click="exportReplay('jsonl')"><el-icon><Download /></el-icon>JSONL</el-button>
      </div>
      <div v-loading="replayLoading">
        <TerminalReplaySearch v-if="replayVisible" :key="replaySession?.session_id" ref="replaySearch" :text="replayText" :session-id="replaySession?.session_id" :truncated="replayTruncated" />
      </div>
      <p v-if="replayTruncated" role="status">预览已截断，搜索覆盖完整录制。</p>
      </div>
    </el-dialog>

    <TerminalSettingsDialog v-model="settingsVisible" :initial-highlights="highlightRules" @saved="applyTerminalPreferences" />
    <TerminalSerialConnectDialog v-model="serialConnectVisible" @opened="openSerialTab" />
    <TerminalQuickConnectDialog
      v-model="quickConnectVisible"
      :folders="profileFolders"
      :loading="quickConnectLoading"
      :profile="editingProfile"
      @update:model-value="!$event && (editingProfile = null)"
      @submit="quickConnect"
    />
  </section>
</template>

<style scoped>
.console-workspace {
  --console-border: var(--nc-border);
  display: grid;
  grid-template-rows: 46px minmax(0, 1fr);
  box-sizing: border-box;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  border: 1px solid var(--console-border);
  border-radius: 10px;
  background: var(--nc-bg-panel);
}

.console-toolbar {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  overflow-x: auto;
  overflow-y: hidden;
  padding: 0 12px;
  border-bottom: 1px solid var(--console-border);
  background: var(--nc-bg-muted);
  scrollbar-width: thin;
  white-space: nowrap;
}

.console-toolbar__title { display: flex; align-items: center; gap: 7px; margin-right: 6px; white-space: nowrap; }
.console-toolbar__spacer { flex: 1; }
.console-toolbar__summary { color: var(--nc-text-secondary); font-size: 12px; white-space: nowrap; }
.console-toolbar > :deep(.el-button), .console-toolbar__title, .console-toolbar__summary { flex: 0 0 auto; }
.console-body { display: grid; grid-template-columns: var(--sidebar-width) minmax(0, 1fr); min-height: 0; }
.console-body.with-sftp { grid-template-columns: var(--sidebar-width) minmax(280px, var(--sftp-width)) 5px minmax(240px, 1fr); }
.console-body.sidebar-collapsed { --sidebar-width: 42px !important; }
.console-icon-rail { display: flex; flex-direction: column; border-right: 1px solid var(--console-border); }
.console-icon-rail button { height: 40px; border: 0; background: transparent; color: inherit; cursor: pointer; }
.console-sidebar { position: relative; }
.sidebar-resize { position: absolute; right: 0; top: 0; bottom: 0; width: 5px; z-index: 3; cursor: col-resize; }
.console-sftp { min-width: 0; min-height: 0; overflow: hidden; border-right: 1px solid var(--console-border); }
.sftp-instance { height: 100%; min-height: 0; }
.sftp-resizer { cursor: col-resize; touch-action: none; background: var(--console-border); }
#console-sftp-queue { min-width: 0; }
@media (max-width: 1200px) { .console-body.with-sftp { grid-template-columns: 170px minmax(280px, 34vw) 5px minmax(240px, 1fr); } }
.console-sidebar { display: grid; grid-template-rows: 39px 44px minmax(0, 1fr); min-height: 0; border-right: 1px solid var(--console-border); background: var(--nc-bg-panel); }
.console-sidebar__tabs { display: grid; grid-template-columns: repeat(3, 1fr); padding: 5px 8px 0; border-bottom: 1px solid var(--console-border); }
.console-sidebar__tabs button { border: 0; border-bottom: 2px solid transparent; color: var(--nc-text-secondary); background: transparent; cursor: pointer; }
.console-sidebar__tabs button.active { border-color: var(--nc-primary); color: var(--nc-primary); font-weight: 600; }
.console-search { display: flex; align-items: center; gap: 7px; margin: 8px; padding: 0 9px; border: 1px solid var(--console-border); border-radius: 7px; background: var(--nc-bg-panel); }
.console-search > svg { flex: 0 0 15px; width: 15px; height: 15px; }
.console-search input { min-width: 0; width: 100%; height: 28px; border: 0; outline: 0; color: inherit; background: transparent; }
.console-tree { min-height: 0; overflow: auto; padding: 4px 6px 10px; }
.device-tree-actions { display: flex; align-items: center; gap: 3px; min-height: 30px; padding: 0 4px; border-bottom: 1px solid var(--console-border); }
.device-group__title { display: flex; align-items: center; width: 100%; padding: 8px 8px 4px; border: 0; color: var(--nc-text-secondary); background: transparent; font-size: 11px; cursor: pointer; }
.device-group__title small { margin-left: auto; }
.profile-group-toggle { border: 0; padding: 0; color: inherit; background: transparent; cursor: pointer; text-align: left; }
.profile-move { display: grid; gap: 4px; padding: 7px 9px; }
.profile-move select { width: 100%; color: inherit; background: var(--nc-bg-panel); }
.device-row, .session-row { display: flex; align-items: center; gap: 8px; width: 100%; padding: 7px 8px; border: 0; border-radius: 6px; text-align: left; color: inherit; background: transparent; cursor: pointer; }
.device-row:hover, .device-row.active, .session-row:hover { background: var(--nc-bg-active); }
.profile-row { display: flex; align-items: center; gap: 7px; width: 100%; min-height: 42px; padding: 5px 6px; border: 0; border-radius: 6px; color: inherit; text-align: left; background: transparent; cursor: pointer; }
.visually-hidden { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
.profile-row:hover { background: var(--nc-bg-active); }
.profile-row__favorite { flex: 0 0 14px; color: var(--nc-warning); }
.profile-row__body { display: grid; min-width: 0; flex: 1; gap: 2px; }
.profile-row__body strong, .profile-row__body small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.profile-row__body strong { font-size: 12px; }
.profile-row__body small { color: var(--nc-text-secondary); font-size: 10px; }
.device-row input { accent-color: var(--nc-primary); }
.device-row__body, .session-row > span:last-child { min-width: 0; display: grid; gap: 2px; }
.device-row strong, .session-row strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; }
.device-row small, .session-row small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--nc-text-secondary); font-size: 10px; }
.device-row__protocol { margin-left: auto; color: var(--nc-text-secondary); font-size: 9px; }
.device-row__state, .session-row__state, .terminal-tab__state { flex: 0 0 auto; width: 7px; height: 7px; border-radius: 50%; background: var(--nc-info); }
.is-success { color: var(--nc-success) !important; }
.is-danger { color: var(--nc-danger) !important; }
.is-warning { color: var(--nc-warning) !important; }
.is-muted { color: var(--nc-text-secondary) !important; }
.device-row__state.is-success, .session-row__state.is-success, .terminal-tab__state.is-success { background: var(--nc-success); box-shadow: 0 0 0 3px var(--nc-status-success-bg); }
.session-row__state.is-danger, .terminal-tab__state.is-danger { background: var(--nc-danger); }
.session-row__state.is-warning, .terminal-tab__state.is-warning { background: var(--nc-warning); }
.console-empty { padding: 32px 12px; color: var(--nc-text-secondary); text-align: center; font-size: 12px; }

.console-main { overflow: hidden; display: grid; grid-template-rows: 36px minmax(0, 1fr) auto; min-width: 0; min-height: 0; background: var(--nc-bg-code); }
.console-main.has-sync-toolbar { grid-template-rows: 36px auto minmax(0, 1fr) auto; }
.terminal-sync-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 6px 8px; background: var(--nc-bg-panel); }
.terminal-sync-toolbar .el-select { width: min(320px, 100%); }
.terminal-sync-toolbar [role="status"] { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.session-group-tools { display: flex; flex-wrap: wrap; gap: 4px; padding: 3px; }
.session-group-tools button { background: var(--nc-bg-panel); color: inherit; border: 1px solid var(--nc-border); border-radius: 4px; }
.session-device-group { display: block; }
.terminal-tabs { display: flex; align-items: stretch; min-width: 0; overflow-x: auto; border-bottom: 1px solid var(--nc-border-code); color: var(--nc-text-code-muted); background: var(--nc-bg-code-header); }
.terminal-tabs > span { align-self: center; padding: 0 12px; font-size: 12px; }
.terminal-tab { display: flex; align-items: center; gap: 7px; height: 35px; padding: 0 10px; border: 0; border-right: 1px solid var(--nc-border-code); color: var(--nc-text-code-success); background: var(--nc-bg-code-header); white-space: nowrap; cursor: pointer; }
.terminal-tab.active { color: var(--nc-text-code); background: color-mix(in srgb, var(--nc-primary) 18%, var(--nc-bg-code-header)); box-shadow: inset 0 -3px 0 var(--nc-primary), inset 0 2px 0 color-mix(in srgb, var(--nc-primary) 55%, transparent); font-weight: 700; }
.terminal-tab.visible { border-bottom: 1px solid var(--nc-border-strong); }
.terminal-tab__select, .terminal-tab__close, .terminal-pane__label { display: inline-flex; align-items: center; gap: 7px; border: 0; padding: 0; color: inherit; background: transparent; cursor: pointer; }
.terminal-tab button:disabled { cursor: wait; }
.terminal-tab small { color: var(--nc-text-code-success); font-size: 9px; }
.terminal-tab__close { opacity: .55; }
.terminal-tab__close:hover { opacity: 1; color: var(--nc-text-code-danger); }

.terminal-grid { display: grid; min-width: 0; min-height: 0; overflow: hidden; background: var(--nc-bg-code); }
.terminal-grid__pane { display: grid; grid-template-rows: 28px minmax(0, 1fr); min-width: 0; min-height: 0; overflow: hidden; }
.terminal-grid__pane.is-primary { grid-column: 1; grid-row: 1; }
.terminal-grid.is-horizontal .terminal-grid__pane.is-secondary { grid-column: 3; grid-row: 1; }
.terminal-grid.is-vertical .terminal-grid__pane.is-secondary { grid-column: 1; grid-row: 3; }
.terminal-grid__pane.is-hidden { display: none; }
.terminal-pane__header { display: flex; align-items: center; gap: 12px; padding: 0 10px; border-bottom: 1px solid var(--nc-border-code); color: var(--nc-text-code-muted); background: var(--nc-bg-code-header); font-size: 11px; }
.terminal-pane__header span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.terminal-pane__header span:nth-child(2) { margin-left: auto; }
.terminal-pane__label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: block; }
.terminal-grid__pane.is-focused { outline: 2px solid var(--nc-primary); outline-offset: -2px; box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--nc-primary) 38%, transparent); }
.terminal-grid__pane.is-focused .terminal-pane__header { background: color-mix(in srgb, var(--nc-primary) 14%, var(--nc-bg-code-header)); box-shadow: inset 5px 0 var(--nc-primary); color: var(--nc-text-code); font-weight: 600; }
.terminal-divider { z-index: 2; padding: 0; border: 0; background: var(--nc-border-strong); }
.terminal-grid.is-horizontal .terminal-divider { grid-column: 2; grid-row: 1; cursor: col-resize; }
.terminal-grid.is-vertical .terminal-divider { grid-column: 1; grid-row: 2; cursor: row-resize; }
.terminal-divider:hover { background: var(--nc-primary); }
.terminal-empty-state { display: grid; place-content: center; justify-items: center; gap: 10px; color: var(--nc-text-code-muted); background: var(--nc-bg-code); }
.terminal-empty-state strong { color: var(--nc-text-code); }
.terminal-empty-state span { font-size: 12px; }

.history-toolbar, .replay-summary { display: flex; align-items: center; gap: 10px; }
.history-toolbar .console-search { flex: 1; margin: 0 0 12px; }
.replay-summary { margin-bottom: 10px; color: var(--nc-text-secondary); font-size: 12px; }
.replay-summary strong { color: var(--nc-text-primary); }

@media (max-width: 1100px) {
  .console-body { grid-template-columns: 230px minmax(0, 1fr); }
  .console-toolbar__summary { display: none; }
}
</style>
