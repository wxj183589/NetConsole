<script setup lang="ts">
import { computed, onActivated, onMounted, onUnmounted, ref } from 'vue'
import ContextPanel from '../../components/workspace/ContextPanel.vue'
import { getAcDeployments, listAcControllers, saveAcDeployments, type AcController, type AcDeployment, type AcDeployments } from '../../api/acManagement'
import { isFeatureEnabled } from '../../features'
import { currentAppLocale, t } from '../../i18n/runtime'
import { apiErrorDetail } from '../../api/client'
import { usePageQuery } from '../../composables/usePageQuery'
import { SITE_CONTEXT_CHANGED_EVENT } from '../../workspace/site-switch'

const deploymentQuery = usePageQuery(async (_site: number, signal) => {
  const groups = await getAcDeployments({ signal })
  const controllers = await listAcControllers(groups.site_id, { signal })
  return { groups, controllers }
})
const { busy: loading, initialLoading, error: loadError } = deploymentQuery
const controllers = computed(() => deploymentQuery.data.value?.controllers ?? [])
const selectedControllerId = ref('')
const contextMode = ref<'open' | 'compact' | 'closed'>('closed')
const selectedController = computed(() => controllers.value.find(row => row.id === selectedControllerId.value))

function showController(row: AcController) {
  selectedControllerId.value = row.id
  contextMode.value = 'open'
}
const search = ref('')
const groupFilter = ref('')
const groupOptions = computed(() => new Map(controllers.value.map(row => [String(row.group_id ?? '__ungrouped__'), groupLabel(row)])))
const filteredControllers = computed(() => {
  const term = search.value.trim().toLocaleLowerCase()
  return controllers.value.filter(row =>
    (!groupFilter.value || String(row.group_id ?? '__ungrouped__') === groupFilter.value)
    && (!term || [row.name, row.management_ip].some(value => value.toLocaleLowerCase().includes(term))),
  )
})
function groupLabel(row: AcController): string {
  return row.group_name || t('device_groups.ungrouped', '未分组')
}
const deployments = ref<AcDeployments | null>(null)
const error = ref('')
let generation = 0
const draft = ref<AcDeployment[]>([])
const editing = ref(false)
const saving = ref(false)
const local = (zh: string, en: string) => currentAppLocale() === 'en_US' ? en : zh
const modes = computed(() => ({ standalone: local('独立 AC', 'Standalone'), stack: local('堆叠', 'Stack'), cluster: local('集群', 'Cluster'), one_plus_one: '1+1' }))
function describeError(cause: unknown) {
  const code = apiErrorDetail(cause).code
  if (code === 'AC_DEPLOYMENTS_CORRUPT') return local('无线部署记录损坏', 'Wireless deployment records are damaged.')
  if (code === 'AC_SITE_CHANGED' || code === 'AC_DEPLOYMENT_CONFLICT') return local('局点或部署版本已变化，请刷新', 'The site or deployment changed. Refresh before saving.')
  return local('操作失败，请检查部署名称、类型和成员', 'Operation failed. Check the deployment name, mode, and members.')
}
const membership = computed(() => new Map((deployments.value?.groups ?? []).flatMap(
  group => group.members.map(id => [id, group] as const),
)))

function edit() {
  draft.value = (deployments.value?.groups ?? []).map(group => ({ ...group, members: [...group.members] }))
  editing.value = true
}

async function save() {
  if (!deployments.value || saving.value) return
  const request = generation
  saving.value = true
  error.value = ''
  try {
    const updated = await saveAcDeployments({ ...deployments.value, groups: draft.value })
    if (request === generation) { deployments.value = updated; editing.value = false }
  } catch (cause) {
    if (request === generation) error.value = describeError(cause)
  } finally {
    if (request === generation) saving.value = false
  }
}

async function load() {
  if (saving.value) return
  const siteGeneration = generation
  await deploymentQuery.load(siteGeneration)
  if (siteGeneration === generation && !loadError.value) {
    deployments.value = deploymentQuery.data.value?.groups ?? null
  }
}

function switchSite() {
  generation++
  deploymentQuery.reset()
  search.value = ''
  groupFilter.value = ''
  selectedControllerId.value = ''
  contextMode.value = 'closed'
  deployments.value = null
  editing.value = false
  saving.value = false
  error.value = ''
  void load()
}

onActivated(() => { if (!loading.value && !editing.value) void load() })
onMounted(() => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, switchSite)
  void load()
})
onUnmounted(() => {
  generation++
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, switchSite)
})
</script>

<template>
  <section class="ac-controllers">
    <header><h1>{{ local('AC 管理', 'AC management') }}</h1><div>
      <RouterLink v-if="isFeatureEnabled('capability.ac.extensions')" :to="{ name: 'ac-extensions' }">{{ local('AP 扩展信息', 'AP extensions') }}</RouterLink>
      <el-button v-if="isFeatureEnabled('capability.ac.open_management')" :disabled="!deployments || loading" @click="edit">{{ local('登记部署关系', 'Edit deployments') }}</el-button>
      <el-button @click="load" :loading="loading" :disabled="saving || editing">{{ local('刷新', 'Refresh') }}</el-button>
    </div></header>
    <div v-if="loadError" role="alert">
      {{ local('控制器加载失败', 'Could not load controllers') }}
      <el-button link type="primary" @click="load">{{ local('重试', 'Retry') }}</el-button>
    </div>
    <div class="controller-filters" v-if="controllers.length">
      <el-input v-model="search" clearable :aria-label="t('device_groups.search_inventory', '搜索设备名称或管理 IP')" :placeholder="t('device_groups.search_inventory', '搜索设备名称或管理 IP')" />
      <el-select v-model="groupFilter" clearable :aria-label="t('device_archive.group', '设备分组')" :placeholder="t('device_groups.all', '全部设备分组')">
        <el-option v-for="[key, label] in groupOptions" :key="key" :value="key" :label="label" />
      </el-select>
    </div>
    <div class="controller-workspace">
    <div class="controller-list">
    <el-skeleton v-if="initialLoading" :rows="5" :aria-label="local('正在加载控制器', 'Loading controllers')" />
    <el-table v-else :data="filteredControllers" :aria-busy="loading" row-key="id" height="100%" :empty-text="local('当前局点暂无 AC', 'No controllers in the current site')">
      <el-table-column prop="name" :label="local('控制器', 'Controller')" min-width="160">
        <template #default="{ row }">
          <el-button link type="primary" :aria-pressed="contextMode !== 'closed' && selectedControllerId === row.id" @click="showController(row)">{{ row.name }}</el-button>
        </template>
      </el-table-column>
      <el-table-column prop="management_ip" :label="local('管理 IP', 'Management IP')" min-width="130" />
      <el-table-column :label="t('device_archive.group', '设备分组')" min-width="130" show-overflow-tooltip>
        <template #default="{ row }">{{ groupLabel(row) }}</template>
      </el-table-column>
      <el-table-column prop="updated_at" :label="local('采集时间', 'Collected at')" min-width="160" />
      <el-table-column :label="local('登记部署', 'Deployment')" min-width="160"><template #default="{ row }">
        {{ membership.has(row.id) ? modes[membership.get(row.id)!.mode] + ' · ' + membership.get(row.id)!.name : local('未登记', 'Unassigned') }}
      </template></el-table-column>
      <el-table-column v-if="isFeatureEnabled('module.fit_ap')" width="130">
        <template #default="{ row }"><RouterLink :to="{ name: 'ac-fit-aps', query: { ac_id: row.id } }">{{ local('FIT-AP 资源', 'FIT-AP resources') }}</RouterLink></template>
      </el-table-column>
    </el-table>
    </div>
    <ContextPanel v-if="selectedController" v-model:mode="contextMode" kind="device" :title="selectedController.name" class="controller-context">
      <el-descriptions :column="1" border>
        <el-descriptions-item :label="local('管理 IP', 'Management IP')">{{ selectedController.management_ip || '—' }}</el-descriptions-item>
        <el-descriptions-item :label="local('型号', 'Model')">{{ selectedController.model || '—' }}</el-descriptions-item>
        <el-descriptions-item :label="local('软件版本', 'Software version')">{{ selectedController.software_version || '—' }}</el-descriptions-item>
        <el-descriptions-item :label="t('device_archive.group', '设备分组')">{{ groupLabel(selectedController) }}</el-descriptions-item>
        <el-descriptions-item :label="local('登记部署', 'Deployment')">{{ membership.get(selectedController.id)?.name || local('未登记', 'Unassigned') }}</el-descriptions-item>
      </el-descriptions>
      <div class="controller-links">
        <RouterLink v-if="isFeatureEnabled('module.devices')" :to="{ name: 'device-detail', params: { deviceId: selectedController.id } }">{{ local('设备档案', 'Device archive') }}</RouterLink>
        <RouterLink v-if="isFeatureEnabled('module.fit_ap')" :to="{ name: 'ac-fit-aps', query: { ac_id: selectedController.id } }">{{ local('FIT-AP 资源', 'FIT-AP resources') }}</RouterLink>
      </div>
    </ContextPanel>
    </div>
    <el-dialog v-model="editing" :title="local('登记无线部署关系', 'Wireless deployments')" width="min(840px, 94vw)" destroy-on-close>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <div v-for="(group, index) in draft" :key="index" class="deployment">
        <el-input v-model="group.name" :aria-label="local('部署名称', 'Deployment name')" :placeholder="local('部署名称', 'Deployment name')" maxlength="80" />
        <el-select v-model="group.mode" :aria-label="local('部署方式', 'Deployment mode')"><el-option v-for="(label, mode) in modes" :key="mode" :value="mode" :label="label" /></el-select>
        <el-select v-model="group.members" multiple filterable :aria-label="local('选择控制器', 'Select controllers')" :placeholder="local('选择控制器', 'Select controllers')"><el-option v-for="ac in controllers" :key="ac.id" :value="ac.id" :label="ac.name" /></el-select>
        <el-button @click="draft.splice(index, 1)">{{ local('移除', 'Remove') }}</el-button>
      </div>
      <el-button @click="draft.push({ name: '', mode: 'standalone', members: [] })">{{ local('添加部署', 'Add deployment') }}</el-button>
      <template #footer><el-button @click="editing = false">{{ local('取消', 'Cancel') }}</el-button><el-button type="primary" :loading="saving" @click="save">{{ local('保存', 'Save') }}</el-button></template>
    </el-dialog>
  </section>
</template>

<style scoped>
.ac-controllers { display: flex; flex-direction: column; gap: 12px; height: 100%; min-height: 0; }
.ac-controllers header { display: flex; align-items: center; justify-content: space-between; }
.ac-controllers h1 { margin: 0; }
.controller-filters { display: flex; flex-wrap: wrap; gap: 8px; }
.controller-filters > * { width: min(240px, 100%); }
.controller-workspace { position: relative; display: flex; flex: 1; gap: 12px; min-width: 0; min-height: 0; }
.controller-list { flex: 1; min-width: 0; min-height: 0; }
.controller-context { flex: 0 0 min(360px, 33%); }
.controller-context.compact { flex-basis: 44px; }
.controller-links { display: flex; flex-wrap: wrap; gap: 12px; padding: 12px; }
@media (max-width: 1100px) { .controller-context { position: absolute; inset: 0 0 0 auto; width: min(360px, 100%); z-index: 4; } .controller-context.compact { width: 44px; } }
.deployment { display: grid; gap: 8px; grid-template-columns: 1fr 110px 1.7fr auto; margin-bottom: 8px; }
@media (max-width: 620px) { .deployment { grid-template-columns: 1fr 1fr; } }
</style>
