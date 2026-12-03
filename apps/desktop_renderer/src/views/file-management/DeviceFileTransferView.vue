<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Clock, Expand, Fold, FolderOpened, InfoFilled, Monitor, Search } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'

import { listFileDownloads, listRemoteDevices } from '../../api/fileManagement'
import { isFeatureEnabled } from '../../features'
import { activeSiteContext } from '../../stores/siteContext'
import { loadUiPreference, observeUiPreference, readUiPreference, saveUiPreference } from '../../platform/uiPreferences'
import type { FileDownloadTask, FileRemoteDevice, LocalFileEntry } from '../../types/fileManagement'
import ContextPanel from '../../components/workspace/ContextPanel.vue'
import DevicePaneDivider from '../devices/DevicePaneDivider.vue'
import DeviceSftpTransferView from './DeviceSftpTransferView.vue'
import FileManagementView from './FileManagementView.vue'
import FileManagerWorkspaceView from './FileManagerWorkspaceView.vue'

type FileWorkspaceView = 'sftp' | 'local' | 'downloads'

const route = useRoute()
const router = useRouter()
const siteId = computed(() => activeSiteContext.value?.siteId || '')
const canTransfer = computed(() => isFeatureEnabled('capability.file_management.remote'))
const remoteDevices = ref<FileRemoteDevice[]>([])
const remoteDevicesLoading = ref(false)
const remoteDevicesError = ref('')
const selectedDeviceId = ref('')
const selectedGroupKey = ref('all')
const selectedLocalFile = ref<LocalFileEntry>()
const detailMode = ref<'open' | 'compact' | 'closed'>('closed')
const transferTasks = ref<FileDownloadTask[]>([])
const tasksLoading = ref(false)
const tasksError = ref('')
const resourceSearch = ref('')
const layoutKey = 'file-management.layout:v1' as const
const initialLayout = readUiPreference(layoutKey, { resourceWidth: 204, detailWidth: 420, resourceCollapsed: false })
const resourceWidth = ref(Math.min(320, Math.max(176, Number(initialLayout.resourceWidth) || 204)))
const detailWidth = ref(Math.min(720, Math.max(320, Number(initialLayout.detailWidth) || 420)))
const resourceCollapsed = ref(Boolean(initialLayout.resourceCollapsed))
const resourceWidthPreview = ref<number | null>(null)
const detailWidthPreview = ref<number | null>(null)
let layoutEdited = false
let stopObservingLayout: (() => void) | undefined
let deviceLoadGeneration = 0
let taskLoadGeneration = 0

const supportedDevices = computed(() => remoteDevices.value.filter(device => device.file_download_supported !== false))
const filteredDevices = computed(() => {
  const query = resourceSearch.value.trim().toLocaleLowerCase('zh-CN')
  if (!query) return supportedDevices.value
  return supportedDevices.value.filter(device => [device.name, device.address, device.group_name, device.device_type]
    .some(value => String(value || '').toLocaleLowerCase('zh-CN').includes(query)))
})
const deviceGroups = computed(() => {
  const grouped = new Map<string, { key: string; name: string; devices: FileRemoteDevice[] }>()
  for (const device of filteredDevices.value) {
    const key = device.group_id == null ? 'ungrouped' : `group:${device.group_id}`
    const group = grouped.get(key) || { key, name: device.group_name || '未分组', devices: [] }
    group.devices.push(device)
    grouped.set(key, group)
  }
  return [...grouped.values()]
    .map(group => ({ ...group, devices: [...group.devices].sort((a, b) => a.name.localeCompare(b.name, 'zh-CN')) }))
    .sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
})
const visibleDevices = computed(() => selectedGroupKey.value === 'all'
  ? filteredDevices.value
  : deviceGroups.value.find(group => group.key === selectedGroupKey.value)?.devices || [])
const selectedDevice = computed(() => supportedDevices.value.find(device => device.device_id === selectedDeviceId.value))
const view = computed<FileWorkspaceView>(() => {
  if (!canTransfer.value) return route.query.view === 'local' ? 'local' : 'downloads'
  if (route.query.view === 'local' || route.query.view === 'downloads') return route.query.view
  return 'sftp'
})

function isActiveFileManagerRoute(): boolean {
  return route.name === 'device-file-manager'
}

function changeView(value: FileWorkspaceView): void {
  if (value === 'sftp' && !canTransfer.value) return
  if (!isActiveFileManagerRoute()) return
  void router.replace({ query: { ...route.query, view: value } })
}

function selectDevice(deviceId: string): void {
  if (selectedDeviceId.value === deviceId && route.query.device_uuid === deviceId && route.query.view === 'sftp') return
  selectedDeviceId.value = deviceId
  selectedLocalFile.value = undefined
  if (!isActiveFileManagerRoute()) return
  void router.replace({ query: { ...route.query, view: 'sftp', device_uuid: deviceId } })
}

async function loadRemoteDeviceResources(): Promise<void> {
  const request = ++deviceLoadGeneration
  remoteDevicesLoading.value = true
  remoteDevicesError.value = ''
  try {
    const devices = await listRemoteDevices()
    if (request !== deviceLoadGeneration) return
    remoteDevices.value = devices
    const requested = typeof route.query.device_uuid === 'string' ? route.query.device_uuid : ''
    selectedDeviceId.value = supportedDevices.value.some(device => device.device_id === requested) ? requested : ''
  } catch (cause) {
    if (request === deviceLoadGeneration) remoteDevicesError.value = cause instanceof Error ? cause.message : '设备资源读取失败'
  } finally {
    if (request === deviceLoadGeneration) remoteDevicesLoading.value = false
  }
}

async function loadTransferTasks(): Promise<void> {
  const request = ++taskLoadGeneration
  tasksLoading.value = true
  tasksError.value = ''
  try {
    const tasks = await listFileDownloads(siteId.value, 20)
    if (request === taskLoadGeneration) transferTasks.value = tasks
  } catch (cause) {
    if (request === taskLoadGeneration) tasksError.value = cause instanceof Error ? cause.message : '传输任务读取失败'
  } finally {
    if (request === taskLoadGeneration) tasksLoading.value = false
  }
}

function setDetailMode(mode: 'open' | 'compact' | 'closed'): void {
  detailMode.value = mode
  if (mode === 'open') void loadTransferTasks()
}

function applyLayout(value: unknown): void {
  const stored = value && typeof value === 'object' ? value as Record<string, unknown> : {}
  resourceWidth.value = Math.min(320, Math.max(176, Number(stored.resourceWidth) || 204))
  detailWidth.value = Math.min(720, Math.max(320, Number(stored.detailWidth) || 420))
  resourceCollapsed.value = Boolean(stored.resourceCollapsed)
}

function persistLayout(patch: Partial<{ resourceWidth: number; detailWidth: number; resourceCollapsed: boolean }>): void {
  layoutEdited = true
  const value = {
    resourceWidth: patch.resourceWidth ?? resourceWidth.value,
    detailWidth: patch.detailWidth ?? detailWidth.value,
    resourceCollapsed: patch.resourceCollapsed ?? resourceCollapsed.value,
  }
  applyLayout(value)
  void saveUiPreference(layoutKey, value).catch(() => undefined)
}

onMounted(async () => {
  stopObservingLayout = observeUiPreference(layoutKey, value => {
    layoutEdited = true
    applyLayout(value)
  })
  const stored = await loadUiPreference(layoutKey, initialLayout)
  if (!layoutEdited) applyLayout(stored)
})
onBeforeUnmount(() => stopObservingLayout?.())

watch([siteId, canTransfer], () => {
  deviceLoadGeneration++
  taskLoadGeneration++
  remoteDevices.value = []
  transferTasks.value = []
  selectedDeviceId.value = ''
  selectedGroupKey.value = 'all'
  selectedLocalFile.value = undefined
  detailMode.value = 'closed'
  if (siteId.value && canTransfer.value) void loadRemoteDeviceResources()
}, { immediate: true })

watch(() => route.query.device_uuid, value => {
  if (!isActiveFileManagerRoute()) return
  if (typeof value === 'string' && supportedDevices.value.some(device => device.device_id === value)) selectedDeviceId.value = value
})
</script>

<template>
  <section class="file-management-workbench" :style="{ '--file-resource-width': `${resourceWidthPreview ?? resourceWidth}px`, '--file-detail-width': `${detailWidthPreview ?? detailWidth}px` }">
    <aside id="file-resource-pane" class="file-resource-nav" :class="{ 'is-collapsed': resourceCollapsed }" aria-label="文件管理资源">
      <header><h1 v-if="!resourceCollapsed">文件管理</h1><el-button link :icon="resourceCollapsed ? Expand : Fold" :aria-label="resourceCollapsed ? '展开文件资源栏' : '折叠文件资源栏'" @click="persistLayout({ resourceCollapsed: !resourceCollapsed })" /></header>
      <button v-if="canTransfer" type="button" :class="{ active: view === 'sftp' }" @click="changeView('sftp')">
        <el-icon><Monitor /></el-icon><span v-if="!resourceCollapsed">设备文件</span>
      </button>
      <button type="button" :class="{ active: view === 'local' }" @click="changeView('local')">
        <el-icon><FolderOpened /></el-icon><span v-if="!resourceCollapsed">本地文件</span>
      </button>
      <button type="button" :class="{ active: view === 'downloads' }" @click="changeView('downloads')">
        <el-icon><Clock /></el-icon><span v-if="!resourceCollapsed">传输记录</span>
      </button>
      <template v-if="view === 'sftp' && canTransfer && !resourceCollapsed">
        <div class="resource-divider" />
        <div class="resource-heading"><span>设备分组</span><small>{{ supportedDevices.length }}</small></div>
        <el-input v-model="resourceSearch" class="resource-search" clearable :prefix-icon="Search" placeholder="搜索分组、设备或 IP" aria-label="搜索文件资源" />
        <div v-if="remoteDevicesError" class="resource-error" role="alert">{{ remoteDevicesError }}</div>
        <div v-if="remoteDevicesLoading" class="resource-loading">正在读取设备…</div>
        <div v-else class="device-resource-tree">
          <button type="button" :class="{ active: selectedGroupKey === 'all' }" @click="selectedGroupKey = 'all'">
            <span>全部设备</span><small>{{ supportedDevices.length }}</small>
          </button>
          <button v-for="group in deviceGroups" :key="group.key" type="button" :class="{ active: selectedGroupKey === group.key }" @click="selectedGroupKey = group.key">
            <span>{{ group.name }}</span><small>{{ group.devices.length }}</small>
          </button>
          <div class="resource-heading device-heading"><span>设备</span><small>{{ visibleDevices.length }}</small></div>
          <button v-for="device in visibleDevices" :key="device.device_id" type="button" class="device-resource" :class="{ active: selectedDeviceId === device.device_id }" @click="selectDevice(device.device_id)">
            <span>{{ device.name }}</span><small>{{ device.address }} · {{ device.device_type || '设备' }}</small>
          </button>
          <p v-if="!visibleDevices.length" class="resource-empty">当前分组没有支持文件操作的设备</p>
        </div>
      </template>
      <button type="button" class="detail-entry" :class="{ active: detailMode !== 'closed' }" @click="setDetailMode(detailMode === 'closed' ? 'open' : 'closed')">
        <el-icon><InfoFilled /></el-icon><span v-if="!resourceCollapsed">详情与任务</span>
      </button>
    </aside>
    <DevicePaneDivider v-if="!resourceCollapsed" label="调整文件资源栏宽度" controls="file-resource-pane" side="left" :width="resourceWidthPreview ?? resourceWidth" :min="176" :max="320" @preview="resourceWidthPreview = $event" @resize="persistLayout({ resourceWidth: $event ?? 204 })" />

    <main class="file-workspace">
      <DeviceSftpTransferView v-if="view === 'sftp'" :remote-devices="remoteDevices" :requested-device-id="selectedDeviceId"
        @device-selected="selectDevice" @local-file-selected="selectedLocalFile = $event" />
      <FileManagerWorkspaceView v-else-if="view === 'local'" />
      <FileManagementView v-else />
    </main>

    <div v-if="detailMode !== 'closed'" class="file-detail-drawer" :class="{ compact: detailMode === 'compact' }">
      <DevicePaneDivider v-if="detailMode === 'open'" label="调整文件详情宽度" controls="file-detail-panel" side="right" :width="detailWidthPreview ?? detailWidth" :min="320" :max="720" @preview="detailWidthPreview = $event" @resize="persistLayout({ detailWidth: $event ?? 420 })" />
      <ContextPanel id="file-detail-panel" class="file-detail-panel" title="文件详情与传输任务" kind="task" :mode="detailMode" @update:mode="setDetailMode">
      <div class="file-detail-content">
        <section>
          <h2>当前设备</h2>
          <dl v-if="selectedDevice">
            <dt>名称</dt><dd>{{ selectedDevice.name }}</dd>
            <dt>管理 IP</dt><dd>{{ selectedDevice.address || '—' }}</dd>
            <dt>分组</dt><dd>{{ selectedDevice.group_name || '未分组' }}</dd>
            <dt>类型</dt><dd>{{ selectedDevice.device_type || '—' }}</dd>
          </dl>
          <p v-else>尚未选择设备</p>
        </section>
        <section>
          <h2>选中文件</h2>
          <dl v-if="selectedLocalFile">
            <dt>名称</dt><dd>{{ selectedLocalFile.name }}</dd>
            <dt>类型</dt><dd>{{ selectedLocalFile.file_type || '—' }}</dd>
            <dt>大小</dt><dd>{{ selectedLocalFile.size_bytes ?? '—' }}</dd>
            <dt>修改时间</dt><dd>{{ selectedLocalFile.modified_at || '—' }}</dd>
          </dl>
          <p v-else>尚未选择本地文件</p>
        </section>
        <section>
          <header class="task-heading"><h2>最近传输</h2><el-button link :loading="tasksLoading" @click="loadTransferTasks">刷新</el-button></header>
          <el-alert v-if="tasksError" type="error" :title="tasksError" :closable="false" />
          <div v-else-if="transferTasks.length" class="transfer-task-list">
            <article v-for="task in transferTasks" :key="task.task_id">
              <div><strong>{{ task.remote_name || task.result?.name || task.task_id }}</strong><el-tag size="small">{{ task.status }}</el-tag></div>
              <span>{{ task.device_name || '本地任务' }} · {{ task.progress }}%</span>
              <p v-if="task.message || task.retry_reason">{{ task.message || task.retry_reason }}</p>
            </article>
          </div>
          <p v-else-if="!tasksLoading">暂无传输任务</p>
        </section>
      </div>
      </ContextPanel>
    </div>
  </section>
</template>

<style scoped>
.file-management-workbench {
  position: relative;
  display: flex;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}
.file-resource-nav {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  gap: 4px;
  padding: var(--nc-space-3) var(--nc-space-2);
  border-right: 1px solid var(--nc-divider);
  background: var(--nc-bg-elevated);
  overflow: hidden;
  flex: 0 0 var(--file-resource-width);
}
.file-resource-nav.is-collapsed { flex-basis: 44px; padding-inline: 4px; }
.file-resource-nav header { display: flex; align-items: center; justify-content: space-between; min-height: 30px; padding: 0 8px var(--nc-space-2); }
.file-resource-nav.is-collapsed header { justify-content: center; padding-inline: 0; }
.file-resource-nav h1 { margin: 0; font-size: var(--nc-font-size-title); white-space: nowrap; }
.file-resource-nav button {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  min-height: 36px;
  border: 1px solid transparent;
  border-radius: var(--nc-radius-sm);
  padding: 0 10px;
  background: transparent;
  color: var(--nc-text-secondary);
  cursor: pointer;
  text-align: left;
}
.file-resource-nav button:hover { background: var(--nc-bg-hover); color: var(--nc-text-primary); }
.file-resource-nav button.active {
  border-color: color-mix(in srgb, var(--nc-primary) 32%, transparent);
  background: color-mix(in srgb, var(--nc-primary) 14%, transparent);
  color: var(--nc-primary);
}
.file-resource-nav.is-collapsed > button { justify-content: center; padding-inline: 0; }
.resource-search { margin: 0 6px 6px; width: calc(100% - 12px); }
.resource-divider { height: 1px; margin: var(--nc-space-2) 8px; background: var(--nc-divider); }
.resource-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 5px 10px; color: var(--nc-text-secondary); font-size: var(--nc-font-size-sm); }
.resource-heading small { font-size: 11px; }
.device-resource-tree { min-height: 0; overflow-y: auto; }
.device-resource-tree button { min-height: 32px; }
.device-resource-tree button small { margin-left: auto; color: var(--nc-text-secondary); font-size: 11px; }
.device-resource { height: auto; align-items: flex-start !important; flex-direction: column; gap: 2px !important; padding-block: 7px !important; }
.device-resource small { width: 100%; margin: 0 !important; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.device-heading { margin-top: 5px; border-top: 1px solid var(--nc-divider); }
.resource-error { margin: 4px 8px; color: var(--nc-danger); font-size: 12px; overflow-wrap: anywhere; }
.resource-loading, .resource-empty { margin: 8px 10px; color: var(--nc-text-secondary); font-size: 12px; }
.detail-entry { margin-top: auto; flex: none; }
.file-workspace { flex: 1 1 auto; min-width: 0; min-height: 0; overflow: hidden; }
.file-workspace > * { width: 100%; height: 100%; }
.file-detail-drawer { position: absolute; inset-block: 0; inset-inline-end: 0; z-index: 12; display: flex; width: min(calc(var(--file-detail-width) + 8px), calc(100% - 56px)); filter: drop-shadow(-10px 0 18px rgb(0 0 0 / 24%)); }
.file-detail-drawer.compact { width: 44px; }
.file-detail-panel { flex: 1 1 auto; min-width: 0; box-shadow: var(--nc-shadow-floating); }
.file-detail-content { display: grid; gap: var(--nc-space-3); padding: var(--nc-space-3); }
.file-detail-content section + section { padding-top: var(--nc-space-3); border-top: 1px solid var(--nc-divider); }
.file-detail-content h2 { margin: 0 0 8px; font-size: var(--nc-font-size-base); }
.file-detail-content p { margin: 5px 0 0; color: var(--nc-text-secondary); font-size: 12px; overflow-wrap: anywhere; }
.file-detail-content dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 12px; margin: 0; font-size: 12px; }
.file-detail-content dt { color: var(--nc-text-secondary); }
.file-detail-content dd { min-width: 0; margin: 0; overflow-wrap: anywhere; }
.task-heading, .transfer-task-list article > div { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.transfer-task-list { display: grid; gap: 8px; }
.transfer-task-list article { padding: 8px; border: 1px solid var(--nc-divider); border-radius: var(--nc-radius-sm); }
.transfer-task-list article span { display: block; margin-top: 4px; color: var(--nc-text-secondary); font-size: 11px; }
@media (max-width: 860px) {
  .file-resource-nav:not(.is-collapsed) { flex-basis: min(var(--file-resource-width), 176px); }
}
</style>
