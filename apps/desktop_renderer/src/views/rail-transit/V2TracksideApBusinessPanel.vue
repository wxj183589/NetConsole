<script setup lang="ts">
import { nextTick, onUnmounted, ref, watch } from 'vue'
import { getTracksideApBusinessPage } from '../../api/v2TracksideAp'
import { TRACKSIDE_AP_COLUMNS, tracksideApDisplayValue } from '../../api/v2TracksideApScope'
import type { TracksideApBusinessPage } from '../../api/v2TracksideApScope'

const props = defineProps<{ siteId: number | string; launchId: string }>()
const page = ref<TracksideApBusinessPage>()
const state = ref<'loading' | 'ready' | 'error'>('loading')
let request: AbortController | undefined

function reset() {
  request?.abort()
  request = undefined
  page.value = undefined
}

async function load(after?: number | string) {
  reset()
  const current = new AbortController()
  request = current
  state.value = 'loading'
  try {
    const value = await getTracksideApBusinessPage(
      { siteId: props.siteId, launchId: props.launchId }, { after, signal: current.signal },
    )
    if (request !== current || current.signal.aborted) return
    page.value = value
    state.value = 'ready'
  } catch {
    if (request === current && !current.signal.aborted) state.value = 'error'
  }
}

let scopeRevision = 0
watch(() => [props.siteId, props.launchId], () => {
  // Props may change individually in a single Vue render. Invalidate the
  // old request synchronously, but read only the final paired site/launch
  // after Vue has finished applying both props.
  reset()
  state.value = 'loading'
  const revision = ++scopeRevision
  void nextTick(() => {
    if (revision === scopeRevision) void load()
  })
}, { immediate: true, flush: 'sync' })
onUnmounted(() => {
  scopeRevision += 1
  reset()
})

const associationText = {
  reported_ip_match: 'LLDP 报告 IP 唯一匹配',
  ambiguous: 'LLDP 关联有冲突，未确认',
  not_observed: '未发现可核实 LLDP 关联',
  unavailable: 'LLDP 事实不可读',
}
const opticalText = {
  observed: '有已验证 AP 收光观测',
  rx_unavailable: '有光衰观测，未记录收光',
  ambiguous: '多个 AP 光衰观测，未选择读数',
  not_observed: '无当前已验证 AP 光衰观测',
  unavailable: 'AP 光衰事实不可读',
}
</script>

<template>
  <section aria-label="V2 轨旁 AP 业务">
    <h3>轨旁 AP 业务（V2 整数资料及已核实事实）</h3>
    <p>
      包含局点内 FIT-AP 资源及已发现事实；不要求预先登记区间资料。
      未登记区间不代表已经确认轨旁归属。AP MAC 为已匹配 LLDP 报告值，
      业务更新时间为所显示已核实事实的时间，不代表本次采集成功。
      未知字段不推断设备离线、光衰正常或链路状态。
      Excel 全局点导出使用文件菜单中的“导出轨旁 AP 业务 Excel”，仅保存至独立批准的导出目录；
      Dynamic 事实不可用时不生成冒充完整业务结果的文件。
    </p>
    <p v-if="state === 'loading'" role="status">正在读取轨旁 AP 资料…</p>
    <p v-else-if="state === 'error'" role="alert">轨旁 AP 资料不可用，请刷新。</p>
    <template v-else-if="page">
      <p v-if="page.facts_status === 'unavailable'" role="status">
        当前 Dynamic 事实不可用；仅显示 Static 基础资料，不能判断当前邻居或光衰。
      </p>
      <p v-else role="status">
        已验证零邻居的交换机管理地址观测：{{ page.verified_zero_switch_observations }} 条。
        该数量不是 AP 离线数量。
      </p>
      <p v-if="!page.items.length">当前页面无 FIT-AP 资源。</p>
      <div v-else class="trackside-ap-table">
        <table>
          <thead><tr>
            <th v-for="column in TRACKSIDE_AP_COLUMNS" :key="column[0]" scope="col">{{ column[1] }}</th>
          </tr></thead>
          <tbody>
            <tr v-for="row in page.items" :key="String(row.fit_ap_id)">
              <td v-for="column in TRACKSIDE_AP_COLUMNS" :key="column[0]">
                {{ tracksideApDisplayValue(row, column[0]) }}
                <template v-if="column[0] === 'ap_name'">
                  <div>AP ID：{{ row.fit_ap_id }} · AC ID：{{ row.ac_id ?? '未知' }}</div>
                  <div>{{ row.planning_state === 'segment_recorded' ? '已登记区间资料' : '未登记区间资料' }}</div>
                  <div>{{ associationText[row.association_state] }}</div>
                  <div>{{ opticalText[row.ap_optical_state] }}</div>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <button type="button" :disabled="state === 'loading'" @click="load()">刷新首页</button>
    <button v-if="page && page.next_cursor !== null" type="button" @click="load(page.next_cursor)">下一页</button>
  </section>
</template>

<style scoped>
.trackside-ap-table { overflow-x: auto; }
.trackside-ap-table table { width: 100%; border-collapse: collapse; }
.trackside-ap-table th, .trackside-ap-table td { padding: 0.5rem; text-align: left; vertical-align: top; }
</style>
