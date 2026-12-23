<script setup lang="ts">
import { ref, watchEffect } from 'vue'
import { isV2ProductMode } from '../../router/v2ProductGuard'
import { siteContextMode } from '../../stores/siteContext'
import ConfigCollectionView from './ConfigCollectionView.vue'
import ConfigCollectionNativeWorkspace from './ConfigCollectionNativeWorkspace.vue'
const nativeSeen = ref(false)
watchEffect(() => {
  if (siteContextMode.value === 'v2-product' || isV2ProductMode()) nativeSeen.value = true
})
</script>
<template>
  <ConfigCollectionNativeWorkspace v-if="nativeSeen"/>
  <ConfigCollectionView v-else/>
</template>
