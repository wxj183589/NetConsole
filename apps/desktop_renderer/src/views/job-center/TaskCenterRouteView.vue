<script setup lang="ts">
import { isV2ProductMode } from '../../router/v2ProductGuard'
import JobCenterView from './JobCenterView.vue'
import V2IntegerTaskCenterView from './V2IntegerTaskCenterView.vue'

const v2Product = isV2ProductMode()
</script>

<template>
  <V2IntegerTaskCenterView v-if="v2Product" />
  <JobCenterView v-else v-bind="$attrs" />
</template>
