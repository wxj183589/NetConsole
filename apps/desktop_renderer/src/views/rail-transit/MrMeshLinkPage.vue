<script setup lang="ts">
import { Refresh } from '@element-plus/icons-vue'
import { useNativeMrMeshObservation } from './nativeMrMeshObservation'
import { wmeshReceivedUtc } from './nativeWmeshHistory'
import NcDataTable from '../../components/table/NcDataTable.vue'

const props = withDefaults(defineProps<{ nativeOnly?: boolean; nativeStartBlocked?: boolean }>(), { nativeOnly: false, nativeStartBlocked: false })
const native = useNativeMrMeshObservation(() => props.nativeOnly === true, () => props.nativeStartBlocked === true)
const columns = [
  { key: 'peer_name', label: '对端名称', minWidth: 160 }, { key: 'peer_mac', label: '对端 MAC', minWidth: 150 },
  { key: 'bssid', label: 'BSSID', minWidth: 150 }, { key: 'interface', label: '接口', minWidth: 100 },
  { key: 'reported_link_state', label: '报告链路状态', minWidth: 120 }, { key: 'rssi', label: 'RSSI', width: 80 },
  { key: 'radio_mode', label: 'Radio 模式', minWidth: 110 }, { key: 'reported_online_time', label: '报告在线时间', minWidth: 150 },
  { key: 'received_time', label: '接收时间', minWidth: 200 },
]
</script>

<template>
  <section v-if="nativeOnly" class="mr-mesh-page">
    <div class="page-heading">
      <div><p class="eyebrow">MR / MESH-LINK</p><h2>车载 MR Mesh-Link 采集</h2></div>
      <div class="controller-actions">
        <template v-if="native.runtimeMode.value">
          <el-input v-model="native.search.value" clearable placeholder="搜索 MR" :disabled="native.busy.value" @keyup.enter="native.loadDevices()" />
          <el-button :disabled="native.catalogLoading.value || native.busy.value" @click="native.loadDevices()">查询 MR</el-button>
          <el-button :disabled="native.cursor.value === null || native.catalogLoading.value || native.busy.value" @click="native.loadDevices(true)">下一页</el-button>
          <el-select :model-value="native.deviceId.value" placeholder="选择 MR" :disabled="native.busy.value" @update:model-value="native.selectDevice(String($event || ''))">
            <el-option v-for="item in native.devices.value" :key="String(item.device_id)" :label="item.name" :value="String(item.device_id)" />
          </el-select>
          <el-select v-model="native.addressId.value" placeholder="选择管理地址" :disabled="native.busy.value || native.catalogLoading.value">
            <el-option v-for="item in native.addresses.value" :key="String(item.address_id)" :label="`${item.role} ${item.address}`" :value="String(item.address_id)" />
          </el-select>
        </template>
        <span v-if="native.target.value">{{ native.target.value.name }} · {{ native.target.value.address }} ({{ native.target.value.role }})</span>
        <el-button type="primary" :icon="Refresh" :loading="native.busy.value" :disabled="!native.canCollect.value" @click="native.collect">采集 MR Mesh-Link</el-button>
        <el-button :disabled="!native.target.value || native.busy.value" @click="native.loadHistory">读取 History</el-button>
      </div>
    </div>
    <el-alert v-if="native.catalogError.value" :title="native.catalogError.value" type="error" :closable="false" />
    <el-alert v-if="!native.target.value && !native.loading.value" :title="native.runtimeMode.value ? '请选择 MR 与独立管理地址' : '当前局点没有独立批准的 MR Mesh-Link 目标'" type="info" :closable="false" />
    <el-alert v-if="native.error.value" :title="native.error.value" type="error" :closable="false" />
    <el-alert v-if="native.feedback.value" :title="native.feedback.value" type="info" :closable="false" />
    <div class="data-bar">已对账 History · {{ native.observations.value?.length ?? '—' }} 条 · Raw / Facts / Tasks 由后端正式证据链确认</div>
    <el-empty v-if="!native.observations.value?.length" description="暂无已确认 MR Mesh-Link 观测" />
    <NcDataTable v-else table-id="ground-mr-v2-observations" route-key="ground-mr" :data="native.observations.value.map(row => ({ ...row, received_time: wmeshReceivedUtc(row.received_ns) }))" :columns="columns" compact />
  </section>
</template>

<style scoped>
.mr-mesh-page{display:flex;flex-direction:column;gap:14px;min-width:0}.page-heading,.controller-actions,.data-bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.page-heading{justify-content:space-between}.page-heading h2{margin:3px 0}.eyebrow{margin:0;color:var(--el-color-primary);font-size:12px;font-weight:700}.controller-actions .el-select{width:270px}.data-bar{padding:10px;background:var(--el-fill-color-light);border-radius:6px;font-size:12px;color:var(--el-text-color-secondary)}
</style>
