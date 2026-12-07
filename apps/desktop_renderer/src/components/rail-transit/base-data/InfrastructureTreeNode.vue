<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { ArrowDown, ArrowUp, Connection, Link } from '@element-plus/icons-vue'
import type { InfrastructureDevice, InfrastructureNode, InfrastructureSwitchAps, StationWorkspace } from '../../../api/railInfrastructure'
import { uniqueDevices } from './infrastructurePresentation'
import { t } from '../../../i18n/runtime'
import RailEngineeringIcon from './RailEngineeringIcon.vue'
const props = defineProps<{ node: InfrastructureNode; label: string; selectedUid: string; selectedDeviceId?: string; aps?: InfrastructureSwitchAps; stationWorkspace?: StationWorkspace; stationFocusApId?: string }>()
const emit = defineEmits<{ node: [uid: string]; device: [device: InfrastructureDevice]; ap: [ap: InfrastructureSwitchAps['items'][number]]; stationAp: [id: string]; context: [event: MouseEvent, node: InfrastructureNode] }>()
const root = ref<HTMLElement>()
function areaAps(key: string) {
  return props.stationWorkspace?.aps.filter(value => {
    const assignment = value.assignment
    if (!assignment || assignment.station_uid !== props.node.uid) return false
    return (assignment.area_type === 'section' ? assignment.direction : assignment.area_type) === key
  }) || []
}
watch(() => props.selectedUid === props.node.uid, async selected => {
  if (!selected) return
  await nextTick()
  root.value?.scrollIntoView({ block: 'nearest' })
}, { immediate: true })
</script>
<template>
  <div ref="root" class="engineering-tree-node">
    <el-tooltip :content="label" placement="right" :show-after="350">
      <button class="tree-node" type="button" :aria-pressed="node.uid === selectedUid" @click="emit('node', node.uid)" @contextmenu.prevent="emit('context', $event, node)"><span class="tree-label">{{ label }}</span><small v-if="node.kind === 'station' && !node.formal_name">待核实</small></button>
    </el-tooltip>
    <ul v-if="node.kind === 'train' && node.uid === selectedUid && node.devices.length" class="tree-devices">
      <li v-for="device in uniqueDevices(node.devices)" :key="device.device_uuid">
        <el-tooltip :content="device.role && device.role !== device.name ? `${device.role} · ${device.name}` : device.name" placement="right" :show-after="350">
          <button class="tree-node" type="button" :aria-pressed="device.device_uuid === selectedDeviceId" @click="emit('device', device)"><span class="tree-label">{{ device.role && device.role !== device.name ? `${device.role} · ${device.name}` : device.name }}</span></button>
        </el-tooltip>
        <ul v-if="device.device_uuid === selectedDeviceId && aps?.items.length" class="tree-aps">
          <li v-for="ap in aps.items" :key="ap.row_id">
            <button class="tree-node tree-label" type="button" :title="ap.ap_name || t('infrastructure.identity_unconfirmed', '身份未确认')" @click="emit('ap', ap)">{{ ap.ap_name || t('infrastructure.identity_unconfirmed', '身份未确认') }}</button>
          </li>
        </ul>
      </li>
    </ul>
    <div v-if="node.kind === 'station' && node.uid === selectedUid && stationWorkspace" class="station-tree">
      <details open><summary><el-icon><Connection /></el-icon>车站交换机 <span>{{ stationWorkspace.switches.length }}</span></summary>
        <details v-for="item in stationWorkspace.switches" :key="item.device_uuid" open class="switch-tree"><summary><el-icon><Connection /></el-icon>{{ item.name }} <span>{{ item.ap_count }}</span></summary>
          <button v-for="ap in stationWorkspace.aps.filter(value => value.switch_device_uuid === item.device_uuid)" :key="ap.row_id" class="tree-node station-ap" type="button" :aria-pressed="stationFocusApId === ap.ap_identity_entity_id" @click="emit('stationAp', ap.ap_identity_entity_id || ap.row_id)"><RailEngineeringIcon /><span class="tree-label">{{ ap.interface_name || '未知端口' }}　{{ ap.ap_name || '身份未确认' }}</span></button>
        </details>
      </details>
      <details v-for="area in stationWorkspace.area_groups" :key="area.key"><summary><el-icon><ArrowUp v-if="area.key === 'up'" /><ArrowDown v-else-if="area.key === 'down'" /><Link v-else /></el-icon>{{ area.label }} <span>{{ area.ap_count }}</span></summary>
        <button v-for="ap in areaAps(area.key)" :key="ap.row_id" class="tree-node station-ap" type="button" @click="emit('stationAp', ap.ap_identity_entity_id)"><RailEngineeringIcon /><span class="tree-label">{{ ap.ap_name }}</span></button>
        <p v-if="!areaAps(area.key).length" class="tree-empty">暂无 AP</p>
      </details>
    </div>
  </div>
</template>
<style scoped>
.tree-node { display: block; width: 100%; padding: 7px 9px 7px 16px; color: inherit; text-align: left; background: transparent; border: 0; border-radius: 5px; cursor: pointer; }
.tree-label { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.tree-devices, .tree-aps { list-style: none; padding-left: 12px; margin: 0; }
.tree-aps { font-size: 12px; color: var(--nc-text-secondary); }
.tree-node:hover, button[aria-pressed="true"] { background: var(--el-color-primary-light-9); }
button[aria-pressed="true"] { color: var(--el-color-primary); }
.station-tree { padding-left: 12px; font-size: 12px; }
.station-tree details { margin: 3px 0; }
.station-tree summary { display: flex; align-items: center; gap: 6px; padding: 6px 8px; cursor: pointer; color: var(--nc-text-secondary); }
.station-tree summary span { margin-left: auto; }
.switch-tree { padding-left: 10px; }
.station-ap { display: flex; align-items: center; gap: 6px; padding-left: 22px; }
.tree-empty { margin: 3px 0; padding-left: 26px; color: var(--nc-text-secondary); }
</style>
