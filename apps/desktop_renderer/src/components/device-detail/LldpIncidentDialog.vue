<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { appendLldpIncidentAction, getLldpIncidents } from '../../api/deviceManagement'
import { t } from '../../i18n/runtime'
import type { LldpIncidentAction, LldpIncident, LldpIncidentPage } from '../../types/deviceManagement'

const props = defineProps<{ deviceUuid: string }>()
const emit = defineEmits<{ close: [] }>()
const visible = ref(true)
const page = ref<LldpIncidentPage>()
const selected = ref<LldpIncident>()
const action = ref<LldpIncidentAction>('measure')
const note = ref('')
const error = ref('')
const loading = ref(false)
const saving = ref(false)
let request: AbortController | undefined

const statuses = {
  open: t('device_archive.lldp_open', '待处理'),
  processing: t('device_archive.lldp_processing', '处理中'),
  recovered: t('device_archive.lldp_recovered', '已恢复'),
  closed: t('device_archive.lldp_closed', '已关闭'),
}
const actions = {
  processing: t('device_archive.lldp_start_processing', '开始处理'),
  measure: t('device_archive.lldp_measure', '处理措施'),
  close: t('device_archive.lldp_close_reason', '关闭原因'),
}

async function load(pageNumber = page.value?.page ?? 1): Promise<void> {
  request?.abort()
  const controller = new AbortController()
  request = controller
  loading.value = true
  error.value = ''
  try {
    const result = await getLldpIncidents(props.deviceUuid, pageNumber, controller.signal)
    if (controller.signal.aborted) return
    page.value = result
    const next = result.items.find(item => item.id === selected.value?.id) ?? result.items[0]
    if (next?.id !== selected.value?.id) {
      note.value = ''
      action.value = 'measure'
    }
    selected.value = next
  } catch (reason) {
    if (!controller.signal.aborted) error.value = String(reason)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

function select(incident: LldpIncident): void {
  if (selected.value?.id === incident.id) return
  selected.value = incident
  note.value = ''
  action.value = 'measure'
  error.value = ''
}

async function save(): Promise<void> {
  if (!selected.value || !note.value.trim() || saving.value || loading.value) return
  saving.value = true
  error.value = ''
  try {
    const updated = await appendLldpIncidentAction(props.deviceUuid, selected.value.id, action.value, note.value.trim())
    selected.value = updated
    if (page.value) page.value.items = page.value.items.map(item => item.id === updated.id ? updated : item)
    note.value = ''
    action.value = 'measure'
  } catch (reason) {
    error.value = String(reason)
  } finally {
    saving.value = false
  }
}

onMounted(() => void load())
onBeforeUnmount(() => request?.abort())
</script>

<template>
  <el-dialog v-model="visible" :title="t('device_archive.lldp_incident_title', 'LLDP 历史故障')" width="min(1080px, 94vw)"
    :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving" @closed="emit('close')">
    <div v-loading="loading" class="lldp-incidents">
      <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
      <div class="lldp-incidents__toolbar">
        <el-button :disabled="saving" @click="load()">{{ t('device_archive.lldp_refresh', '刷新') }}</el-button>
        <el-pagination v-if="page && page.total > page.page_size" layout="prev, pager, next" :total="page.total"
          :current-page="page.page" :page-size="page.page_size" :disabled="saving" @current-change="load" />
      </div>
      <div v-if="selected" class="lldp-incidents__layout">
        <nav class="lldp-incidents__list" :aria-label="t('device_archive.lldp_incident_list', '故障列表')">
          <el-button v-for="incident in page?.items" :key="incident.id" :type="selected.id === incident.id ? 'primary' : 'default'"
            :aria-pressed="selected.id === incident.id" :disabled="saving" @click="select(incident)">
            #{{ incident.id }} · {{ incident.local_interface }} · {{ statuses[incident.status] }}
          </el-button>
        </nav>
        <section>
          <el-descriptions :column="1" border>
            <el-descriptions-item :label="t('device_archive.lldp_incident_neighbor', '故障邻居')">
              {{ [selected.neighbor_sysname, selected.neighbor_mac, selected.neighbor_interface].filter(Boolean).join(' · ') || '—' }}
            </el-descriptions-item>
            <el-descriptions-item :label="t('device_archive.lldp_incident_opened', '首次消失时间')">{{ selected.opened_at }}</el-descriptions-item>
            <el-descriptions-item :label="t('device_archive.lldp_incident_recovered', '恢复时间')">{{ selected.recovered_at || '—' }}</el-descriptions-item>
          </el-descriptions>
          <h3>{{ t('device_archive.lldp_action_history', '处理记录') }}</h3>
          <ol v-if="selected.actions.length" class="lldp-incidents__history">
            <li v-for="entry in selected.actions" :key="entry.id">
              <strong>{{ actions[entry.action] }}</strong> · <time>{{ entry.created_at }}</time>
              <span v-if="entry.actor_source === 'local_desktop_account' && entry.actor"> · {{ t('device_archive.lldp_actor_desktop', '本机账户') }} {{ entry.actor }}</span>
              <span v-else> · {{ t('device_archive.lldp_actor_unavailable', '处理人未记录') }}</span>
              <div>{{ entry.note }}</div>
            </li>
          </ol>
          <p v-else>{{ t('device_archive.lldp_no_actions', '暂无处理记录') }}</p>
          <el-form v-if="selected.status !== 'closed'" label-position="top" @submit.prevent="save">
            <el-form-item :label="t('device_archive.lldp_action_type', '处理动作')">
              <el-select v-model="action" :disabled="saving" style="width: 100%">
                <el-option v-if="selected.status === 'open'" value="processing" :label="actions.processing" />
                <el-option value="measure" :label="actions.measure" />
                <el-option value="close" :label="actions.close" />
              </el-select>
            </el-form-item>
            <el-form-item :label="action === 'processing' ? t('device_archive.lldp_action_note', '处理说明') : actions[action]">
              <el-input v-model="note" type="textarea" :rows="2" maxlength="2000" :disabled="saving" />
            </el-form-item>
            <el-button type="primary" native-type="submit" :loading="saving" :disabled="!note.trim() || loading">
              {{ t('device_archive.lldp_save_action', '追加处理记录') }}
            </el-button>
          </el-form>
        </section>
      </div>
      <el-empty v-else-if="page && !loading" :description="t('device_archive.lldp_no_incidents', '暂无故障记录')" />
    </div>
  </el-dialog>
</template>

<style scoped>
.lldp-incidents { max-height: 72vh; overflow: auto; padding: 2px 6px 6px 2px; }
.lldp-incidents__toolbar { display: flex; justify-content: space-between; gap: 12px; margin-block: 4px 12px; }
.lldp-incidents__layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); gap: 20px; }
.lldp-incidents__list { display: grid; align-content: start; gap: 6px; }
.lldp-incidents__list .el-button { justify-content: flex-start; margin: 0; height: auto; min-height: 32px; white-space: normal; text-align: left; }
.lldp-incidents__list :deep(.el-button span) { overflow-wrap: anywhere; }
.lldp-incidents__history { padding-inline-start: 22px; white-space: pre-wrap; overflow-wrap: anywhere; }
.lldp-incidents__history li + li { margin-block-start: 8px; }
@media (max-width: 700px) { .lldp-incidents__layout { grid-template-columns: minmax(0, 1fr); } }
</style>
