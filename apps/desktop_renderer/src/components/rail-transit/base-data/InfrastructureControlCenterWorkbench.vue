<script setup lang="ts">
import { computed, ref } from 'vue'
import { Connection, DataLine, Link, Monitor, OfficeBuilding, Tickets } from '@element-plus/icons-vue'
import type { InfrastructureDevice, InfrastructureNode } from '../../../api/railInfrastructure'

const props = defineProps<{ node: InfrastructureNode; lineName: string }>()
const emit = defineEmits<{ archive: [device: InfrastructureDevice] }>()
const selected = ref<InfrastructureDevice>()
const drawerOpen = ref(false)

const devices = computed(() => {
  const values = new Map<string, InfrastructureDevice>()
  for (const device of props.node.devices) values.set(device.device_uuid, device)
  return [...values.values()]
})
const controllers = computed(() => devices.value.filter(device => device.device_role === 'wireless_controller'))
const switches = computed(() => devices.value.filter(device => device.device_role === 'switch'))
const others = computed(() => devices.value.filter(device => !['wireless_controller', 'switch'].includes(device.device_role)))
const groups = computed(() => [
  { key: 'controllers', label: '无线控制器', icon: DataLine, devices: controllers.value },
  { key: 'switches', label: '核心交换机', icon: Connection, devices: switches.value },
  { key: 'others', label: '其他设备', icon: Monitor, devices: others.value },
])
const collectionStatus = computed(() => {
  const states = new Set(devices.value.map(device => device.work_scope_status).filter(Boolean))
  if (states.size !== 1) return states.size ? '状态不一致' : '未指定'
  return states.has('included') ? '参与收集' : '不参与收集'
})
const phaseLabels: Record<string, string> = { phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' }
function stage(device: InfrastructureDevice): string {
  const values = new Set((device.engineering_properties || []).map(item => item.construction_stage))
  if (!values.size && device.project_phase) values.add(device.project_phase)
  return [...values].map(value => phaseLabels[value] || value).join('、') || '未指定'
}
function collection(device: InfrastructureDevice): string {
  return device.work_scope_status === 'included' ? '参与收集' : device.work_scope_status === 'excluded' ? '不参与收集' : '未指定'
}
function openDevice(device: InfrastructureDevice): void {
  selected.value = device
  drawerOpen.value = true
}
</script>

<template>
  <section class="control-center-workbench" :aria-label="`${node.kind.toUpperCase()} 控制中心工作区`">
    <header class="center-header">
      <div class="center-title"><el-icon><OfficeBuilding /></el-icon><div><h2>{{ node.name }}</h2><p>{{ lineName || '所属线路未配置' }}</p></div></div>
      <div class="center-facts"><span>{{ node.kind.toUpperCase() }}</span><span>{{ phaseLabels[node.construction_stage || 'unspecified'] }}</span><span>{{ collectionStatus }}</span></div>
    </header>

    <section class="center-summary" aria-label="控制中心设备概览">
      <article><span>设备总数</span><strong>{{ devices.length }}</strong></article>
      <article><span>无线控制器</span><strong>{{ controllers.length }}</strong></article>
      <article><span>交换机</span><strong>{{ switches.length }}</strong></article>
      <article><span>其他设备</span><strong>{{ others.length }}</strong></article>
    </section>

    <div class="device-composition">
      <section v-for="group in groups" :key="group.key" class="device-group">
        <header><span><el-icon><component :is="group.icon" /></el-icon><strong>{{ group.label }}</strong></span><b>{{ group.devices.length }}</b></header>
        <div v-if="group.devices.length" class="device-table">
          <div class="device-row table-head"><span>设备名称</span><span>设备类型</span><span>厂商 / 型号</span><span>建设阶段</span><span>收集状态</span><span>工程关联</span></div>
          <button v-for="device in group.devices" :key="device.device_uuid" type="button" class="device-row" @click="openDevice(device)">
            <strong>{{ device.name }}</strong><span>{{ device.device_type || device.device_role }}</span><span>{{ [device.vendor, device.model].filter(Boolean).join(' / ') || '未配置' }}</span><span>{{ stage(device) }}</span><span>{{ collection(device) }}</span><span>{{ device.service_stations?.length ? `服务 ${device.service_stations.length} 个车站` : '仅物理归属' }}</span>
          </button>
        </div>
        <el-empty v-else :description="`当前没有${group.label}`" :image-size="40" />
      </section>
    </div>

    <el-drawer v-model="drawerOpen" class="center-device-drawer" :size="390" append-to-body destroy-on-close>
      <template #header><h3><el-icon><Tickets /></el-icon>{{ selected?.name || '设备详情' }}</h3></template>
      <template v-if="selected">
        <section class="detail-section"><h4>设备档案</h4><dl><div><dt>设备类型</dt><dd>{{ selected.device_type || selected.device_role }}</dd></div><div><dt>厂商</dt><dd>{{ selected.vendor || '未配置' }}</dd></div><div><dt>型号</dt><dd>{{ selected.model || '未配置' }}</dd></div><div><dt>建设阶段</dt><dd>{{ stage(selected) }}</dd></div><div><dt>参与收集</dt><dd>{{ collection(selected) }}</dd></div></dl></section>
        <section class="detail-section"><h4><el-icon><OfficeBuilding /></el-icon>物理归属</h4><p>{{ lineName }} / {{ node.name }} / {{ selected.name }}</p></section>
        <section class="detail-section"><h4><el-icon><Link /></el-icon>无线服务关系</h4><ul v-if="selected.service_stations?.length"><li v-for="station in selected.service_stations" :key="station">{{ station }}</li></ul><el-empty v-else description="未配置服务车站关系" :image-size="36" /></section>
      </template>
      <template #footer><el-button v-if="selected" type="primary" @click="emit('archive', selected)">设备档案</el-button><el-button @click="drawerOpen=false">关闭</el-button></template>
    </el-drawer>
  </section>
</template>

<style scoped>
.control-center-workbench{display:flex;flex:1;min-width:0;min-height:0;flex-direction:column;gap:12px;overflow:auto}
.center-header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding-bottom:12px;border-bottom:1px solid var(--nc-border)}
.center-title,.center-facts,.center-title>div,.device-group>header,.device-group>header span,.detail-section h4{display:flex;align-items:center}
.center-title{gap:12px}.center-title>.el-icon{font-size:38px;color:var(--el-color-primary)}
.center-title>div{align-items:flex-start;flex-direction:column}.center-title h2,.center-title p{margin:0}.center-title p{color:var(--nc-text-secondary);font-size:12px}
.center-facts{gap:8px}.center-facts span{padding:5px 9px;border:1px solid var(--nc-border);border-radius:6px;background:var(--nc-bg-panel);font-size:12px}
.center-summary{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr));gap:10px}
.center-summary article{display:grid;gap:5px;padding:14px;border:1px solid var(--nc-border);border-radius:7px;background:var(--nc-bg-panel)}
.center-summary span{color:var(--nc-text-secondary);font-size:12px}.center-summary strong{font-size:24px}
.device-composition{display:grid;gap:10px}
.device-group{border:1px solid var(--nc-border);border-radius:8px;background:var(--nc-bg-panel);overflow:hidden}
.device-group>header{justify-content:space-between;padding:11px 14px;border-bottom:1px solid var(--nc-divider)}.device-group>header span{gap:8px}.device-group>header b{font-weight:500;color:var(--nc-text-secondary)}
.device-table{overflow:auto}.device-row{display:grid;min-width:910px;grid-template-columns:minmax(170px,1.3fr) 120px minmax(160px,1fr) 100px 100px minmax(130px,1fr);align-items:center;gap:10px;width:100%;padding:10px 14px;color:inherit;text-align:left;background:transparent;border:0;border-top:1px solid var(--nc-divider)}
button.device-row{cursor:pointer}button.device-row:hover{background:var(--el-color-primary-light-9)}.table-head{color:var(--nc-text-secondary);font-size:12px;border-top:0}
.detail-section{margin-bottom:16px}.detail-section h4{gap:7px;margin:0 0 8px}.detail-section p,.detail-section ul{margin:0;padding:10px;background:var(--nc-bg-page);border-radius:6px}.detail-section ul{padding-left:28px}.detail-section dl{margin:0}.detail-section dl div{display:grid;grid-template-columns:90px 1fr;padding:9px 0;border-bottom:1px solid var(--nc-divider)}.detail-section dt{color:var(--nc-text-secondary)}.detail-section dd{margin:0}
@media(max-width:1100px){.center-summary{grid-template-columns:repeat(2,1fr)}.center-facts{display:none}}
</style>
