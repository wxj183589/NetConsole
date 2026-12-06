<script setup lang="ts">
import { computed } from 'vue'
import { Guide, OfficeBuilding, Switch, Tickets } from '@element-plus/icons-vue'
import type { Infrastructure } from '../../../api/railInfrastructure'
import RailDualTrackMap from './RailDualTrackMap.vue'
import OrganizationEngineeringMap from './OrganizationEngineeringMap.vue'

const props = defineProps<{ siteId: string; snapshot: Infrastructure }>()
const emit = defineEmits<{ station: [uid: string] }>()
const stationCount = computed(() => props.snapshot.nodes.filter(node => node.kind === 'station').length)
const centerCount = computed(() => props.snapshot.nodes.filter(node => ['cocc', 'bocc'].includes(node.kind)).length)
const trainCount = computed(() => props.snapshot.nodes.filter(node => node.kind === 'train').length)
const associatedDevices = computed(() => new Set(props.snapshot.nodes.flatMap(node => node.devices.map(device => device.device_uuid))).size)
</script>

<template>
  <section class="line-overview" aria-label="线路组织总览">
    <header><div><h2>{{ snapshot.line_name || snapshot.site_name }}</h2><p>工程组织、物理归属与逻辑归属总览</p></div><el-tag>{{ snapshot.site_name }}</el-tag></header>
    <div class="line-summary">
      <article><el-icon><OfficeBuilding /></el-icon><span>正线车站</span><strong>{{ stationCount }}</strong></article>
      <article><el-icon><Switch /></el-icon><span>控制中心</span><strong>{{ centerCount }}</strong></article>
      <article><el-icon><Guide /></el-icon><span>列车</span><strong>{{ trainCount }}</strong></article>
      <article><el-icon><Tickets /></el-icon><span>已归属设备</span><strong>{{ associatedDevices }}</strong></article>
    </div>
    <OrganizationEngineeringMap :site-id="siteId" :nodes="snapshot.nodes" @station="emit('station', $event)">
      <RailDualTrackMap :nodes="snapshot.nodes" @station="emit('station', $event)" />
    </OrganizationEngineeringMap>
  </section>
</template>

<style scoped>
.line-overview{display:flex;flex:1;min-width:0;min-height:0;flex-direction:column;gap:12px;overflow:auto}
.line-overview>header{display:flex;align-items:center;justify-content:space-between;padding-bottom:10px;border-bottom:1px solid var(--nc-border)}
.line-overview h2,.line-overview p{margin:0}.line-overview p{margin-top:3px;color:var(--nc-text-secondary);font-size:12px}
.line-summary{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr));gap:10px}
.line-summary article{display:grid;grid-template-columns:auto 1fr;align-items:center;gap:4px 10px;padding:13px;border:1px solid var(--nc-border);border-radius:7px;background:var(--nc-bg-panel)}
.line-summary .el-icon{grid-row:span 2;color:var(--el-color-primary);font-size:28px}.line-summary span{color:var(--nc-text-secondary);font-size:12px}.line-summary strong{font-size:22px}
@media(max-width:1000px){.line-summary{grid-template-columns:repeat(2,1fr)}}
</style>
