<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { onPlatformRuntimeStatusChanged } from '../platform/runtime'
import {
  activeSiteContext,
  clearSiteContext,
  markSiteContextRollback,
  markSiteContextSwitching,
  refreshSiteContext,
  siteContextMode,
  siteContextState,
} from '../stores/siteContext'
import { useWorkspaceStore } from '../stores/workspace'
import {
  SITE_CONTEXT_CHANGED_EVENT,
  LEGACY_SITE_CONTEXT_CHANGED_EVENT,
  SITE_SWITCH_METADATA_EVENT,
  type SiteSwitchMetadataDetail,
} from '../workspace/site-switch'

type LoadState = 'loading' | 'switching' | 'ready' | 'error'

const router = useRouter()
const workspace = useWorkspaceStore()
const activeSite = activeSiteContext
const loadState = siteContextState
let focusSequence = 0
let unsubscribe: (() => void) | undefined
const handleSiteContextChanged = (event: Event) => {
  const detail = (event as CustomEvent<unknown>).detail
  if (detail && typeof detail === 'object') return
  void loadCurrentSite()
}
const handleSiteSwitchMetadata = (event: Event) => {
  const detail = (event as CustomEvent<SiteSwitchMetadataDetail>).detail
  if (!detail || detail.state === 'rollback') {
    markSiteContextRollback()
    return
  }
  markSiteContextSwitching()
}

const siteName = computed(() => {
  if (loadState.value === 'loading') return '加载中…'
  if (loadState.value === 'error') return '读取失败'
  const name = activeSite.value?.displayName?.trim() || activeSite.value?.siteId?.trim() || '未选择'
  return loadState.value === 'switching' ? `${name}（切换中…）` : name
})
async function loadCurrentSite(): Promise<void> {
  if (siteContextMode.value === 'v2-product') return
  await refreshSiteContext().catch(() => undefined)
}

async function openSiteStorage(): Promise<void> {
  if (siteContextMode.value === 'v2-product') {
    ElMessage.info('V2 局点由窗口菜单管理，请从“局点”菜单切换。')
    return
  }
  try {
    const settingsRoute = router.getRoutes().find((record) => record.meta.navigationId === 'site-storage')
    if (!settingsRoute?.name) throw new Error('system settings route is unavailable')
    const target = router.resolve({
      name: settingsRoute.name,
      query: {
        section: 'site-storage',
        site_focus: `${Date.now()}-${++focusSequence}`,
      },
    }).fullPath
    await workspace.openOrActivateRoute(target)
  } catch {
    ElMessage.warning('局点与数据管理页面暂不可用')
  }
}

onMounted(() => {
  window.addEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.addEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.addEventListener(SITE_SWITCH_METADATA_EVENT, handleSiteSwitchMetadata)
  unsubscribe = onPlatformRuntimeStatusChanged((status) => {
    if (status.state === 'ready') {
      void loadCurrentSite()
      return
    }
    clearSiteContext(status.state === 'failed' ? 'error' : 'loading')
  })
  void loadCurrentSite()
})

onBeforeUnmount(() => {
  window.removeEventListener(SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.removeEventListener(LEGACY_SITE_CONTEXT_CHANGED_EVENT, handleSiteContextChanged)
  window.removeEventListener(SITE_SWITCH_METADATA_EVENT, handleSiteSwitchMetadata)
  unsubscribe?.()
})
</script>

<template>
  <button
    class="current-site-indicator"
    :class="{ 'is-error': loadState === 'error', 'is-switching': loadState === 'switching' }"
    type="button"
    :title="siteName"
    :aria-label="siteContextMode === 'v2-product' ? `${siteName}，使用窗口菜单切换局点` : `${siteName}，进入局点与数据管理`"
    data-testid="current-site-indicator"
    @click="openSiteStorage"
  >
    <span class="current-site-name">{{ siteName }}</span>
  </button>
</template>

<style scoped>
.current-site-indicator {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  width: 100%;
  max-width: 260px;
  min-width: 0;
  height: 34px;
  padding: 0 12px;
  overflow: hidden;
  color: var(--nc-text-primary);
  font: inherit;
  font-weight: 600;
  line-height: 1;
  text-align: left;
  background: var(--nc-bg-header);
  border: 1px solid color-mix(in srgb, var(--nc-primary), transparent 35%);
  border-radius: 6px;
  cursor: pointer;
  transition: background-color .16s ease, border-color .16s ease, color .16s ease;
}

.current-site-indicator:hover,
.current-site-indicator:focus-visible {
  color: var(--nc-text-primary);
  background: var(--nc-bg-hover);
  border-color: var(--nc-primary);
  outline: none;
}

.current-site-indicator.is-error {
  border-color: var(--el-color-warning-light-3);
}

.current-site-indicator.is-switching {
  border-color: var(--el-color-primary-light-3);
}

.current-site-name {
  display: block;
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  line-height: 1.2;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
