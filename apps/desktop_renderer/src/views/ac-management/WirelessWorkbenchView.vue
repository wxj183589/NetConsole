<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import { isFeatureEnabled } from '../../features'

const AcManagementView = defineAsyncComponent(() => import('./AcManagementView.vue'))
const AcControllersView = defineAsyncComponent(() => import('./AcControllersView.vue'))
</script>

<template>
  <AcManagementView v-if="isFeatureEnabled('module.fit_ap')" />
  <AcControllersView v-else />
</template>
