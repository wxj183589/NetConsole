<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Connection, Search, SetUp } from '@element-plus/icons-vue'
import PageFrame from './PageFrame.vue'
import GridTable from './GridTable.vue'
import NcStatusTag from '../../src/components/NcStatusTag.vue'
import { aps, controllers } from './fixtures'

const props = defineProps<{ section: string; panel: string; active: boolean; apTarget?: { id: string } }>()
const emit = defineEmits<{ panel: [value: string]; navigate: [id: 'mesh' | 'controllers', section: string] }>()
const acId = ref('AC-01')
const apId = ref('AP-YQ-01')
const query = ref('')
const wireless = ref('全部状态')
const currentAc = computed(() => controllers.find(row => row.id === acId.value)!)
const currentAp = computed(() => aps.find(row => row.id === apId.value))
const resources = computed(() => aps.filter(row => row.controller === acId.value))
const filtered = computed(() => resources.value.filter(row => {
  return [row.id,row.ip,row.site,row.group].some(value => value.toLowerCase().includes(query.value.toLowerCase().trim()))
    && (wireless.value === '全部状态' || row.state === wireless.value)
}))
const groups = computed(() => Array.from(new Set(resources.value.map(row => row.group))))
const apView = computed(() => ['FIT-AP 资源','无线状态','LLDP 邻居','MESH 链路'].includes(props.section))
const detailAp = computed(() => apView.value ? currentAp.value : undefined)
function setAc(id: string) {
  acId.value = id
  apId.value = resources.value[0]?.id ?? ''
  query.value = ''
  wireless.value = '全部状态'
}
function select(id: string) {
  if (controllers.some(row => row.id === id)) setAc(id)
  else apId.value = id
  emit('panel','open')
}
watch(() => props.apTarget, target => {
  const ap = aps.find(row => row.id === target?.id)
  if (ap) { setAc(ap.controller); select(ap.id) }
}, { immediate:true })
</script>

<template>
  <PageFrame :panel="panel" :context="detailAp ? 'AP 详情' : 'AC 详情'" @panel="emit('panel',$event)">
    <header class="page-heading"><div><h1>AC 管理</h1><p>无线控制器、FIT-AP 资源与工程关系</p></div>
      <label class="inline-label">无线控制器 <select :value="acId" @change="setAc(($event.target as HTMLSelectElement).value)"><option v-for="ac in controllers" :key="ac.id">{{ ac.id }}</option></select></label>
    </header>
    <div class="summary-strip">
      <div><small>无线控制器</small><strong>{{ controllers.length }}</strong></div>
      <div><small>当前 AC · FIT-AP</small><strong>{{ resources.length }}</strong></div>
      <div><small>在线 AP</small><strong class="good">{{ resources.filter(a => a.state === 'ONLINE').length }}</strong></div>
      <div><small>离线或告警</small><strong class="warn">{{ resources.filter(a => a.state !== 'ONLINE').length }}</strong></div>
    </div>
    <section class="surface">
      <div class="surface-head"><h2>{{ section }}</h2><div v-if="section === 'FIT-AP 资源' || section === '无线状态'" class="actions">
        <label class="search"><Search /><input v-model="query" aria-label="搜索 AP" placeholder="AP 名称、IP 或车站"></label>
        <select v-model="wireless" aria-label="无线状态过滤"><option>全部状态</option><option value="ONLINE">在线</option><option value="OFFLINE">离线</option><option value="WARNING">有告警</option></select>
      </div></div>
      <GridTable v-if="section === 'AC 列表'" :columns="['控制器','管理 IP','关联车站','角色','状态']" :rows="controllers.map(ac => ({ id:ac.id,cells:[ac.id,ac.ip,ac.site,ac.role,ac.state] }))" :selected="acId" @select="select">
        <template #col-4="{cell}"><NcStatusTag :status="String(cell)" /></template>
      </GridTable>
      <GridTable v-else-if="section === 'FIT-AP 资源' || section === '无线状态'" :columns="['FIT-AP','管理 IP','关联车站','AP 组','信道','客户端','状态']" :rows="filtered.map(ap => ({id:ap.id,cells:[ap.id,ap.ip,ap.site,ap.group,ap.channel,ap.clients,ap.state]}))" :selected="apId" @select="select">
        <template #col-6="{cell}"><NcStatusTag :status="String(cell)" /></template>
      </GridTable>
      <GridTable v-else-if="section === 'AP 组'" :columns="['AP 组','控制器','AP 数量']" :rows="groups.map(group => ({id:group,cells:[group,acId,resources.filter(a => a.group === group).length]}))" @select="group => { query = group; wireless = '全部状态'; emit('navigate','controllers','FIT-AP 资源') }">

      </GridTable>
      <GridTable v-else :columns="section === 'LLDP 邻居' ? ['FIT-AP','关联车站','模拟邻居','端口'] : ['FIT-AP','关联车站','工程区间','频段']" :rows="resources.map((ap,i) => ({id:ap.id,cells:[ap.id,ap.site,...(section === 'LLDP 邻居' ? ['SW-DEMO-01', 'GE1/0/' + (i+1)] : ['云桥 → 星港','5 GHz'])]}))" :selected="apId" @select="select" />
    </section>
    <template #detail>
      <div class="entity-icon"><SetUp /></div><h2>{{ detailAp?.id || currentAc.id }}</h2>
      <p class="mono muted">{{ detailAp?.ip || currentAc.ip }}</p>
      <dl class="details">
        <dt>状态</dt><dd><NcStatusTag :status="detailAp?.state || currentAc.state" /></dd>
        <dt>无线控制器</dt><dd>{{ currentAc.id }} · {{ currentAc.role }}</dd>
        <dt>关联车站</dt><dd>{{ detailAp?.site || currentAc.site }}</dd>
        <dt>所属工程</dt><dd>示范线路 07</dd>
        <template v-if="detailAp"><dt>AP 组</dt><dd class="mono">{{ detailAp.group }}</dd><dt>无线信道</dt><dd>{{ detailAp.channel }} · 5 GHz</dd></template>
      </dl>
      <section class="detail-section"><h3>关联工作区</h3><button class="detail-link" @click="emit('navigate','mesh','链路时间轴')"><Connection /><span>MESH 分析<small>查看示范区间链路</small></span></button></section>
    </template>
  </PageFrame>
</template>
