<script setup lang="ts">
import { siteContextMode } from '../../stores/siteContext'
import ConfigCollectionView from './ConfigCollectionView.vue'
import ConfigCollectionNativeWorkspace from './ConfigCollectionNativeWorkspace.vue'
</script>
<template>
  <ConfigCollectionNativeWorkspace v-if="siteContextMode==='v2-product'"/>
  <ConfigCollectionView v-else/>
</template>
