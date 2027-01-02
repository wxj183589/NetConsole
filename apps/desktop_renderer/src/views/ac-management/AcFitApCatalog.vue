<script setup lang="ts">
import { t } from '../../i18n/runtime'
import { onBeforeUnmount, ref, watch } from 'vue'
import { getFitApCatalogDetail, listFitApCatalog, type FitApCatalogDetail, type FitApCatalogPage, type FitApCatalogRow, type FitApCatalogScope } from '../../api/v2FitApCatalog'
import { integerQuickPingIdText, type IntegerWireId } from '../../api/v2IntegerCatalog'
import NcDataTable from '../../components/table/NcDataTable.vue'
import AcFitApSubresources from './AcFitApSubresources.vue'
import AcFitApManagementAddresses from './AcFitApManagementAddresses.vue'
import NcFloatingWindow from '../../components/workspace/NcFloatingWindow.vue'
import type { NcTableColumn } from '../../components/table/NcTableColumn'

const props = defineProps<{ scope: FitApCatalogScope }>()
const page = ref<FitApCatalogPage>()
const cursors = ref<(IntegerWireId | undefined)[]>([undefined])
const loading = ref(false), error = ref(''), visible = ref(false), detailLoading = ref(false), detailError = ref('')
const detail = ref<FitApCatalogDetail>()
let request: AbortController | undefined, detailRequest: AbortController | undefined
const id = (value: IntegerWireId) => integerQuickPingIdText(value)!
const key = (scope: FitApCatalogScope) => `${scope.siteId}:${scope.launchId}:${scope.acId}`
const columns: NcTableColumn<FitApCatalogRow>[] = [
  { key: 'fit_ap_id', label: 'FIT-AP ID', width: 140 },
  { key: 'name', label: t('fitApCatalog.text1', 'AP 名称'), minWidth: 200 },
  { key: 'retired', label: t('fitApCatalog.text2', '状态'), width: 100, displayValue: row => row.retired ? t('fitApCatalog.text3', '已退役') : t('fitApCatalog.text4', '在库') },
  { key: 'actions', label: t('fitApCatalog.text5', '操作'), width: 100 },
]
function closeDetail() {
  detailRequest?.abort(); detailRequest = undefined
  visible.value = false; detail.value = undefined; detailError.value = ''; detailLoading.value = false
}
async function load(next: (IntegerWireId | undefined)[] = [undefined]) {
  request?.abort(); closeDetail()
  const current = request = new AbortController(), scope = { ...props.scope }, scopeKey = key(scope)
  page.value = undefined; error.value = ''; loading.value = true
  try {
    const result = await listFitApCatalog(scope, current.signal, next.at(-1))
    if (current.signal.aborted || request !== current || key(props.scope) !== scopeKey) return
    page.value = result; cursors.value = next
  } catch {
    if (!current.signal.aborted && request === current) error.value = t('fitApCatalog.text6', 'FIT-AP 目录暂不可读取；未知不代表没有 AP。')
  } finally { if (request === current) loading.value = false }
}
async function open(row: FitApCatalogRow) {
  if (!page.value?.items.includes(row) || id(row.ac_id) !== props.scope.acId) return
  closeDetail(); visible.value = true; detailLoading.value = true
  const current = detailRequest = new AbortController(), scope = { ...props.scope }, scopeKey = key(scope)
  try {
    const result = await getFitApCatalogDetail(scope, id(row.fit_ap_id), current.signal)
    if (current.signal.aborted || detailRequest !== current || key(props.scope) !== scopeKey) return
    detail.value = result
  } catch {
    if (!current.signal.aborted && detailRequest === current) detailError.value = t('fitApCatalog.text7', 'FIT-AP 或 AC 归属已变化，请刷新后重试。')
  } finally { if (detailRequest === current) detailLoading.value = false }
}
watch(() => key(props.scope), () => { cursors.value = [undefined]; void load() }, { immediate: true })
watch(visible, value => { if (!value) closeDetail() })
onBeforeUnmount(() => { request?.abort(); closeDetail() })
</script>

<template>
  <section class="content-card" data-testid="fit-ap-entity-catalog">
    <h3>{{ t('fitApCatalog.text12', '所属 FIT-AP') }}</h3>
    <p>{{ t('fitApCatalog.text13', '独立 AP 资源，以 AC 和 FIT-AP ID 定位；IP 仅是 AC 观察值，不是 AP 地址身份。') }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <el-button :disabled="loading" @click="load(cursors)">{{ t('fitApCatalog.text14', '刷新 FIT-AP') }}</el-button>
    <NcDataTable v-loading="loading" table-id="ac-fit-ap-entities" route-key="/ac-management"
      :data="page?.items ?? []" :columns="columns" :row-key="row => id(row.fit_ap_id)" :empty-text="page ? t('fitApCatalog.text8', '本页暂无已登记 FIT-AP') : t('fitApCatalog.text9', 'FIT-AP 尚未核证读取')">
      <template #cell-name="{ row }"><el-button link type="primary" @click="open(row)">{{ row.name }}</el-button></template>
      <template #cell-actions="{ row }"><el-button link @click="open(row)">{{ t('fitApCatalog.text15', '详情') }}</el-button></template>
    </NcDataTable>
    <p>第 {{ cursors.length }} 页 · 本页 {{ page?.items.length ?? '—' }} 条（不是全 AC 总数或在线率）</p>
    <el-button :disabled="loading || cursors.length <= 1" @click="load(cursors.slice(0, -1))">{{ t('fitApCatalog.text16', '上一页 AP') }}</el-button>
    <el-button :disabled="loading || page?.next_after_fit_ap_id == null" @click="page?.next_after_fit_ap_id != null && load([...cursors, page.next_after_fit_ap_id])">{{ t('fitApCatalog.text17', '下一页 AP') }}</el-button>
    <NcFloatingWindow v-if="visible" v-model="visible" :title="t('fitApCatalog.detailTitle', 'FIT-AP 详情')" window-id="fit-ap-entity-detail" route-key="/ac-management">
      <p v-if="detailLoading">{{ t('fitApCatalog.text18', '正在读取 FIT-AP…') }}</p><p v-if="detailError" role="alert">{{ detailError }}</p>
      <dl v-if="detail" data-testid="fit-ap-entity-detail"><dt>{{ t('fitApCatalog.text19', '实体类型') }}</dt><dd>FIT_AP</dd><dt>FIT-AP ID</dt><dd>{{ detail.fit_ap_id }}</dd>
        <dt>{{ t('fitApCatalog.text20', '所属 AC ID') }}</dt><dd>{{ detail.ac_id }}</dd><dt>{{ t('fitApCatalog.text21', '名称') }}</dt><dd>{{ detail.name }}</dd><dt>{{ t('fitApCatalog.text22', '状态') }}</dt><dd>{{ detail.retired ? t('fitApCatalog.text10', '已退役') : t('fitApCatalog.text11', '在库') }}</dd></dl>
      <AcFitApSubresources v-if="detail" :scope="scope" :fit-ap-id="id(detail.fit_ap_id)" />
      <AcFitApManagementAddresses v-if="detail" :scope="scope" :fit-ap-id="id(detail.fit_ap_id)" />
      <p>{{ t('fitApCatalog.pendingBusiness', '光衰、观察 IP 和历史等待对应的类型化业务接口；此处不读取同号普通设备。') }}</p>
    </NcFloatingWindow>
  </section>
</template>
