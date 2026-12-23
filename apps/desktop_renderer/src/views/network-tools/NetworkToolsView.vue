<script setup lang="ts">
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
import NetworkToolboxPanel from '../../components/network-tools/NetworkToolboxPanel.vue'
</script>

<template>
  <section class="network-tools-page">
    <NetworkToolboxPanel :calculation-only="isV2ProductMode() || siteContextMode === 'v2-product'" />
  </section>
</template>

<style scoped>
.network-tools-page { display: flex; flex-direction: column; gap: 16px; }
</style>
