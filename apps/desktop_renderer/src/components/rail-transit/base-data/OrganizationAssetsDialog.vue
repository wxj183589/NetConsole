<script setup lang="ts">
import { engineeringProjectName } from './infrastructurePresentation'
import { computed, onMounted, ref } from 'vue'
import NcMultiValueFilter from '../../table/NcMultiValueFilter.vue'
import { relationshipHistory } from '../../../api/railRelationships'
import type { RailRelationshipHistoryRecord } from '../../../types/railTransitBaseData'
import {
  changeOrganizationAssets,
  getOrganizationCatalog,
  type InfrastructureNode,
  type OrganizationAsset,
  type OrganizationBatch,
  type OrganizationBatchResult,
  type OrganizationCatalog,
  type EngineeringDebuggingStatus,
} from '../../../api/railInfrastructure'
import { nodeLabel } from './infrastructurePresentation'

const props = withDefaults(defineProps<{ siteId: string; nodes: InfrastructureNode[]; currentUid: string; add: boolean; initialDeviceUuids?: string[] }>(), { initialDeviceUuids: () => [] })
const emit = defineEmits<{ close: []; saved: [] }>()
const catalog = ref<OrganizationCatalog>()
const selected = ref<string[]>([...props.initialDeviceUuids])
const search = ref('')
const group = ref('')
const deviceType = ref('')
const phaseFilter = ref<string[]>([])
const debuggingFilter = ref<string[]>([])
const unassigned = ref(props.add)
const target = ref(props.add ? props.currentUid : '')
const addProjects = ref<string[]>([])
const removeProjects = ref<string[]>([])
const propertyProjects = ref<string[]>([])
const constructionStage = ref<OrganizationAsset['legacy_project_phase'] | ''>('')
const debuggingStatus = ref<EngineeringDebuggingStatus | ''>('')
const pending = ref<OrganizationBatch>()
const result = ref<OrganizationBatchResult>()
const applied = ref(false)
const busy = ref(false)
const error = ref('')
const historyOpen = ref(false)
const historyLoading = ref(false)
const history = ref<RailRelationshipHistoryRecord[]>([])

const all = computed(() => catalog.value?.devices ?? [])
const targets = computed(() => props.nodes.filter(node => node.kind !== 'section' && node.kind !== 'train' && node.source === 'engineering'))
const groups = computed(() => [...new Set(all.value.map(asset => asset.group_name).filter(Boolean))])
const types = computed(() => [...new Set(all.value.map(asset => asset.device_type).filter(Boolean))])
const availablePropertyProjects = computed(() => catalog.value?.projects.filter(project => (
  addProjects.value.includes(project.project_id)
  || selected.value.some(deviceUuid => all.value.find(asset => asset.device_uuid === deviceUuid)?.project_ids.includes(project.project_id))
)) ?? [])
function stages(asset: OrganizationAsset) {
  return asset.engineering_properties.map(item => item.construction_stage)
}
function debuggingStatuses(asset: OrganizationAsset) {
  return asset.engineering_properties.map(item => item.debugging_status)
}
const filtered = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  return all.value.filter(asset => (!unassigned.value || !asset.node_uids.length)
    && (!group.value || asset.group_name === group.value)
    && (!deviceType.value || asset.device_type === deviceType.value)
    && (!phaseFilter.value.length || stages(asset).some(value => phaseFilter.value.includes(value)))
    && (!debuggingFilter.value.length || debuggingStatuses(asset).some(value => debuggingFilter.value.includes(value)))
    && [asset.name, asset.address, asset.mac, asset.serial].some(value => value.toLocaleLowerCase().includes(query)))
})
const canPreview = computed(() => selected.value.length > 0 && selected.value.length <= 500
  && (props.add ? Boolean(target.value) : Boolean(target.value || addProjects.value.length || removeProjects.value.length
    || constructionStage.value || debuggingStatus.value)))

onMounted(async () => {
  busy.value = true
  try {
    catalog.value = await getOrganizationCatalog(props.siteId)
  } catch {
    error.value = '设备清单读取失败'
  } finally {
    busy.value = false
  }
})

function selectCurrent() {
  selected.value = filtered.value.filter(asset => asset.node_uids.includes(props.currentUid)).map(asset => asset.device_uuid)
}

function affiliations(ids: string[]) {
  return ids.map(id => props.nodes.find(node => node.uid === id)?.name || id).join('、') || '未分配'
}

function projectName(id: string, fallback?: string): string {
  const name = catalog.value?.projects.find(project => project.project_id === id)?.name
  return engineeringProjectName(id, name?.trim() && name !== id ? name : fallback)
}
function projects(ids: string[]) {
  return ids.map(id => projectName(id)).join('、') || '无'
}

function phaseText(asset: OrganizationAsset) {
  return asset.engineering_properties.map(item => `${projectName(item.project_id, item.project_name)}：${({ phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' } as Record<string, string>)[item.construction_stage]}`).join('；') || '未指定'
}

function debuggingText(asset: OrganizationAsset) {
  const labels: Record<string, string> = { included: '是', excluded: '否', unspecified: '未指定' }
  return asset.engineering_properties.map(item => `${projectName(item.project_id, item.project_name)}：${labels[item.debugging_status]}`).join('；') || '未指定'
}

function historyValue(row: RailRelationshipHistoryRecord, side: 'before' | 'after', key: string) {
  const record = row[side]
  const values = record && typeof record.values === 'object' && record.values ? record.values as Record<string, unknown> : {}
  return String(values[key] || '—')
}

async function execute(action: 'preview' | 'apply') {
  if (!catalog.value || busy.value) return
  const batch = action === 'apply' ? pending.value : {
    revision: catalog.value.revision, device_uuids: [...selected.value], node_uid: target.value,
    add_projects: [...addProjects.value], remove_projects: [...removeProjects.value],
    property_project_ids: [...propertyProjects.value], construction_stage: constructionStage.value || null,
    debugging_status: debuggingStatus.value || null,
  }
  if (!batch) return
  busy.value = true
  error.value = ''
  try {
    const response = await changeOrganizationAssets(props.siteId, {
      ...batch, explicit_confirmation: action === 'apply',
    }, action)
    if (action === 'apply') {
      applied.value = true
      result.value = response
    } else {
      pending.value = batch
      result.value = response
    }
  } catch (issue) {
    error.value = issue instanceof Error ? issue.message : '操作失败，请刷新组织结构后重试'
  } finally {
    busy.value = false
  }
}

async function showHistory() {
  if (selected.value.length !== 1) return
  historyLoading.value = true
  error.value = ''
  try {
    const response = await relationshipHistory(props.siteId, selected.value[0])
    history.value = response.items.filter(item => item.relationship_type === 'device_project')
    historyOpen.value = true
  } catch (issue) {
    error.value = issue instanceof Error ? issue.message : '工程属性历史读取失败'
  } finally {
    historyLoading.value = false
  }
}
</script>

<template>
  <el-dialog :model-value="true" :title="add ? '添加现有设备' : '编辑设备'" width="min(880px, 95vw)"
    :close-on-click-modal="false" :show-close="!busy" :close-on-press-escape="!busy" @close="emit('close')">
    <div v-loading="busy" class="organization-assets">
      <el-alert v-if="error" type="error" :title="error" :closable="false" />
      <template v-if="!result">
        <div class="filters">
          <el-input v-model="search" clearable placeholder="名称、IP、MAC、序列号" aria-label="搜索设备" />
          <el-select v-model="group" clearable placeholder="设备分组" aria-label="设备分组">
            <el-option v-for="label in groups" :key="label" :label="label" :value="label" />
          </el-select>
          <el-select v-model="deviceType" clearable placeholder="设备类型" aria-label="设备类型">
            <el-option v-for="label in types" :key="label" :label="label" :value="label" />
          </el-select>
          <NcMultiValueFilter v-model="phaseFilter" :options="['phase_1','phase_2','phase_3','other','unspecified']"
            :labels="{ phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' }" placeholder="全部建设阶段" />
          <NcMultiValueFilter v-model="debuggingFilter" :options="['included','excluded','unspecified']"
            :labels="{ included: '参与调试', excluded: '不参与调试', unspecified: '未指定' }" placeholder="全部调试状态" />
          <el-checkbox v-model="unassigned">仅待分配</el-checkbox>
        </div>
        <el-checkbox-group v-model="selected" class="device-options" :aria-label="'设备列表'">
          <div v-for="asset in filtered" :key="asset.device_uuid" class="device-option">
            <el-checkbox :value="asset.device_uuid" :disabled="add && !!asset.node_uids.length">{{ asset.name }}</el-checkbox>
            <span>{{ asset.address }}</span><span>{{ affiliations(asset.node_uids) }}</span>
          </div>
          <el-empty v-if="!filtered.length" description="无匹配设备" :image-size="36" />
        </el-checkbox-group>
        <div class="selection"><span>已选 {{ selected.length }} 台</span>
          <el-button v-if="currentUid && !add" link @click="selectCurrent">选择当前组织设备</el-button>
        </div>
        <el-form label-width="110px">
          <el-form-item label="目标组织">
            <el-select v-model="target" clearable filterable placeholder="选择组织">
              <el-option v-for="node in targets" :key="node.uid" :label="nodeLabel(node)" :value="node.uid" />
            </el-select>
          </el-form-item>
          <template v-if="!add">
            <el-form-item label="添加建设项目">
              <el-select v-model="addProjects" multiple filterable clearable>
                <el-option v-for="project in catalog?.projects" :key="project.project_id" :label="engineeringProjectName(project.project_id, project.name)" :value="project.project_id" />
              </el-select>
            </el-form-item>
            <el-form-item label="移除建设项目">
              <el-select v-model="removeProjects" multiple filterable clearable>
                <el-option v-for="project in catalog?.projects" :key="project.project_id" :label="engineeringProjectName(project.project_id, project.name)" :value="project.project_id" />
              </el-select>
            </el-form-item>
            <el-form-item label="工程属性项目">
              <el-select v-model="propertyProjects" multiple filterable clearable placeholder="留空则应用于全部现有项目">
                <el-option v-for="project in availablePropertyProjects" :key="project.project_id" :label="engineeringProjectName(project.project_id, project.name)" :value="project.project_id" />
              </el-select>
            </el-form-item>
            <el-form-item label="建设阶段">
              <el-select v-model="constructionStage" clearable placeholder="保持当前状态">
                <el-option label="一期" value="phase_1" /><el-option label="二期" value="phase_2" />
                <el-option label="三期" value="phase_3" /><el-option label="其他" value="other" />
                <el-option label="未指定" value="unspecified" />
              </el-select>
            </el-form-item>
            <el-form-item label="是否参与调试">
              <el-select v-model="debuggingStatus" clearable placeholder="保持当前状态">
                <el-option label="是" value="included" /><el-option label="否" value="excluded" />
                <el-option label="未指定" value="unspecified" />
              </el-select>
            </el-form-item>
          </template>
        </el-form>
      </template>
      <el-table v-else :data="result.changes" max-height="360" empty-text="没有需要提交的变更">
        <el-table-column prop="before.name" label="设备" min-width="140" />
        <el-table-column label="组织" min-width="180">
          <template #default="{ row }">{{ affiliations(row.before.node_uids) }} → {{ affiliations(row.after.node_uids) }}</template>
        </el-table-column>
        <el-table-column label="建设项目" min-width="180">
          <template #default="{ row }">{{ projects(row.before.project_ids) }} → {{ projects(row.after.project_ids) }}</template>
        </el-table-column>
        <el-table-column label="建设阶段" min-width="240">
          <template #default="{ row }">{{ phaseText(row.before) }} → {{ phaseText(row.after) }}</template>
        </el-table-column>
        <el-table-column label="参与调试" min-width="220">
          <template #default="{ row }">{{ debuggingText(row.before) }} → {{ debuggingText(row.after) }}</template>
        </el-table-column>
      </el-table>
      <el-alert v-if="result?.failures.length" class="failure-summary" type="warning" :closable="false"
        :title="`${result.failures.length} 台设备未修改`">
        <ul><li v-for="failure in result.failures" :key="failure.device_uuid">
          <strong>{{ all.find(asset => asset.device_uuid === failure.device_uuid)?.name || '设备名称不可用' }}</strong>
          <span>{{ failure.message }}</span><code>{{ failure.code }}</code>
        </li></ul>
      </el-alert>
    </div>
    <template #footer>
      <el-button v-if="applied" type="primary" @click="emit('saved')">完成</el-button>
      <el-button v-else :disabled="busy" @click="result ? (result = undefined) : emit('close')">{{ result ? '返回编辑' : '取消' }}</el-button>
      <el-button v-if="!result && selected.length === 1" :loading="historyLoading" @click="showHistory">历史变更</el-button>
      <el-button v-if="result && !applied" type="primary" :disabled="!result.changes.length" :loading="busy" @click="execute('apply')">确认修改</el-button>
      <el-button v-if="!result" type="primary" :disabled="!canPreview" :loading="busy" @click="execute('preview')">预览变更</el-button>
    </template>
  </el-dialog>
  <el-dialog v-model="historyOpen" title="工程属性历史" width="min(900px, 95vw)">
    <el-table :data="history" max-height="520" empty-text="暂无工程属性变更记录">
      <el-table-column prop="changed_at" label="变更时间" min-width="170" />
      <el-table-column prop="target_uid" label="建设项目" min-width="150" />
      <el-table-column prop="action" label="操作" width="90" />
      <el-table-column label="建设阶段" min-width="160"><template #default="{ row }">{{ historyValue(row, 'before', 'construction_stage') }} → {{ historyValue(row, 'after', 'construction_stage') }}</template></el-table-column>
      <el-table-column label="参与调试" min-width="150"><template #default="{ row }">{{ historyValue(row, 'before', 'debugging_status') }} → {{ historyValue(row, 'after', 'debugging_status') }}</template></el-table-column>
      <el-table-column prop="actor" label="来源" width="120" />
    </el-table>
  </el-dialog>
</template>

<style scoped>
.organization-assets { display: flex; flex-direction: column; gap: 12px; }
.filters { display: grid; grid-template-columns: minmax(160px, 2fr) repeat(4, minmax(105px, 1fr)) auto; gap: 8px; }
.device-options { max-height: 240px; overflow: auto; border-block: 1px solid var(--nc-border); }
.device-option { display: grid; grid-template-columns: minmax(140px, 2fr) repeat(2, minmax(92px, 1fr)); align-items: center; gap: 8px; padding-inline: 8px; }
.device-option > * { min-width: 0; overflow-wrap: anywhere; }
.selection { display: flex; align-items: center; gap: 10px; }
.failure-summary { margin-top: 12px; }
.failure-summary ul { display: grid; gap: 6px; padding-left: 18px; margin: 0; }
.failure-summary li { display: grid; grid-template-columns: minmax(120px, 1fr) minmax(180px, 2fr) auto; gap: 8px; }
@media (max-width: 680px) { .filters { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
