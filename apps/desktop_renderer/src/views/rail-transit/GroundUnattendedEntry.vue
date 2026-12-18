<script setup lang="ts">
import { defineAsyncComponent } from 'vue'

defineProps<{ initialTab?: string }>()
const Modes = defineAsyncComponent(() => import('./GroundExecutionModes.vue'))
const Standard = defineAsyncComponent(() => import('./GroundUnattendedView.vue'))
</script>

<template>
  <!-- Do not mount the graph/polling workspace in raw capture or offline task controls. -->
  <Modes v-if="initialTab === 'execution'" />
  <Standard v-else :initial-tab="initialTab" />
</template>
