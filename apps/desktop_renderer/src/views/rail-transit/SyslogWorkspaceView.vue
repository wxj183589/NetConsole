<script setup lang="ts">
import { computed } from 'vue'
import V2PageHeader from '../../components/workspace/V2PageHeader.vue'
import GroundSyslogDetail from './GroundSyslogDetail.vue'
import SyslogPage from './SyslogPage.vue'
import { provideGroundContext } from './useGroundUnattended'

const context = provideGroundContext('live')
context.activeTab.value = 'syslog'
const { loading, generalLoadIssues, loadIssueDescription } = context
const active = computed(() => context.pageVisible.value && context.pageActivated.value)
</script>

<template>
  <main class="syslog-workspace-view">
    <V2PageHeader title="Syslog 日志工作区" mode="LIVE / RECEIVER" mode-type="info">
      <template #actions>
        <el-button size="small" :loading="loading" @click="context.loadAll()">刷新</el-button>
      </template>
    </V2PageHeader>
    <el-alert v-if="generalLoadIssues.length" type="warning" :closable="false" show-icon title="Syslog 接收或索引状态需要关注">
      {{ loadIssueDescription }}
    </el-alert>
    <SyslogPage v-if="active" />
    <GroundSyslogDetail />
  </main>
</template>

<style scoped>
.syslog-workspace-view { display: flex; min-width: 0; min-height: 0; height: 100%; flex-direction: column; gap: 8px; overflow: hidden; }
.syslog-workspace-view :deep(.ground-subpage) { min-height: 0; flex: 1; }
</style>
