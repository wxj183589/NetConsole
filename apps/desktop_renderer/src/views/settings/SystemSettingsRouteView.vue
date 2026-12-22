<script setup lang="ts">
import { isV2ProductMode } from '../../router/v2ProductGuard'
import SystemSettingsView from './SystemSettingsView.vue'
import V2SystemSettingsView from './V2SystemSettingsView.vue'

const v2Product = isV2ProductMode()
</script>

<template>
  <V2SystemSettingsView v-if="v2Product" />
  <SystemSettingsView v-else />
</template>
