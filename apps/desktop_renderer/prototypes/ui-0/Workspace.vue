<script setup lang="ts">
import { computed, defineAsyncComponent, ref } from 'vue'
import { Aim, Box, Calendar, Close, DataLine, Expand, Fold, Grid, Menu, Operation, SetUp, Tickets } from '@element-plus/icons-vue'
import Organization from './Organization.vue'
import Controllers from './Controllers.vue'
import Tasks from './Tasks.vue'

const modules = {
  organization: { name:'组织结构', icon:Grid, view:Organization, sections:['组织目录','关联设备'] },
  controllers: { name:'AC 管理', icon:SetUp, view:Controllers, sections:['AC 列表','FIT-AP 资源','AP 组','无线状态','MESH 链路','LLDP 邻居'] },
  mesh: { name:'MESH 分析', icon:DataLine, view:defineAsyncComponent(() => import('./Mesh.vue')), sections:['链路时间轴','样本明细','指标说明'] },
  tasks: { name:'任务中心', icon:Tickets, view:Tasks, sections:['全部任务','运行中','已完成','失败','排队中'] },
}
type Module = keyof typeof modules
const active = ref<Module>('organization')
const tabs = ref<Module[]>(['organization'])
const visited = ref<Module[]>(['organization'])
const sections = ref<Record<Module, string>>({ organization:'组织目录', controllers:'FIT-AP 资源', mesh:'链路时间轴', tasks:'全部任务' })
const panels = ref<Record<Module, string>>({ organization:'open', controllers:'open', mesh:'open', tasks:'open' })
const rail = ref(true)
const nav = ref<'open' | 'compact' | 'closed'>('open')
const descriptor = computed(() => modules[active.value])
const running = ref(1)
const queued = ref(1)
const apTarget = ref<{ id: string }>()
function updateCounts(nextRunning: number, nextQueued: number) {
  running.value = nextRunning
  queued.value = nextQueued
}
function open(id: Module, section?: string, target?: string) {
  if (!visited.value.includes(id)) visited.value.push(id)
  if (!tabs.value.includes(id)) tabs.value.push(id)
  active.value = id
  if (section) sections.value[id] = section
  if (target) apTarget.value = { id: target }
}
function close(id: Module) {
  if (tabs.value.length === 1) return
  const index = tabs.value.indexOf(id)
  tabs.value.splice(index, 1)
  if (active.value === id) active.value = tabs.value[Math.max(0, index - 1)]!
}
</script>

<template>
  <div class="workbench" :class="{ 'rail-hidden': !rail }">
    <aside v-if="rail" class="rail" aria-label="全局导航">
      <div class="mark" aria-label="NetConsole"><Operation /></div>
      <button v-for="(module, id) in modules" :key="id" class="icon-button rail-item" :class="{ active: active === id }"
        :title="module.name" :aria-label="module.name" :aria-pressed="active === id" @click="open(id)">
        <component :is="module.icon" />
      </button>
      <div class="rail-spacer"></div>
      <button class="icon-button" title="折叠全局导航" aria-label="折叠全局导航" @click="rail = false"><Fold /></button>
    </aside>

    <div class="desktop">
      <header class="topbar">
        <button v-if="!rail" class="icon-button" title="展开全局导航" aria-label="展开全局导航" @click="rail = true"><Expand /></button>
        <span class="brand">NetConsole</span>
        <span class="top-separator"></span>
        <nav class="tabstrip" aria-label="工作区标签">
          <div v-for="id in tabs" :key="id" class="tab" :class="{ selected: active === id }">
            <button class="tab-label" :aria-current="active === id ? 'page' : undefined" @click="open(id)">
              <component :is="modules[id].icon" />{{ modules[id].name }}
            </button>
            <button v-if="tabs.length > 1" class="tab-close" :aria-label="'关闭标签 ' + modules[id].name" @click="close(id)"><Close /></button>
          </div>
        </nav>
        <span class="mode"><i></i> 模拟工作区</span>
      </header>

      <div class="workspace-body" :class="'nav-' + nav">
        <aside v-if="nav !== 'closed'" class="module-nav">
          <div class="nav-title">
            <strong v-if="nav === 'open'">{{ descriptor.name }}</strong>
            <button class="icon-button" :aria-label="nav === 'open' ? '收缩功能导航' : '展开功能导航'" :title="nav === 'open' ? '收缩功能导航' : '展开功能导航'" @click="nav = nav === 'open' ? 'compact' : 'open'">
              <component :is="nav === 'open' ? Fold : Expand" />
            </button>
          </div>
          <div v-if="nav === 'open'" class="project"><Box /><div><strong>示范线路 07</strong><small>轨道交通工程</small></div></div>
          <nav aria-label="模块功能">
            <button v-for="(section, index) in descriptor.sections" :key="section" :class="{ active: sections[active] === section }"
              :title="section" :aria-label="section" :aria-pressed="sections[active] === section" @click="sections[active] = section">
              <component :is="[Menu, Grid, Box, Aim, DataLine, Tickets][index]" /><span v-if="nav === 'open'">{{ section }}</span>
            </button>
          </nav>
        </aside>

        <div class="content">
          <div class="breadcrumb">
            <button class="icon-button" :aria-label="nav === 'closed' ? '显示功能导航' : '隐藏功能导航'" :title="nav === 'closed' ? '显示功能导航' : '隐藏功能导航'" @click="nav = nav === 'closed' ? 'open' : 'closed'"><Menu /></button>
            <span>示范线路 07</span><span class="slash">/</span><span>{{ descriptor.name }}</span><span class="slash">/</span><strong>{{ sections[active] }}</strong>
            <button class="button panel-toggle" :aria-expanded="panels[active] === 'open'" @click="panels[active] = panels[active] === 'open' ? 'closed' : 'open'"><Operation />上下文</button>
          </div>
          <div v-for="id in visited" v-show="id === active" :key="id" class="tab-page"><component :is="modules[id].view"
            :active="id === active" :section="sections[id]" :panel="panels[id]"
            v-bind="id === 'controllers' ? { apTarget } : {}"
            @panel="panels[id] = $event" v-on="id === 'tasks' ? { counts: updateCounts, navigate: open } : id === 'mesh' ? {} : { navigate: open }" /></div>
        </div>
      </div>

      <footer class="statusbar">
        <button class="text-button" @click="open('tasks', '全部任务')"><span class="status-dot"></span>任务中心</button>
        <button class="text-button" @click="open('tasks', '运行中')">{{ running }} 运行中</button>
        <button class="text-button" @click="open('tasks', '排队中')">{{ queued }} 排队中</button>
        <span class="footer-end"><Calendar />模拟数据 · 2026-12-01 · UTC+08:00</span>
      </footer>
    </div>
  </div>
</template>
