<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ArrowRight, Box, EditPen, Guide, OfficeBuilding, Share } from '@element-plus/icons-vue'
import PageFrame from './PageFrame.vue'
import GridTable from './GridTable.vue'
import NcStatusTag from '../../src/components/NcStatusTag.vue'
import { organization } from './fixtures'

const props = defineProps<{ section: string; panel: string; active: boolean }>()
const emit = defineEmits<{ panel: [value: string]; navigate: [id: 'controllers', section: string, target: string] }>()
const nodes = reactive(organization.map(node => ({ ...node })))
const devices = computed(() => nodes.filter(node => ['车站交换机','车辆段交换机','车载设备','FIT-AP'].includes(node.kind)))
const selected = ref('S01')
const expanded = reactive(new Set(['L07','S01','D01','T01']))
const query = ref('')
const dialog = ref<HTMLDialogElement>()
const draft = reactive({ name:'', stage:'', collecting:false })
const current = computed(() => nodes.find(node => node.id === selected.value)!)
const linked = computed(() => devices.value.filter(node => node.parent === selected.value))
const matching = computed(() => devices.value.filter(node => (node.name + node.kind).toLowerCase().includes(query.value.trim().toLowerCase())))
const visible = computed(() => {
  const visit = (parent: string, depth: number): { node: typeof nodes[number]; depth: number }[] =>
    nodes.filter(node => node.parent === parent).flatMap(node => [
      { node, depth }, ...(expanded.has(node.id) ? visit(node.id, depth + 1) : []),
    ])
  return visit('', 0)
})
function select(id: string) {
  selected.value = id
  const parent = nodes.find(node => node.id === id)?.parent
  if (parent) { expanded.add('L07'); expanded.add(parent) }
  emit('panel', 'open')
}
function toggle(id: string) { if (expanded.has(id)) expanded.delete(id); else expanded.add(id) }
function edit() {
  Object.assign(draft, { name:current.value.name, stage:current.value.stage, collecting:current.value.collecting })
  dialog.value?.showModal()
}
function save() {
  const name = draft.name.trim()
  if (!name) return
  if (name !== current.value.name) current.value.history = [current.value.name, current.value.history].filter(Boolean).join(' / ')
  Object.assign(current.value, draft, { name })
  dialog.value?.close()
}
</script>

<template>
  <PageFrame :panel="props.panel" context="节点详情" @panel="emit('panel',$event)">
    <header class="page-heading"><div><h1>组织结构</h1><p>按线路管理工程节点与设备归属</p></div><button class="button primary" @click="edit"><EditPen />编辑节点</button></header>
    <div class="summary-strip">
      <div><small>组织节点</small><strong>{{ nodes.length - devices.length }}</strong></div>
      <div><small>关联设备</small><strong>{{ devices.length }}</strong></div>
      <div><small>参与收集</small><strong>{{ nodes.filter(n => n.collecting).length }}</strong></div>
    </div>
    <section v-if="section === '组织目录'" class="surface">
      <div class="surface-head"><h2>组织目录</h2><div class="actions"><button class="button" @click="nodes.forEach(n => expanded.add(n.id))">全部展开</button><button class="button" @click="expanded.clear()">全部收缩</button></div></div>
      <div class="tree-header"><span>节点名称</span><span>类型</span><span>阶段</span></div>
      <div v-for="{node, depth} in visible" :key="node.id" class="tree-row" :class="{ chosen: selected === node.id }" @click="select(node.id)">
        <div class="tree-name" :style="{ paddingInlineStart: (depth * 24) + 'px' }">
          <button v-if="nodes.some(n => n.parent === node.id)" class="icon-button branch-toggle" :class="{ expanded: expanded.has(node.id) }"
            :aria-label="(expanded.has(node.id) ? '收缩 ' : '展开 ') + node.name" :aria-expanded="expanded.has(node.id)" @click.stop="toggle(node.id)"><ArrowRight /></button>
          <span v-else class="branch-spacer"></span>
          <component :is="node.kind === '线路' ? Guide : devices.includes(node) ? Box : OfficeBuilding" class="tree-icon" />
          <button class="text-button" :aria-pressed="selected === node.id" @click.stop="select(node.id)">{{ node.name }}</button>
        </div>
        <span>{{ node.kind }}</span><span>{{ node.stage }}</span>
      </div>
    </section>
    <section v-else class="surface">
      <div class="surface-head"><h2>关联设备</h2><input v-model="query" aria-label="搜索关联设备" placeholder="搜索设备或类型"></div>
      <GridTable :columns="['设备','类型','归属节点','阶段']" :rows="matching.map(n => ({id:n.id,cells:[n.name,n.kind,nodes.find(p => p.id === n.parent)?.name || '—',n.stage]}))" :selected="selected" @select="select" />
    </section>
    <template #detail>
      <div class="entity-icon"><OfficeBuilding /></div><h2>{{ current.name }}</h2><p class="mono muted">{{ current.id }} · {{ current.kind }}</p>
      <dl class="details">
        <dt>所属线路</dt><dd>{{ nodes[0]?.name }}</dd>
        <dt>上级节点</dt><dd><button v-if="current.parent" class="text-button" @click="select(current.parent)">{{ nodes.find(n => n.id === current.parent)?.name }}</button><span v-else>—</span></dd>
        <dt>建设阶段</dt><dd>{{ current.stage }}</dd>
        <dt>历史名称</dt><dd>{{ current.history || '—' }}</dd>
        <dt>收集状态</dt><dd><NcStatusTag :status="current.collecting ? 'ONLINE' : 'DISABLED'" :label="current.collecting ? '参与收集' : '未参与'" /></dd>
      </dl>
      <section class="detail-section"><h3>关联设备 <small>{{ linked.length }}</small></h3>
        <button v-for="node in linked" :key="node.id" class="detail-link" @click="select(node.id)"><Box /><span>{{ node.name }}<small>{{ node.kind }}</small></span><ArrowRight /></button>
        <button v-if="current.kind === 'FIT-AP'" class="button" @click="emit('navigate','controllers','FIT-AP 资源','AP-YQ-01')"><Share />在 AC 管理查看</button>
        <p v-else-if="!linked.length" class="muted">此节点没有直属设备</p>
      </section>
    </template>
  </PageFrame>
  <dialog v-if="active" ref="dialog" aria-labelledby="edit-title">
    <form class="dialog-form" @submit.prevent="save">
      <h2 id="edit-title">编辑节点</h2>
      <label>名称<input v-model="draft.name" required maxlength="48" autofocus></label>
      <label>建设阶段<select v-model="draft.stage"><option>建设</option><option>联调</option><option>运营</option></select></label>
      <label class="check"><input v-model="draft.collecting" type="checkbox">参与收集</label>
      <div class="actions"><button type="button" class="button" @click="dialog?.close()">取消</button><button class="button primary">保存模拟修改</button></div>
    </form>
  </dialog>
</template>
