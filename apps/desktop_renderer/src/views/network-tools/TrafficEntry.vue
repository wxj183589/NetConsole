<script setup lang="ts">
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
import TrafficTestView from './TrafficTestView.vue'
import NativeHostDiagnostic from '../../components/network-tools/NativeHostDiagnostic.vue'
</script>

<template>
  <NativeHostDiagnostic v-if="isV2ProductMode() || siteContextMode === 'v2-product'" traffic-only />
  <TrafficTestView v-else />
</template>
