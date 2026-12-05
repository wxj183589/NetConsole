<script setup lang="ts">
import { computed } from 'vue'
import { ArrowLeft, ArrowRight, WarningFilled } from '@element-plus/icons-vue'
import type { InfrastructureNode } from '../../../api/railInfrastructure'
import { buildRailMapPresentation } from './railMapPresentation'

const props = defineProps<{ nodes: InfrastructureNode[]; activeStationUid?: string }>()
const emit = defineEmits<{ station: [uid: string] }>()
const map = computed(() => buildRailMapPresentation(props.nodes))
const canvasWidth = computed(() => Math.max(760, 24 + map.value.stations.length * 104 + Math.max(0, map.value.stations.length - 1) * 70))
const orderLabel = computed(() => ({
  sort_order: '工程排序', source_order: '来源排序', station_code: '校验站号', unavailable: '待确认',
}[map.value.orderSource]))

function segmentLabel(index: number, direction: 'increasing' | 'decreasing'): string {
  const segment = map.value.segments[index]
  if (!segment?.confirmed) return '待确认'
  return (direction === 'increasing' ? segment.increasing : segment.decreasing)?.name || '已确认区间'
}
</script>

<template>
  <section class="dual-track-map" aria-label="轨道交通双线逻辑地图" :data-map-mode="map.mode">
    <header class="map-header">
      <div class="map-heading">
        <strong>线路逻辑地图</strong>
        <span class="map-status" :class="`is-${map.mode}`">{{ map.title }}</span>
      </div>
      <div class="map-meta"><span>{{ orderLabel }}</span><span>小里程在左 · 大里程在右</span></div>
    </header>

    <div v-if="map.mode === 'unavailable'" class="order-pending" role="status">
      <el-icon><WarningFilled /></el-icon>
      <div><strong>{{ map.title }}</strong><p>{{ map.note }}</p></div>
    </div>

    <template v-else>
      <p class="map-note">{{ map.note }}</p>
      <div class="map-scroll" tabindex="0" aria-label="可横向滚动的线路地图">
        <div class="track-canvas" :style="{ width: `${canvasWidth}px` }">
          <div class="mileage-axis"><span>小里程</span><i></i><span>大里程</span></div>

          <div class="track-row down-track">
            <span class="track-direction-slot">
              <strong class="track-direction down-direction" aria-label="下行线，方向从大里程到小里程">
                <el-icon aria-hidden="true"><ArrowLeft /></el-icon><span>下行线</span>
              </strong>
            </span>
            <template v-for="(station, index) in map.stations" :key="`down-${station.uid}`">
              <button type="button" class="station-point" :aria-pressed="station.uid === activeStationUid" :title="`${station.code || '未编号'} ${station.name}`" @click="emit('station', station.uid)">
                <i class="station-node"></i><span>{{ station.code || '未编号' }}</span><b>{{ station.name }}</b>
              </button>
              <div v-if="index < map.stations.length - 1" class="track-segment" :class="{ confirmed: map.segments[index]?.confirmed }" :title="segmentLabel(index, 'decreasing')">
                <span>{{ segmentLabel(index, 'decreasing') }}</span><el-icon><ArrowLeft /></el-icon>
              </div>
            </template>
          </div>

          <div class="track-divider"><span>同站垂直对齐</span></div>

          <div class="track-row up-track">
            <span class="track-direction-slot">
              <strong class="track-direction up-direction" aria-label="上行线，方向从小里程到大里程">
                <span>上行线</span><el-icon aria-hidden="true"><ArrowRight /></el-icon>
              </strong>
            </span>
            <template v-for="(station, index) in map.stations" :key="`up-${station.uid}`">
              <button type="button" class="station-point" :aria-pressed="station.uid === activeStationUid" :title="`${station.code || '未编号'} ${station.name}`" @click="emit('station', station.uid)">
                <i class="station-node"></i><span>{{ station.code || '未编号' }}</span><b>{{ station.name }}</b>
              </button>
              <div v-if="index < map.stations.length - 1" class="track-segment" :class="{ confirmed: map.segments[index]?.confirmed }" :title="segmentLabel(index, 'increasing')">
                <span>{{ segmentLabel(index, 'increasing') }}</span><el-icon><ArrowRight /></el-icon>
              </div>
            </template>
          </div>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.dual-track-map{min-width:0;border:1px solid var(--nc-border);border-radius:8px;background:var(--nc-bg-panel);overflow:hidden}
.map-header{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:12px 14px;border-bottom:1px solid var(--nc-divider)}
.map-heading,.map-meta{display:flex;align-items:center;gap:10px}.map-heading{min-width:0}.map-meta{flex-shrink:0;color:var(--nc-text-secondary);font-size:12px}
.map-status{overflow:hidden;padding:3px 8px;border:1px solid var(--nc-border);border-radius:4px;color:var(--nc-text-secondary);font-size:12px;text-overflow:ellipsis;white-space:nowrap}
.map-status.is-formal{border-color:color-mix(in srgb,var(--el-color-success) 45%,transparent);color:var(--el-color-success)}
.map-status.is-mixed{border-color:color-mix(in srgb,var(--el-color-warning) 45%,transparent);color:var(--el-color-warning)}
.map-note{margin:0;padding:8px 14px;color:var(--nc-text-secondary);background:color-mix(in srgb,var(--nc-bg-page) 55%,transparent);font-size:12px}
.order-pending{display:flex;min-height:116px;align-items:center;justify-content:center;gap:12px;padding:16px;color:var(--nc-text-secondary)}
.order-pending>.el-icon{color:var(--el-color-warning);font-size:24px}.order-pending p{max-width:620px;margin:5px 0 0;font-size:12px}.order-pending strong{color:var(--nc-text-primary)}
.map-scroll{overflow-x:auto;overflow-y:hidden;outline:none}.map-scroll:focus-visible{box-shadow:inset 0 0 0 2px var(--el-color-primary)}
.track-canvas{box-sizing:border-box;min-width:100%;padding:8px 14px 14px}
.mileage-axis{display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:10px;padding:0 12px 6px;color:var(--nc-text-secondary);font-size:11px}
.mileage-axis i{height:1px;background:var(--nc-divider)}
.track-row{position:relative;display:flex;min-height:106px;box-sizing:border-box;align-items:flex-end;padding-top:34px}
.track-direction-slot{position:sticky;z-index:2;left:50%;width:0;height:100%;flex:0 0 0;align-self:stretch;pointer-events:none}
.track-direction{position:absolute;top:-30px;left:0;display:flex;align-items:center;gap:5px;transform:translateX(-50%);padding:2px 7px;border:1px solid currentColor;border-radius:4px;background:var(--nc-bg-panel);font-size:11px;line-height:16px;white-space:nowrap}
.track-direction .el-icon{font-size:12px}.down-direction{color:var(--el-color-primary)}.up-direction{color:var(--el-color-success)}
.station-point{position:relative;display:grid;width:104px;min-width:104px;min-height:72px;grid-template-rows:20px auto auto;place-items:center;padding:4px 5px;color:inherit;background:transparent;border:0;cursor:pointer}
.station-point::before{position:absolute;top:13px;right:0;left:0;height:2px;background:var(--nc-text-secondary);content:""}.station-node{z-index:1;width:13px;height:13px;box-sizing:border-box;border:3px solid var(--nc-bg-panel);border-radius:50%;background:var(--nc-text-secondary);box-shadow:0 0 0 2px var(--nc-text-secondary)}
.station-point span{margin-top:5px;color:var(--nc-text-secondary);font-size:10px}.station-point b{max-width:94px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12px}
.station-point:hover b,.station-point:focus-visible b{color:var(--el-color-primary)}.station-point:focus-visible{border-radius:4px;outline:2px solid var(--el-color-primary);outline-offset:-2px}
.station-point[aria-pressed="true"] .station-node{background:var(--el-color-primary);box-shadow:0 0 0 2px var(--el-color-primary)}.station-point[aria-pressed="true"] b{color:var(--el-color-primary)}
.track-segment{position:relative;display:grid;width:70px;min-width:70px;height:72px;grid-template-rows:33px 16px;place-items:center;color:var(--nc-text-secondary)}
.track-segment::before{position:absolute;top:13px;right:0;left:0;border-top:2px dashed currentColor;content:""}.track-segment.confirmed{color:var(--el-color-primary)}.track-segment.confirmed::before{border-top-style:solid}
.track-segment span{z-index:1;align-self:end;max-width:66px;overflow:hidden;padding:1px 3px;color:var(--nc-text-secondary);background:var(--nc-bg-panel);font-size:9px;text-overflow:ellipsis;white-space:nowrap}.track-segment .el-icon{font-size:13px}
.track-divider{display:flex;align-items:center;gap:8px;color:var(--nc-text-secondary);font-size:9px}.track-divider::before,.track-divider::after{height:1px;flex:1;background:var(--nc-divider);content:""}.track-divider span{white-space:nowrap}
@media(max-width:1100px){.map-meta span:first-child{display:none}.map-header{align-items:flex-start;flex-direction:column}.map-meta{width:100%;justify-content:flex-end}}
</style>
