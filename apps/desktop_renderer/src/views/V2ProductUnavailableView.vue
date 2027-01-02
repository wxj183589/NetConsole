<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import NcLayout from '../layouts/NcLayout.vue'

const route = useRoute()
const router = useRouter()
const feature = computed(() => typeof route.query.feature === 'string' ? route.query.feature : '当前功能')
</script>

<template>
  <NcLayout eyebrow="NetConsole V2" title="功能暂不可用" :description="`${feature} 尚未接入 V2 原生整数数据链。当前入口已安全关闭，不会调用旧版 API。`">
    <el-card shadow="never">
      <el-alert title="V2 正式入口正在按成熟产品模块逐项接入" type="info" :closable="false" show-icon />
      <div class="actions">
        <el-button type="primary" @click="router.replace({ name: 'device-management' })">返回设备资料</el-button>
      </div>
    </el-card>
  </NcLayout>
</template>

<style scoped>
.actions { display: flex; justify-content: flex-start; margin-top: 16px; }
</style>
