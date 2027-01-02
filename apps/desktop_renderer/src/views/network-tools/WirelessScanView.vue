<script setup lang="ts">
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
import NativeHostDiagnostic from '../../components/network-tools/NativeHostDiagnostic.vue'
import WirelessScanPanel from '../../components/network-tools/WirelessScanPanel.vue'
</script>

<template>
  <section class="wireless-scan-page">
    <NativeHostDiagnostic v-if="isV2ProductMode() || siteContextMode === 'v2-product'" wireless-only />
    <WirelessScanPanel v-else />
  </section>
</template>

<style scoped>
.wireless-scan-page { display: flex; flex-direction: column; gap: 16px; }
</style>
