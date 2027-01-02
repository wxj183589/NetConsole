<script setup lang="ts">
import type { IntegerSyslogRadioEvent } from '../../api/v2SyslogRadioEvent'

defineProps<{ event?: IntegerSyslogRadioEvent | null }>()

const stateLabels: Record<IntegerSyslogRadioEvent['state'], string> = {
  PARSED: '已解析',
  PARTIAL: '部分解析',
  MALFORMED: '无线事件解析失败',
  UNSUPPORTED: '非支持的无线事件',
  RAW_ONLY: '仅保留 Raw（未解析）',
}
const eventLabels: Record<string, string> = {
  MESH_LINKUP: 'Mesh 链路建立',
  MESH_LINKDOWN: 'Mesh 链路断开',
  MESH_ACTIVELINK_SWITCH: 'Mesh 主链路切换',
  IFNET_PHY_UPDOWN: '接口物理状态变化',
  CFGMAN_CFGCHANGED: '配置变更',
}
</script>

<template>
  <div class="radio-event" data-testid="syslog-radio-event">
    <span v-if="!event" class="muted">未提供无线事件分类</span>
    <template v-else>
      <div class="summary">
        <strong v-if="event.event_type" data-testid="syslog-radio-event-type">
          {{ eventLabels[event.event_type] || event.event_type }}
        </strong>
        <span :class="{ muted: event.state === 'UNSUPPORTED' || event.state === 'RAW_ONLY' }"
              data-testid="syslog-radio-event-state">{{ stateLabels[event.state] || '无线事件分类不可用' }}</span>
      </div>
      <code v-if="event.family && event.event_type" class="muted">{{ event.family }} / {{ event.event_type }}</code>
      <dl v-if="event.state === 'PARSED' || event.state === 'PARTIAL'" class="details">
        <template v-if="event.interface_type">
          <dt>接口类型</dt><dd>{{ event.interface_type === 'RADIO' ? '无线电接口' : event.interface_type }}</dd>
        </template>
        <template v-if="event.interface_name">
          <dt>接口</dt><dd>{{ event.interface_name }}</dd>
        </template>
        <template v-if="event.physical_state">
          <dt>物理状态</dt><dd>{{ event.physical_state }}</dd>
        </template>
        <template v-if="event.event_type === 'MESH_ACTIVELINK_SWITCH'">
          <dt>原链路</dt><dd>{{ event.old_active_link_missing === true ? '日志明确无活动链路' : (event.previous_peer_mac || '未提供') }}</dd>
          <dt>新链路</dt><dd>{{ event.peer_mac || '未提供' }}</dd>
        </template>
        <template v-else-if="event.peer_mac">
          <dt>对端 MAC</dt><dd>{{ event.peer_mac }}</dd>
        </template>
        <template v-if="event.previous_peer_radio_mac">
          <dt>切出端 radio MAC（报告）</dt><dd>{{ event.previous_peer_radio_mac }}</dd>
        </template>
        <template v-if="event.peer_radio_mac">
          <dt>切入端 radio MAC（报告）</dt><dd>{{ event.peer_radio_mac }}</dd>
        </template>
        <template v-if="event.reported_peer_quantity != null">
          <dt>Peer 数量（日志报告）</dt><dd>{{ event.reported_peer_quantity }}</dd>
        </template>
        <template v-if="event.reported_link_quantity != null">
          <dt>链路数量（日志报告）</dt><dd>{{ event.reported_link_quantity }}</dd>
        </template>
        <template v-if="event.reported_peer_radio_mode != null">
          <dt>Peer radio mode（报告）</dt><dd>{{ event.reported_peer_radio_mode }}</dd>
        </template>
        <template v-if="event.previous_reported_rssi != null">
          <dt>原链路 RSSI（报告值）</dt><dd>{{ event.previous_reported_rssi }}</dd>
        </template>
        <template v-if="event.reported_rssi != null">
          <dt>RSSI（报告值）</dt><dd>{{ event.reported_rssi }}</dd>
        </template>
        <template v-if="event.reason_code">
          <dt>原因代码</dt><dd>{{ event.reason_code }}</dd>
        </template>
        <template v-if="event.reason_raw">
          <dt>断开原因（原报告）</dt><dd>{{ event.reason_raw }}</dd>
        </template>
        <template v-if="event.switch_reason_code != null">
          <dt>切换原因代码</dt><dd>{{ event.switch_reason_code }}</dd>
        </template>
      </dl>
    </template>
  </div>
</template>

<style scoped>
.radio-event { min-width: 140px; display: flex; flex-direction: column; gap: 3px; overflow-wrap: anywhere; }
.summary { display: flex; flex-wrap: wrap; gap: 4px 8px; }
.muted { font-size: 12px; color: var(--nc-text-muted); }
.details { margin: 2px 0 0; display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 2px 7px; font-size: 12px; }
.details dt { color: var(--nc-text-muted); }
.details dd { margin: 0; overflow-wrap: anywhere; }
</style>
