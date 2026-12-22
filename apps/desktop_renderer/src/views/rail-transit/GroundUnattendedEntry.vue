<script setup lang="ts">
import { defineAsyncComponent, ref, watch } from 'vue'
import { siteContextMode } from '../../stores/siteContext'
import { isV2ProductMode } from '../../router/v2ProductGuard'

const props = defineProps<{ initialTab?: string }>()
// The trusted window/site mode survives temporary runtime loss and remounts.
const v2Product = ref(isV2ProductMode() || siteContextMode.value === 'v2-product')
watch(siteContextMode, mode => { if (mode === 'v2-product') v2Product.value = true })
const Native = defineAsyncComponent(() => import('./GroundNativeEntry.vue'))
const Modes = defineAsyncComponent(() => import('./GroundExecutionModes.vue'))
const Standard = defineAsyncComponent(() => import('./GroundUnattendedView.vue'))
</script>

<template>
  <Native v-if="v2Product" :initial-tab="props.initialTab" />
  <!-- Do not mount the graph/polling workspace in raw capture or offline task controls. -->
  <Modes v-else-if="props.initialTab === 'execution'" />
  <Standard v-else :initial-tab="props.initialTab" />
</template>
