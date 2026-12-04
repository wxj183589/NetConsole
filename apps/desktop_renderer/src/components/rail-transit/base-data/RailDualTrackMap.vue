<script setup lang="ts">
import { computed } from 'vue'
import { ArrowLeft, ArrowRight, Location } from '@element-plus/icons-vue'
import type { InfrastructureNode } from '../../../api/railInfrastructure'
import type { Section } from '../../../types/railTransitBaseData'

const props = defineProps<{ nodes: InfrastructureNode[]; activeStationUid?: string }>()
const emit = defineEmits<{ station: [uid: string] }>()

const stations = computed(() => props.nodes
  .filter(node => node.kind === 'station' && node.station?.center_mileage_m != null && node.station.enabled)
  .sort((left, right) => (left.station!.center_mileage_m! - right.station!.center_mileage_m!)))

const formalSections = computed(() => {
  const sections = new Map<string, Section>()
  for (const node of props.nodes) {
    for (const section of node.sections) {
      if (section.enabled && section.source_kind !== 'legacy_ap_derived' && (section.engineering_area_type || 'mainline') === 'mainline') {
        sections.set(section.id, section)
      }
    }
  }
  return [...sections.values()]
})

function sectionBetween(left: InfrastructureNode, right: InfrastructureNode, role: 'increasing' | 'decreasing'): Section | undefined {
  return formalSections.value.find(section => (
    section.direction_role === role
    && new Set([section.start_node_uid, section.end_node_uid]).has(left.uid)
    && new Set([section.start_node_uid, section.end_node_uid]).has(right.uid)
  ))
}
</script>

<template>
  <section class="dual-track-map" aria-label="轨道交通双线逻辑地图">
    <header><strong>线路逻辑地图</strong><span>小里程在左，大里程在右</span></header>
    <el-empty v-if="stations.length < 2" description="线路里程或正式区间尚未配置，无法绘制双线地图" :image-size="42" />
    <div v-else class="track-canvas">
      <div class="mileage-axis"><span>小里程</span><span>大里程</span></div>
      <div class="track-row down-track">
        <strong class="track-label">下行线</strong>
        <template v-for="(station, index) in stations" :key="`down-${station.uid}`">
          <button type="button" class="station-point" :aria-pressed="station.uid === activeStationUid" @click="emit('station', station.uid)">
            <el-icon><Location /></el-icon><span>{{ station.code || '未编号' }}</span><b>{{ station.name }}</b>
          </button>
          <div v-if="index < stations.length - 1" class="track-segment" :class="{ unconfigured: !sectionBetween(station, stations[index + 1]!, 'decreasing') }">
            <span>{{ sectionBetween(station, stations[index + 1]!, 'decreasing')?.name || '下行区间未配置' }}</span>
            <el-icon><ArrowLeft /></el-icon>
          </div>
        </template>
      </div>
      <div class="track-row up-track">
        <strong class="track-label">上行线</strong>
        <template v-for="(station, index) in stations" :key="`up-${station.uid}`">
          <button type="button" class="station-point" :aria-pressed="station.uid === activeStationUid" @click="emit('station', station.uid)">
            <el-icon><Location /></el-icon><span>{{ station.code || '未编号' }}</span><b>{{ station.name }}</b>
          </button>
          <div v-if="index < stations.length - 1" class="track-segment" :class="{ unconfigured: !sectionBetween(station, stations[index + 1]!, 'increasing') }">
            <span>{{ sectionBetween(station, stations[index + 1]!, 'increasing')?.name || '上行区间未配置' }}</span>
            <el-icon><ArrowRight /></el-icon>
          </div>
        </template>
      </div>
    </div>
  </section>
</template>

<style scoped>
.dual-track-map{min-width:0;border:1px solid var(--nc-border);border-radius:8px;background:var(--nc-bg-panel);overflow:auto}
.dual-track-map>header{position:sticky;left:0;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-bottom:1px solid var(--nc-divider)}
.dual-track-map>header span,.mileage-axis{color:var(--nc-text-secondary);font-size:12px}
.track-canvas{min-width:max-content;padding:8px 14px 14px}
.mileage-axis{display:flex;justify-content:space-between;padding:0 0 6px 78px}
.track-row{display:flex;align-items:center;min-height:72px}
.down-track{border-bottom:1px dashed var(--nc-divider)}
.track-label{position:sticky;left:0;z-index:2;width:72px;padding:8px;background:var(--nc-bg-panel)}
.station-point{display:grid;width:112px;min-height:58px;place-items:center;padding:5px;color:inherit;background:var(--nc-bg-page);border:1px solid var(--nc-border);border-radius:7px;cursor:pointer}
.station-point[aria-pressed="true"]{color:var(--el-color-primary);border-color:var(--el-color-primary);background:var(--el-color-primary-light-9)}
.station-point span{color:var(--nc-text-secondary);font-size:11px}
.station-point b{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12px}
.track-segment{display:grid;width:150px;grid-template-columns:1fr auto;align-items:center;gap:6px;color:var(--el-color-primary);border-bottom:2px solid currentColor}
.track-segment span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--nc-text-secondary);font-size:11px;text-align:center}
.track-segment.unconfigured{color:var(--nc-text-secondary);border-bottom-style:dashed}
@media(max-width:1100px){.dual-track-map>header span{display:none}}
</style>
