<script setup lang="ts">
import { activeSiteContext } from '../../stores/siteContext'
import { computed, ref, watch } from 'vue'

import { t } from '../../i18n/runtime'
import { listDeviceGroups, listDevices } from '../../api/deviceManagement'
import {
  deviceTaskLabels, getCommandTemplateVersions, listCommandTemplates, previewCommandTemplate,
  previewSavedTemplate, saveCommandTemplate, startDeviceTask, preflightDeviceTask, getDeviceTaskResult,
  type DeviceTaskPayload, type DeviceTaskPreflight, listTaskOrganizations, getDeviceTaskCapabilities,
  type CommandPreview, type CommandTemplate, type DeviceTaskKind, type SavedTemplate,
  type SavedTemplateDefinition, type SavedTemplatePreview, type TargetGroup,
} from '../../api/deviceOperations'
import type { DeviceGroup, DeviceListItem } from '../../types/deviceManagement'
import { isFeatureEnabled } from '../../features'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{ initialDeviceUuid?: string; initialKind?: DeviceTaskKind }>()
const emit = defineEmits<{ submitted: [id: string]; scheduled: [] }>()
const step = ref(0)
const stepLabels = ['任务类型', '目标设备', '执行参数', '确认计划']
const scheduledAt = ref('')
const upgradeLabEnabled = ref(false)
const deploymentEnabled = ref(false)
const fitApTasks = ref<DeviceTaskKind[]>()
const configCollectionEnabled = computed(() => isFeatureEnabled('capability.config_collection.fetch'))
const kinds = computed(() => Object.entries(deviceTaskLabels).filter(
  ([value]) => {
    if (fitApOnly.value && fitApTasks.value && !fitApTasks.value.includes(value as DeviceTaskKind)) return false
    if (value === 'configuration') return false
    if (value === 'upgrade_lab') return upgradeLabEnabled.value
    if (value === 'config_deploy_preview') return false
    if (value === 'config_deploy') return deploymentEnabled.value && isFeatureEnabled('capability.config_collection.export')
    if (value === 'backup') return configCollectionEnabled.value
    if (value === 'health') return isFeatureEnabled('capability.devices.collect')
    if (value === 'config_preview' || value === 'config_generate') return isFeatureEnabled('capability.config_collection.export')
    if (value === 'config_diff') return isFeatureEnabled('capability.config_collection.diff') && isFeatureEnabled('capability.config_collection.export')
    return true
  },
))
const kind = ref<DeviceTaskKind>(props.initialKind ?? (configCollectionEnabled.value ? 'backup' : 'diagnostic'))
const kindAvailable = computed(() => kinds.value.some(([value]) => value === kind.value))
const snapshotTask = computed(() => ['config_diff', 'config_preview'].includes(kind.value))
const configTemplateTask = computed(() => kind.value === 'config_generate' || kind.value === 'config_deploy')
const deployment = ref<{ taskId: string; diff: string }>()
const immediateTask = computed(() => snapshotTask.value || ['health', 'config_generate', 'config_deploy', 'upgrade_lab'].includes(kind.value))
const scope = ref<'devices' | 'group' | 'organization'>('devices')
const organizations = ref<{ uid: string; name: string; parent_uid: string }[]>([])
const organizationUid = ref('')
const concurrency = ref(4)
const commandTimeout = ref(40)
const targets = ref<string[]>(props.initialDeviceUuid ? [props.initialDeviceUuid] : [])
const targetGroup = ref<TargetGroup | null>(null)
const deviceGroupFilter = ref('')
const deviceType = ref('')
let deviceSearch = ''
const devices = ref<DeviceListItem[]>([])
const fitApOnly = computed(() => scope.value === 'devices' && targets.value.length > 0
  && targets.value.every((id) => devices.value.some((device) => device.device_uuid === id
    && device.vendor_key === 'h3c' && device.device_type === 'FIT-AP')))
watch(kinds, (available) => {
  if (!props.initialKind && !available.some(([value]) => value === kind.value) && available.length) {
    kind.value = available[0][0] as DeviceTaskKind
  }
})
const groups = ref<DeviceGroup[]>([])
const labels = new Map<string, DeviceListItem>()
const exampleSource = 'display transceiver diagnosis interface {{ interface }}'
const exampleSchema = '{ "interface": { "type": "interface" } }'
const exampleValues = '{ "interface": "GigabitEthernet1/0/1" }'
const source = ref(exampleSource)
const schema = ref(exampleSchema)
const values = ref(exampleValues)
const preview = ref<CommandPreview>()
const savedPreview = ref<SavedTemplatePreview>()
const savedTemplates = ref<SavedTemplate[]>([])
const currentTemplateId = ref('')
const currentTemplate = computed(() => savedTemplates.value.find((item) => item.template_id === currentTemplateId.value))
const templateVersions = ref<SavedTemplate[]>([])
const templateName = ref('')
const templateCategory = ref('自定义')
const templateCommandType = ref<CommandPreview['risk']>('read_only')
const templateRoles = ref<string[]>([])
const templateEnabled = ref(true)
const waiting = ref(false)
const loadingDevices = ref(false)
const error = ref('')
let queryGeneration = 0
let previewGeneration = 0
let templateGeneration = 0

const configurationPreview = computed(() => preview.value?.risk === 'configuration_change')
const commandPreviewReady = computed(() => preview.value?.risk === 'read_only' && (!currentTemplate.value || Boolean(savedPreview.value)))
const draftChanged = computed(() => {
  const current = currentTemplate.value
  if (!current) return false
  try {
    const { template_id: _id, version: _version, updated_at: _updated, ...definition } = current
    return JSON.stringify(templateDefinition()) !== JSON.stringify(definition)
  } catch {
    return true
  }
})
const dialogSite = ref('')
const preflight = ref<DeviceTaskPreflight>()
const hasTarget = computed(() => {
  if (snapshotTask.value) return scope.value === 'devices' && targets.value.length === 1
  if (scope.value === 'devices') return targets.value.length > 0
  return scope.value === 'group' ? targetGroup.value !== null : Boolean(organizationUid.value)
})
const canSubmit = computed(() =>
  !waiting.value && Boolean(dialogSite.value) && dialogSite.value === activeSiteContext.value?.siteId
  && kindAvailable.value && hasTarget.value
  && (kind.value !== 'custom' || commandPreviewReady.value)
  && (!configTemplateTask.value || savedPreview.value?.risk === 'configuration_change'),
)
const canAdvance = computed(() => [kindAvailable.value, hasTarget.value, canSubmit.value][step.value])
const scopeLabel = computed(() => {
  if (scope.value === 'organization') return organizations.value.find(item => item.uid === organizationUid.value)?.name
  if (scope.value === 'group') {
    if (targetGroup.value === 'all') return '当前局点全部设备'
    if (targetGroup.value === 'ungrouped') return '未分组'
    return groups.value.find(group => group.id === targetGroup.value)?.name
  }
  return `${targets.value.length} 台设备`
})

function template(): CommandTemplate {
  return { source: source.value, schema_fields: JSON.parse(schema.value), values: JSON.parse(values.value) }
}

function templateDefinition(): SavedTemplateDefinition {
  return {
    name: templateName.value, category: templateCategory.value,
    source: source.value, schema_fields: JSON.parse(schema.value),
    vendor: 'h3c', platform: 'comware', device_roles: templateRoles.value,
    command_type: templateCommandType.value, enabled: templateEnabled.value,
  }
}

function fillTemplate(record: SavedTemplate): void {
  templateName.value = record.name
  templateCategory.value = record.category
  source.value = record.source
  schema.value = JSON.stringify(record.schema_fields, null, 2)
  templateCommandType.value = record.command_type
  templateRoles.value = [...record.device_roles]
  templateEnabled.value = record.enabled
}

async function pickSaved(id: string, resetValues = true): Promise<void> {
  const generation = ++templateGeneration
  templateVersions.value = []
  error.value = ''
  deployment.value = undefined
  preflight.value = undefined
  previewGeneration += 1
  preview.value = undefined
  savedPreview.value = undefined
  const record = savedTemplates.value.find((item) => item.template_id === id)
  if (!record) {
    source.value = exampleSource
    schema.value = exampleSchema
    values.value = exampleValues
    templateName.value = ''
    templateCategory.value = '自定义'
    templateCommandType.value = 'read_only'
    templateRoles.value = []
    templateEnabled.value = true
    return
  }
  fillTemplate(record)
  if (resetValues) {
    const defaults = Object.entries(record.schema_fields)
      .filter(([, field]) => field.default !== undefined && field.default !== null)
      .map(([name, field]) => [name, field.default])
    values.value = JSON.stringify(Object.fromEntries(defaults), null, 2)
  }
  try {
    const history = await getCommandTemplateVersions(record.template_id)
    if (generation === templateGeneration) templateVersions.value = history
  } catch (cause) {
    if (generation === templateGeneration) fail(cause)
  }
}

async function saveTemplate(copy: boolean): Promise<void> {
  waiting.value = true
  error.value = ''
  try {
    const definition = templateDefinition()
    if (copy) definition.name += '（副本）'
    if (configTemplateTask.value) definition.command_type = 'configuration_change'
    const saved = await saveCommandTemplate(definition, copy ? undefined : currentTemplate.value, configTemplateTask.value)
    savedTemplates.value = [saved, ...savedTemplates.value.filter((item) => item.template_id !== saved.template_id)]
    currentTemplateId.value = saved.template_id
    await pickSaved(saved.template_id, false)
  } catch (cause) {
    fail(cause)
  } finally {
    waiting.value = false
  }
}

function fail(cause: unknown): void {
  error.value = cause instanceof Error ? cause.message : '设备任务操作失败'
}

async function searchDevices(search = ''): Promise<void> {
  deviceSearch = search
  const generation = ++queryGeneration
  loadingDevices.value = true
  try {
    const page = await listDevices({
      search, vendor: 'H3C', page: 1, page_size: 50,
      ...(deviceType.value ? { device_type: deviceType.value } : {}),
      ...(deviceGroupFilter.value ? { group_values: [deviceGroupFilter.value] } : {}),
    })
    if (generation !== queryGeneration) return
    page.items.forEach((device) => labels.set(device.device_uuid, device))
    devices.value = Array.from(new Set([
      ...targets.value.map((id) => labels.get(id)).filter((item): item is DeviceListItem => Boolean(item)),
      ...page.items,
    ]))
  } catch (cause) {
    if (generation === queryGeneration) fail(cause)
  } finally {
    if (generation === queryGeneration) loadingDevices.value = false
  }
}

async function render(): Promise<void> {
  const generation = ++previewGeneration
  waiting.value = true
  error.value = ''
  preview.value = undefined
  savedPreview.value = undefined
  try {
    const current = currentTemplate.value
    if (current) {
      if (draftChanged.value) throw new Error('模板已编辑，请保存新版本后预览')
      const result = await previewSavedTemplate({
        template_id: current.template_id, version: current.version, values: JSON.parse(values.value),
      })
      if (generation === previewGeneration) {
        preview.value = result
        savedPreview.value = result
      }
    } else {
      const result = await previewCommandTemplate(template())
      if (generation === previewGeneration) preview.value = result
    }
  } catch (cause) {
    if (generation === previewGeneration) fail(cause)
  } finally {
    waiting.value = false
  }
}

function taskPayload(): DeviceTaskPayload {
  const chosen = savedPreview.value
  return {
      kind: kind.value,
      device_uuids: scope.value === 'devices' ? targets.value : [],
      group_id: scope.value === 'group' ? targetGroup.value : null,
      organization_uid: scope.value === 'organization' ? organizationUid.value : null,
      concurrency: concurrency.value,
      command_timeout: commandTimeout.value,
      scheduled_at: !immediateTask.value && scheduledAt.value ? new Date(scheduledAt.value).toISOString() : undefined,
      template: kind.value === 'custom' && !chosen ? template() : undefined,
      saved_template: (kind.value === 'custom' || configTemplateTask.value) && chosen ? {
        template_id: chosen.template_id, version: chosen.version,
        values: JSON.parse(values.value), preview_digest: chosen.preview_digest,
      } : undefined,
  }
}

async function advance(): Promise<void> {
  if (!canAdvance.value) return
  if (step.value < 2) {
    step.value += 1
    return
  }
  const site = dialogSite.value
  waiting.value = true
  error.value = ''
  preflight.value = undefined
  deployment.value = undefined
  try {
    const result = await preflightDeviceTask(taskPayload(), site)
    if (!open.value || site !== dialogSite.value || site !== activeSiteContext.value?.siteId) return
    preflight.value = result
    step.value = 3
  } catch (cause) {
    if (open.value && site === dialogSite.value) fail(cause)
  } finally {
    waiting.value = false
  }
}

async function loadDeploymentPreview(): Promise<void> {
  const site = dialogSite.value
  waiting.value = true
  error.value = ''
  deployment.value = undefined
  try {
    const reference = await startDeviceTask({ ...taskPayload(), kind: 'config_deploy_preview' }, site)
    for (let attempt = 0; attempt < 45; attempt += 1) {
      if (!open.value || site !== dialogSite.value || site !== activeSiteContext.value?.siteId) return
      const result = await getDeviceTaskResult(reference.task_id, site)
      const items = result.items ?? []
      if (items.length && items.every(item => item.deployment && item.status === 'success')) {
        deployment.value = {
          taskId: reference.task_id,
          diff: items.map(item => `${item.device_name || item.device_uuid} · ${item.deployment?.address}\n${item.deployment?.diff}`).join('\n\n'),
        }
        return
      }
      if (items.length || result.lifecycle === 'FAILED' || result.lifecycle === 'CANCELLED') {
        throw new Error(items.find(item => item.message)?.message || '无法读取设备配置预览')
      }
      await new Promise(resolve => setTimeout(resolve, 1000))
    }
    throw new Error('配置预览仍在执行，可在任务中心查看')
  } catch (cause) {
    if (open.value && site === dialogSite.value) fail(cause)
  } finally {
    waiting.value = false
  }
}

async function submit(): Promise<void> {
  if (!canSubmit.value || !preflight.value?.targets.some(target => target.eligible)) return
  waiting.value = true
  error.value = ''
  try {
    const result = await startDeviceTask({
      ...taskPayload(), target_digest: preflight.value.digest, deployment_confirmed: Boolean(deployment.value), deployment_preview_id: deployment.value?.taskId,
    }, dialogSite.value)
    open.value = false
    if (result.scheduled_at) emit('scheduled')
    else emit('submitted', result.task_id)
  } catch (cause) {
    fail(cause)
  } finally {
    waiting.value = false
  }
}

watch([source, schema, values, currentTemplate, templateName, templateCategory, templateCommandType, templateRoles, templateEnabled], () => {
  previewGeneration += 1
  preview.value = undefined
  savedPreview.value = undefined
}, { flush: 'sync' })

watch(open, (visible) => {
  if (!visible) {
    queryGeneration += 1
    previewGeneration += 1
    templateGeneration += 1
    return
  }
  step.value = 0
  deployment.value = undefined
  preflight.value = undefined
  deviceType.value = ''
  dialogSite.value = activeSiteContext.value?.siteId || ''
  currentTemplateId.value = ''
  savedTemplates.value = []
  void pickSaved('')
  const templateSite = dialogSite.value
  const loadGeneration = templateGeneration
  void getDeviceTaskCapabilities().then(
    (capabilities) => {
      upgradeLabEnabled.value = capabilities.upgrade_lab
      deploymentEnabled.value = Boolean(capabilities.config_deploy_lab)
      fitApTasks.value = capabilities.fit_ap_tasks
    },
    () => { upgradeLabEnabled.value = false },
  )
  targets.value = props.initialDeviceUuid ? [props.initialDeviceUuid] : []
  targetGroup.value = null
  deviceGroupFilter.value = ''
  error.value = ''
  labels.clear()
  devices.value = []
  groups.value = []
  organizations.value = []
  organizationUid.value = ''
  if (isFeatureEnabled('module.rail_infrastructure')) {
    void listTaskOrganizations().then((items) => { organizations.value = items }).catch(fail)
  }
  void searchDevices()
  const groupSite = dialogSite.value
  void listDeviceGroups().then((items) => {
    if (open.value && groupSite === dialogSite.value) groups.value = items
  }).catch((cause) => {
    if (open.value && groupSite === dialogSite.value) fail(cause)
  })
  void listCommandTemplates().then((items) => {
    if (loadGeneration === templateGeneration && templateSite === activeSiteContext.value?.siteId) savedTemplates.value = items
  }).catch((cause) => {
    if (loadGeneration === templateGeneration && templateSite === activeSiteContext.value?.siteId) fail(cause)
  })
}, { immediate: true })
watch(() => activeSiteContext.value?.siteId, (site) => {
  if (open.value && site !== dialogSite.value) open.value = false
}, { flush: 'sync' })
</script>

<template>
  <el-dialog v-model="open" title="创建设备任务" width="min(740px, 94vw)" :close-on-click-modal="false">
    <ol class="task-steps" aria-label="创建步骤">
      <li v-for="(label, index) in stepLabels" :key="label" :aria-current="step === index ? 'step' : undefined">{{ label }}</li>
    </ol>
    <el-form label-position="top" class="task-form">
      <div v-show="step === 0">
      <el-form-item label="任务模板">
        <span v-if="initialKind">{{ deviceTaskLabels[kind] }}</span>
        <el-select v-else v-model="kind" aria-label="任务模板">
          <el-option v-for="[value, label] in kinds" :key="value" :value="value" :label="label" />
        </el-select>
      </el-form-item>
      <el-alert v-if="initialKind && !kindAvailable" type="info" :closable="false" :title="kind === 'upgrade_lab' ? '当前环境未启用模拟升级' : '当前环境未启用此任务模板'" />
      </div>
      <div v-show="step === 1">
      <el-form-item label="目标范围">
        <el-radio-group v-model="scope">
          <el-radio-button value="devices">选择设备</el-radio-button>
          <el-radio-button value="group">分组或局点</el-radio-button>
          <el-radio-button v-if="isFeatureEnabled('module.rail_infrastructure')" value="organization">组织及下级</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="scope === 'devices'" :label="t('device_archive.group', '设备分组')">
        <el-select v-model="deviceGroupFilter" clearable :aria-label="t('device_archive.group', '设备分组')" :placeholder="t('device_groups.all', '全部设备分组')" @change="searchDevices(deviceSearch)">
          <el-option value="__ungrouped__" :label="t('device_groups.ungrouped', '未分组')" />
          <el-option v-for="group in groups" :key="group.id" :value="String(group.id)" :label="group.name" />
        </el-select>
      </el-form-item>
      <el-form-item v-if="scope === 'devices'" label="设备类型">
        <el-input v-model.trim="deviceType" placeholder="按设备类型查询" clearable @change="searchDevices(deviceSearch)" />
      </el-form-item>
      <el-form-item v-if="scope === 'devices'" label="设备">
        <el-select
          v-model="targets" multiple filterable remote collapse-tags collapse-tags-tooltip
          :remote-method="searchDevices" :loading="loadingDevices" :multiple-limit="64" aria-label="目标设备"
        >
          <el-option v-for="device in devices" :key="device.device_uuid" :value="device.device_uuid" :label="`${device.name} · ${device.primary_address} · ${device.group_name || t('device_groups.ungrouped', '未分组')}`" />
        </el-select>
      </el-form-item>
      <el-form-item v-else-if="scope === 'group'" label="设备分组">
        <el-select v-model="targetGroup" aria-label="设备分组">
          <el-option label="当前局点全部设备" value="all" />
          <el-option label="未分组" value="ungrouped" />
          <el-option v-for="group in groups" :key="group.id" :value="group.id" :label="`${group.name}（${group.device_count}）`" />
        </el-select>
      </el-form-item>
      <el-form-item v-else label="组织节点">
        <el-select v-model="organizationUid" filterable aria-label="组织节点">
          <el-option v-for="node in organizations" :key="node.uid" :value="node.uid" :label="node.name" />
        </el-select>
      </el-form-item>
      <el-alert v-if="snapshotTask && !hasTarget" title="此任务需要选择一台设备" type="info" :closable="false" />
      </div>
      <div v-show="step === 2">
      <div class="template-fields">
      <details v-if="!snapshotTask" class="execution-settings">
        <summary>执行设置</summary>
        <el-form-item label="并发设备数（1 为串行）"><el-input-number v-model="concurrency" :min="1" :max="8" /></el-form-item>
        <el-form-item v-if="!immediateTask" label="定时执行"><input v-model="scheduledAt" type="datetime-local" aria-label="执行时间（本地）" /></el-form-item>
        <el-form-item v-if="!immediateTask && !['configuration', 'backup', 'optical'].includes(kind)" label="查询命令超时（秒）"><el-input-number v-model="commandTimeout" :min="5" :max="120" /></el-form-item>
      </details>
      </div>
      <template v-if="kind === 'custom' || configTemplateTask">
        <el-form-item label="局点模板">
          <el-select v-model="currentTemplateId" aria-label="局点模板" @change="pickSaved">
            <el-option label="临时模板" value="" />
            <el-option
              v-for="record in savedTemplates" :key="record.template_id" :value="record.template_id"
              :label="`${record.category} / ${record.name} · v${record.version}${record.enabled ? '' : ' · 已停用'}`"
            />
          </el-select>
        </el-form-item>
        <div class="template-fields">
          <el-form-item label="模板名称"><el-input v-model="templateName" maxlength="100" /></el-form-item>
          <el-form-item label="分类"><el-input v-model="templateCategory" maxlength="64" /></el-form-item>
          <el-form-item label="适用设备（H3C Comware）">
            <el-select v-model="templateRoles" multiple collapse-tags placeholder="全部适用类型">
              <el-option label="交换机" value="switch" />
              <el-option label="无线控制器" value="wireless_controller" />
              <el-option label="移动路由器" value="mobile_router" />
            </el-select>
          </el-form-item>
          <el-form-item label="命令类型">
            <el-input :model-value="configTemplateTask ? '待审阅配置' : '只读'" disabled />
          </el-form-item>
        </div>
        <el-form-item label="Jinja2 命令模板">
          <el-input v-model="source" type="textarea" :rows="4" maxlength="16384" />
        </el-form-item>
        <div class="template-fields">
          <el-form-item label="参数定义（JSON）"><el-input v-model="schema" type="textarea" :rows="3" /></el-form-item>
          <el-form-item label="参数值（JSON）"><el-input v-model="values" type="textarea" :rows="3" /></el-form-item>
        </div>
        <div class="template-actions">
          <el-switch v-model="templateEnabled" aria-label="启用模板" active-text="启用模板" />
          <el-button :loading="waiting" :disabled="!source.trim() || !templateName.trim() || !templateCategory.trim()" @click="saveTemplate(false)">{{ currentTemplate ? '保存新版本' : '保存模板' }}</el-button>
          <el-button v-if="currentTemplate" :disabled="waiting" @click="saveTemplate(true)">复制模板</el-button>
          <el-dropdown v-if="templateVersions.length > 1" @command="fillTemplate">
            <el-button>版本历史</el-button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item v-for="record in templateVersions" :key="record.version" :command="record">载入 v{{ record.version }}</el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
          <el-button :loading="waiting" :disabled="!source.trim() || draftChanged || (!!currentTemplate && !templateEnabled)" @click="render">预览命令</el-button>
        </div>
        <pre v-if="preview" class="preview">{{ preview.commands.join('\n') }}</pre>
        <el-alert v-if="configurationPreview && kind === 'custom'" title="含配置变更命令，当前预览不可提交为只读采集" type="warning" :closable="false" />
      </template>
      </div>
      <section v-if="step === 3">
        <dl class="execution-preview">
          <dt>任务</dt><dd>{{ deviceTaskLabels[kind] }}</dd>
          <dt>局点</dt><dd>{{ dialogSite }}</dd>
          <dt>目标</dt><dd>{{ scopeLabel }}</dd>
          <dt v-if="!snapshotTask">并发设备数</dt><dd v-if="!snapshotTask">{{ concurrency }}</dd>
          <dt>执行时间</dt><dd>{{ !immediateTask && scheduledAt ? scheduledAt : '立即' }}</dd>
        </dl>
        <ul v-if="preflight" class="target-preview">
          <li v-for="target in preflight.targets" :key="target.device_uuid">
            {{ target.name }} · {{ target.address }} · {{ target.eligible ? '资格符合，连接在执行时验证' : target.reason }}
          </li>
        </ul>
        <pre v-if="preview" class="preview">{{ preview.commands.join('\n') }}</pre>
        <template v-if="kind === 'config_deploy'">
          <el-alert title="实验配置会变更设备运行配置。仅在隔离实验设备变更运行配置。支持名称或现有接口描述，失败时按读回结果恢复。" type="warning" :closable="false" />
          <pre v-if="deployment" class="preview">{{ deployment.diff }}</pre>
        </template>
      </section>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
    </el-form>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button v-if="step > 0" :disabled="waiting" @click="step -= 1">上一步</el-button>
      <el-button v-if="step < 3" type="primary" :disabled="!canAdvance || waiting" @click="advance">下一步</el-button>
      <el-button v-else-if="kind === 'config_deploy' && !deployment" type="primary"
        :disabled="waiting || !preflight?.targets.some(target => target.eligible)" :loading="waiting" @click="loadDeploymentPreview">读取设备差异</el-button>
      <el-button v-else type="primary" :disabled="!canSubmit || !preflight?.targets.some(target => target.eligible)" :loading="waiting" @click="submit">{{ kind === 'config_deploy' ? '确认下发' : !immediateTask && scheduledAt ? '保存计划' : immediateTask ? '创建任务' : '开始采集' }}</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.task-steps { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 16px; padding: 0; list-style: none; }
.task-steps li { padding: 5px 10px; border-radius: 4px; color: var(--nc-text-secondary); }
.task-steps [aria-current="step"] { color: var(--nc-text-active); background: var(--nc-bg-active); }
.execution-preview { display: grid; grid-template-columns: max-content 1fr; gap: 5px 16px; }
.execution-preview dd { margin: 0; }
.target-preview { max-height: 180px; overflow: auto; padding-inline-start: 20px; }
.task-form { max-height: 63vh; padding: 2px; overflow: auto; }
.template-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr)); gap: 8px; }
.execution-settings summary { cursor: pointer; margin-bottom: 8px; font-weight: 600; }
.template-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.preview { max-height: 180px; padding: 8px; overflow: auto; background: var(--el-fill-color-light); white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
