<script setup lang="ts">
import { defineAsyncComponent, ref, watch } from 'vue'
import { getIntegerRuntimeReady, integerQuickPingIdText } from '../../api/v2IntegerCatalog'
import { t } from '../../i18n/runtime'
import { getRuntimeConfig } from '../../platform/runtime'
import { activeSiteContext, siteContextMode, siteContextState } from '../../stores/siteContext'
import { isV2ProductMode } from '../../router/v2ProductGuard'

const props = defineProps<{ initialTab?: string }>()
// The trusted window/site mode survives temporary runtime loss and remounts.
const v2Product = ref(import.meta.env.MODE === 'v2-product' || isV2ProductMode() || siteContextMode.value === 'v2-product')
watch(siteContextMode, mode => { if (mode === 'v2-product') v2Product.value = true })
const Native = defineAsyncComponent(() => import('./GroundNativeEntry.vue'))
const Modes = import.meta.env.MODE === 'v2-product' ? null : defineAsyncComponent(() => import('./GroundExecutionModes.vue'))
const Standard = import.meta.env.MODE === 'v2-product' ? null : defineAsyncComponent(() => import('./GroundUnattendedView.vue'))

const checkingLaunch = ref(false)
const priorLaunchCloseProofMissing = ref(false)
function currentScope() {
  const site = activeSiteContext.value
  const scope = getRuntimeConfig().integerPersistentReadOnly
  if (v2Product.value && siteContextState.value === 'ready' && scope
    && site?.siteId === scope.siteId && site.revision === scope.launchId) return scope
}
watch([v2Product, siteContextState, activeSiteContext], async (_, __, onCleanup) => {
  priorLaunchCloseProofMissing.value = false
  checkingLaunch.value = false
  if (!v2Product.value) return
  const scope = currentScope()
  if (!scope) return
  const request = new AbortController()
  onCleanup(() => request.abort())
  checkingLaunch.value = true
  try {
    const ready = await getIntegerRuntimeReady(request.signal)
    const current = currentScope()
    if (request.signal.aborted || current?.siteId !== scope.siteId || current.launchId !== scope.launchId) return
    priorLaunchCloseProofMissing.value = ready.model === 'netconsole-v2-integer' && ready.schema_version === 1
      && ready.profile === 'persistent-readonly' && ready.status === 'ready'
      && integerQuickPingIdText(ready.site_id) === scope.siteId && ready.launch_id === scope.launchId
      && 'launch_fallback_reason' in ready && ready.launch_fallback_reason === 'PRIOR_LAUNCH_CLOSE_PROOF_MISSING'
  } catch {
    // The standard V2 page keeps its own status and admission checks when the launch reason is unknown.
  } finally {
    if (!request.signal.aborted) checkingLaunch.value = false
  }
}, { immediate: true })
</script>

<template>
  <template v-if="v2Product">
    <section v-if="priorLaunchCloseProofMissing" class="ground-prior-launch" data-testid="v2-ground-prior-launch">
      <h2>{{ t('ground.prior_launch_title', '只读局点') }}</h2>
      <p>{{ t('ground.prior_launch_missing', '缺少上一次正式运行的停机证明，当前局点只能读取。') }}</p>
      <p>{{ t('ground.prior_launch_tasks_hint', '可查询已保存的任务摘要。当前无法停止旧任务或回放历史 Raw。') }}</p>
      <p>{{ t('ground.prior_launch_action', '若上次会话仍在运行，请先正常退出，再重新打开应用。若仍显示只读，请保留数据和日志。') }}</p>
      <RouterLink :to="{ name: 'tasks' }" data-testid="v2-ground-prior-tasks">{{ t('shell.task_center', '任务中心') }}</RouterLink>
    </section>
    <p v-else-if="checkingLaunch" class="ground-prior-launch" role="status">{{ t('ground.checking_launch', '正在核对当前局点运行状态…') }}</p>
    <Native v-else :initial-tab="props.initialTab" />
  </template>
  <!-- Do not mount the graph/polling workspace in raw capture or offline task controls. -->
  <Modes v-else-if="props.initialTab === 'execution'" />
  <Standard v-else :initial-tab="props.initialTab" />
</template>

<style scoped>
.ground-prior-launch { padding: 12px; }
</style>
