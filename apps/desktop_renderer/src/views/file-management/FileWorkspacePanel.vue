<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { browseFileWorkspace, cancelFileWorkspaceTask, listFileWorkspaceTasks, operateFileWorkspace, uploadFileWorkspace, workspaceFileRequest, type FileRoot, type WorkspaceEntry, type WorkspaceFileTask } from '../../api/fileWorkspace'
import { downloadBackendResource } from '../../platform/runtime'
import { prepareFileDesktopAction } from '../../api/fileManagement'
import { previewWorkspaceFile } from '../../api/fileWorkspace'
import { isFeatureEnabled } from '../../features'
import { t as commonText } from '../../i18n/runtime'
import { usePageQuery } from '../../composables/usePageQuery'
import { createFileManagerTranslator } from './fileManagementI18n'

const t = createFileManagerTranslator()
function createPaneQuery() {
  return usePageQuery(async (key: string, signal) => {
    const [root, id] = JSON.parse(key) as [FileRoot, string]
    return browseFileWorkspace(root, id, signal)
  })
}
const panes = [createPaneQuery(), createPaneQuery()] as const
const roots = ref<[FileRoot, FileRoot]>(['downloads', 'http'])
const selected = ref<[WorkspaceEntry | null, WorkspaceEntry | null]>([null, null])
const openingFolder = ref(false)
const requestedDirectories = ['', '']
const requestedRoots = [...roots.value]
const taskError = ref('')
const search = ref(['', ''])
const filePreview = ref<{ name: string; text: string; truncated: boolean }>()
const previewBusy = ref(false)
const desktopAvailable = Boolean(window.netconsoleDesktop)
const tasks = ref<WorkspaceFileTask[]>([])
const sha = new Map<string, string>()
let timer: ReturnType<typeof setTimeout> | undefined
let disposed = false
const taskPollSignal = new AbortController()

function directory(side: number) { return panes[side]?.data.value }
function visibleEntries(side: number) {
  const text = search.value[side]?.trim().toLocaleLowerCase() || ''
  return (directory(side)?.items || []).filter(entry => entry.name.toLocaleLowerCase().includes(text))
}

async function preview(entry: WorkspaceEntry): Promise<void> {
  if (previewBusy.value) return
  previewBusy.value = true
  try {
    const result = await previewWorkspaceFile(entry.id)
    if (!disposed) filePreview.value = result
  } catch (cause) {
    if (!disposed) ElMessage.error(cause instanceof Error ? cause.message : t('fileOperationFailed'))
  } finally {
    previewBusy.value = false
  }
}
async function browse(side: number, id = '') {
  const pane = panes[side]!
  const root = roots.value[side]!
  if (requestedRoots[side] !== root || requestedDirectories[side] !== id) pane.reset()
  selected.value[side] = null
  requestedRoots[side] = root
  requestedDirectories[side] = id
  await pane.load(JSON.stringify([root, id]))
}

async function refreshTasks() {
  try {
    const result = await listFileWorkspaceTasks(taskPollSignal.signal)
    if (disposed) return
    taskError.value = ''
    for (const task of result.items) {
      const entryId = sha.get(task.task_id)
      if (entryId && task.status === 'COMPLETED' && task.sha256) sha.set(entryId, task.sha256)
    }
    const completed = result.items.some(task => task.status === 'COMPLETED' && tasks.value.find(old => old.task_id === task.task_id)?.status !== 'COMPLETED')
    tasks.value = result.items
    if (completed) {
      const availablePanes = [0, 1].filter(side => !panes[side]?.busy.value && !panes[side]?.error.value)
      await Promise.all(availablePanes.map(side => browse(side, requestedDirectories[side])))
    }
  } catch (cause) {
    if (!disposed) taskError.value = cause instanceof Error ? cause.message : t('loadLocalFailed')
  } finally {
    if (!disposed) timer = setTimeout(refreshTasks, 1000)
  }
}

async function operate(side: number, action: 'copy' | 'move' | 'rename' | 'delete' | 'mkdir' | 'checksum' | 'archive') {
  const entry = selected.value[side]
  const destination = directory(action === 'copy' || action === 'move' ? 1 - side : side)
  try {
    let name = entry?.name || ''
    if (action === 'archive') name += '.zip'
    let expected = ''
    let overwrite = false
    if (action === 'rename' || action === 'mkdir') name = (await ElMessageBox.prompt(t('name'), t(action === 'mkdir' ? 'newDirectory' : 'renameFile'))).value
    if (action === 'delete') {
      if (entry && !entry.directory) {
        const verified = await operateFileWorkspace({ action: 'checksum', source: entry.id })
        sha.set(verified.task_id, entry.id)
        ElMessage.info(t('verifyBeforeDelete'))
        return
      }
      await ElMessageBox.confirm(t('deleteEmptyConfirm'), t('deleteLocal'), { type: 'warning' })
    }
    if ((action === 'copy' || action === 'move') && destination && entry) {
      const collision = destination.items.find(item => item.name.toLocaleLowerCase() === name.toLocaleLowerCase())
      if (collision) {
        if (!sha.has(collision.id)) {
          const task = await operateFileWorkspace({ action: 'checksum', source: collision.id })
          sha.set(task.task_id, collision.id)
          ElMessage.info(t('verifyBeforeOverwrite'))
          return
        }
        expected = sha.get(collision.id)!
        await ElMessageBox.confirm(t('overwriteConfirm'), t('overwrite'), { type: 'warning' })
        overwrite = true
      }
    }
    const task = await operateFileWorkspace({ action, source: entry?.id, destination: destination?.directory_id, name, overwrite, expected_sha256: expected })
    if (action === 'checksum' && entry) sha.set(task.task_id, entry.id)
    tasks.value.unshift(task)
  } catch (cause) {
    if (cause !== 'cancel' && cause !== 'close') ElMessage.error(cause instanceof Error ? cause.message : t('fileOperationFailed'))
  }
}

async function verifiedDelete(task: WorkspaceFileTask) {
  const entryId = sha.get(task.task_id)
  if (!entryId) return
  try {
    await ElMessageBox.confirm(t('deleteFileConfirm'), t('deleteLocal'), { type: 'warning' })
    tasks.value.unshift(await operateFileWorkspace({ action: 'delete', source: entryId, expected_sha256: task.sha256 }))
  } catch (cause) {
    if (cause !== 'cancel' && cause !== 'close') ElMessage.error(cause instanceof Error ? cause.message : t('fileOperationFailed'))
  }
}
async function cancel(task: WorkspaceFileTask) {
  try { await cancelFileWorkspaceTask(task.task_id) }
  catch (cause) { ElMessage.error(cause instanceof Error ? cause.message : t('fileOperationFailed')) }
}
async function download(entry: WorkspaceEntry) {
  try {
    const result = await downloadBackendResource(workspaceFileRequest(entry))
    if (result.status === 'failed') ElMessage.error(result.error || t('downloadFailed'))
  } catch (cause) { ElMessage.error(cause instanceof Error ? cause.message : t('downloadFailed')) }
}

async function openFolder(side: number): Promise<void> {
  const entryId = directory(side)?.directory_id
  const desktop = window.netconsoleDesktop
  if (!entryId || !desktop || openingFolder.value) return
  openingFolder.value = true
  try {
    const action = await prepareFileDesktopAction('open_workspace_dir', { local_entry_id: entryId })
    if (disposed || directory(side)?.directory_id !== entryId) return
    const result = await desktop.executeFileDesktopAction(action.action_ref)
    if (!result.success) ElMessage.error(result.error || t('openFolderFailed'))
  } catch (cause) {
    if (!disposed) ElMessage.error(cause instanceof Error ? cause.message : t('openFolderFailed'))
  } finally {
    openingFolder.value = false
  }
}
async function upload(side: number, event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  const destination = directory(side)?.directory_id
  input.value = ''
  if (!destination || !files.length) return
  try {
    for (const file of files) tasks.value.unshift(await uploadFileWorkspace(destination, file))
  } catch (cause) { ElMessage.error(cause instanceof Error ? cause.message : t('uploadFailed')) }
}

onMounted(() => { void browse(0); void browse(1); void refreshTasks() })
onBeforeUnmount(() => { disposed = true; taskPollSignal.abort(); if (timer) clearTimeout(timer) })
</script>

<template>
  <section class="workspace-file-panel">
    <div class="workspace-file-panes">
      <section v-for="side in [0, 1]" :key="side" class="workspace-file-pane">
        <header>
          <el-select v-model="roots[side]" :aria-label="t('fileRoot')" @change="browse(side)">
            <el-option v-for="root in (['downloads', 'tftp', 'ftp', 'http', 'https'] as const)" :key="root" :value="root" :label="root === 'downloads' ? t('localFiles') : root.toUpperCase()" />
          </el-select>
          <el-button :disabled="!directory(side)?.parent_id" @click="browse(side, directory(side)?.parent_id)">{{ t('up') }}</el-button>
          <el-button :loading="panes[side]?.busy.value" @click="browse(side, requestedDirectories[side])">{{ t('refresh') }}</el-button>
          <el-button v-if="desktopAvailable && isFeatureEnabled('capability.file_management.desktop_actions')" :disabled="!directory(side) || panes[side]?.busy.value || openingFolder" @click="openFolder(side)">{{ t('openFolder') }}</el-button>
        </header>
        <div class="workspace-location">
          <strong>{{ directory(side)?.label === '.' ? t('fileRoot') : directory(side)?.label }}</strong>
          <el-tag v-if="directory(side) && !directory(side)?.writable" size="small" type="info">{{ t('readOnly') }}</el-tag>
        </div>
        <el-input v-model="search[side]" clearable :placeholder="t('filter')" :aria-label="t('filter')" @input="selected[side] = null" />
        <div v-if="panes[side]?.error.value" role="alert">
          {{ t('loadLocalFailed') }}
          <el-button link type="primary" @click="browse(side, requestedDirectories[side])">{{ commonText('common.retry', '重试') }}</el-button>
        </div>
        <div class="workspace-file-actions">
          <el-button :disabled="!selected[side]" @click="operate(side, 'checksum')">SHA-256</el-button>
          <el-button :disabled="!selected[side] || selected[side]?.directory" @click="selected[side] && download(selected[side]!)">{{ t('saveFile') }}</el-button>
          <el-button :disabled="!selected[side] || selected[side]?.directory" :loading="previewBusy" @click="selected[side] && preview(selected[side]!)">{{ t('previewFile') }}</el-button>
          <template v-if="isFeatureEnabled('capability.file_management.local_write')">
            <label v-if="directory(side)?.writable">{{ t('uploadSelectedLocal') }}<input type="file" multiple @change="upload(side, $event)" /></label>
            <el-button :disabled="!selected[side] || !directory(1-side)?.writable" @click="operate(side, 'copy')">{{ t('copyLocal') }}</el-button>
            <el-button :disabled="!selected[side] || !directory(side)?.writable || !directory(1-side)?.writable" @click="operate(side, 'move')">{{ t('moveLocal') }}</el-button>
            <el-button :disabled="!selected[side] || !directory(side)?.writable" @click="operate(side, 'rename')">{{ t('renameFile') }}</el-button>
            <el-button :disabled="!directory(side)?.writable" @click="operate(side, 'mkdir')">{{ t('newDirectory') }}</el-button>
            <el-button :disabled="!selected[side] || !directory(side)?.writable" @click="operate(side, 'archive')">{{ t('archiveZip') }}</el-button>
            <el-button type="danger" :disabled="!selected[side] || !directory(side)?.writable" @click="operate(side, 'delete')">{{ t('deleteLocal') }}</el-button>
          </template>
        </div>
        <el-skeleton v-if="panes[side]?.initialLoading.value" :rows="5" :aria-label="t('localFiles')" />
        <el-table v-else :aria-busy="panes[side]?.busy.value" :data="visibleEntries(side)" height="100%" highlight-current-row @current-change="selected[side] = $event" @row-dblclick="(row: WorkspaceEntry) => row.directory ? browse(side, row.id) : preview(row)">
          <el-table-column prop="name" :label="t('name')" min-width="130" sortable show-overflow-tooltip />
          <el-table-column prop="size" :label="t('size')" width="110" sortable />
          <el-table-column prop="mode" :label="t('permissions')" width="110" />
        </el-table>
      </section>
    </div>
    <section class="workspace-file-tasks">
      <el-alert v-if="taskError" :title="taskError" type="error" :closable="false" />
      <article v-for="task in tasks" :key="task.task_id">
        <router-link :to="{ name: 'tasks', query: { task_id: task.task_id } }">{{ task.action }} · {{ task.status }}</router-link>
        <el-progress :percentage="task.total ? Math.min(100, task.current / task.total * 100) : task.status === 'COMPLETED' ? 100 : 0" />
        <span v-if="task.error">{{ task.error }}</span>
        <code v-if="task.sha256">{{ task.sha256 }}</code>
        <el-button v-if="['WAITING', 'RUNNING'].includes(task.status)" @click="cancel(task)">{{ t('cancelOperation') }}</el-button>
        <el-button v-if="task.action === 'checksum' && task.sha256 && sha.has(task.task_id)" @click="verifiedDelete(task)">{{ t('deleteVerified') }}</el-button>
      </article>
    </section>
    <el-dialog :model-value="Boolean(filePreview)" :title="filePreview?.name" @close="filePreview = undefined">
      <el-alert v-if="filePreview?.truncated" :title="t('previewTruncated')" :closable="false" />
      <pre class="file-preview">{{ filePreview?.text }}</pre>
    </el-dialog>
  </section>
</template>

<style scoped>
.workspace-location { display: flex; align-items: center; gap: 8px; min-width: 0; overflow-wrap: anywhere; }
.file-preview { max-height: 55vh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.workspace-file-panel { display: flex; flex-direction: column; gap: 12px; min-height: 0; height: 100%; }
.workspace-file-panes { display: grid; grid-template-columns: minmax(0,1fr) minmax(0,1fr); gap: 12px; flex: 1; min-height: 400px; }
.workspace-file-pane { display: flex; flex-direction: column; gap: 8px; min-height: 0; overflow: hidden; }
header, .workspace-file-actions { display: flex; flex-wrap: wrap; gap: 6px; }
header .el-select { width: 160px; }
.workspace-file-tasks { max-height: 210px; overflow: auto; }
.workspace-file-tasks article { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 6px; }
.workspace-file-tasks .el-progress { width: 160px; }
code { overflow-wrap: anywhere; }
@media(max-width:760px) { .workspace-file-panes { grid-template-columns: 1fr; min-height: 700px; } }
</style>
