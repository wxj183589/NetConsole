<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import SiteStoragePanel from './SiteStoragePanel.vue'

const route = useRoute()
const router = useRouter()
const siteStoragePanel = ref<InstanceType<typeof SiteStoragePanel> | null>(null)
let traySiteSwitchInProgress = ''

async function processTraySiteSwitch(): Promise<void> {
  const requestedSiteId = typeof route.query.tray_site_switch === 'string'
    ? route.query.tray_site_switch
    : ''
  if (!/^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$/.test(requestedSiteId)) return
  if (traySiteSwitchInProgress === requestedSiteId) return
  traySiteSwitchInProgress = requestedSiteId
  try {
    await nextTick()
    await siteStoragePanel.value?.requestSwitch?.(requestedSiteId)
  } finally {
    if (route.query.tray_site_switch === requestedSiteId) {
      const query = { ...route.query }
      delete query.tray_site_switch
      await router.replace({ query })
    }
    traySiteSwitchInProgress = ''
  }
}

watch(() => route.name === 'site-storage' ? route.query.tray_site_switch : undefined,
  () => { void processTraySiteSwitch() }, { immediate: true })
watch(() => route.name === 'site-storage' ? route.query.site_focus : undefined, async (focus) => {
  if (!focus) return
  await nextTick()
  siteStoragePanel.value?.focus()
}, { immediate: true })
</script>

<template>
  <SiteStoragePanel ref="siteStoragePanel" />
</template>
